"""Explicit, loopback-only oMLX OCR or a local tesseract process. No cloud fallback."""
import argparse
import base64
from contextlib import redirect_stdout
from http.client import HTTPConnection, HTTPException
import json
import os
import re
import subprocess
import sys

import pymupdf as fitz

MODELS = {"glm": ("vlm.glm-ocr", "GLM-OCR-8bit"),
          "ovis": ("vlm.ovisocr2", "ovisocr2-int8-mlx")}
PROMPT = ("Transcribe this page in reading order as Markdown. Include title, authors and "
          "all prose. Remove margin line numbers. Use blank lines between paragraphs, "
          "$...$ for inline math, $$...$$ for display math and Markdown tables. "
          "Return only the transcription.")
MAX_BYTES = 4 * 1024 * 1024


class LocalError(Exception):
    """Never attach request headers, raw HTTP errors or response bodies."""


def contains_secret(obj, secret):
    # Inspect decoded strings. Re-encoding a quoted key can mask an echo.
    pending = [obj]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, str) and secret in value:
            return True
    return False


def request(path, payload=None, port=8000):
    if type(port) is not int or not 1 <= port <= 65535:
        raise LocalError("Invalid local port")
    # http.client makes a direct connection, ignores proxies and never follows redirects.
    conn = HTTPConnection("127.0.0.1", port, timeout=120)
    key = os.environ.get("OMLX_API_KEY")
    headers = {"Content-Type": "application/json"}
    if key and path != "/health":
        headers["Authorization"] = "Bearer " + key
    try:
        body = None if payload is None else json.dumps(payload).encode()
        conn.request("GET" if body is None else "POST", path, body, headers)
        response = conn.getresponse()
        if response.status != 200:
            raise LocalError(f"oMLX HTTP {response.status}")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise LocalError("Oversized oMLX response")
        result = json.loads(raw)
        if not isinstance(result, dict) or (key and contains_secret(result, key)):
            raise LocalError("Unsafe oMLX response")
        return result
    except (HTTPException, OSError, ValueError, UnicodeError, RecursionError):
        raise LocalError("Local oMLX unavailable or invalid response") from None
    finally:
        conn.close()


def omlx(png, backend, dpi, port=8000, model=None):
    engine, default = MODELS[backend]
    model = model or default
    if not isinstance(model,str) or not model.strip() or "://" in model:
        raise LocalError("Invalid model ID")
    health = request("/health", port=port)
    version = health.get("version")
    if not isinstance(version, str) or not version.strip() or "://" in version:
        raise LocalError("Server version unavailable")
    advertised = request("/v1/models", port=port).get("data")
    if not isinstance(advertised, list) or not any(
            isinstance(row, dict) and row.get("id") == model for row in advertised):
        raise LocalError("Requested model absent from /v1/models")
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    payload = {"model": model, "stream": False, "temperature": 0, "max_tokens": 4096,
               "messages": [{"role": "user", "content": [
                   {"type": "image_url", "image_url": {"url": url}},
                   {"type": "text", "text": PROMPT}]}]}
    response = request("/v1/chat/completions", payload, port)
    if response.get("model") != model:
        raise LocalError("Response model mismatch")
    try:
        choice = response["choices"][0]
        text = choice["message"]["content"]
        if not isinstance(text, str) or not text.strip():
            raise LocalError("Empty transcription")
        truncated = choice.get("finish_reason") != "stop"
    except (IndexError, KeyError, TypeError):
        raise LocalError("Malformed OCR response") from None
    repeated = re.search(r"(.{20,160}?)\1{5,}", text, re.S) is not None
    quant = re.search(r"(?i)(?:^|[-_/])(int[248]|[248]bit)(?:$|[-_/])", model)
    return dict(engine=engine, platform="omlx", model=model, runtime=version,
                quant=quant.group(1) if quant else "unknown", dpi=dpi,
                text=text.strip(), degenerate=truncated or repeated)


def recognize(page, backend, dpi=200, port=8000, model=None):
    if not 72 <= dpi <= 400:
        raise LocalError("DPI out of range")
    png = page.get_pixmap(dpi=dpi).tobytes("png")
    if backend != "tesseract":
        return omlx(png, backend, dpi, port, model)
    env = os.environ.copy()
    env.pop("OMLX_API_KEY", None)
    version = subprocess.check_output(["tesseract", "--version"], env=env, text=True,
                                      stderr=subprocess.DEVNULL, timeout=10).strip()
    if not version:
        raise LocalError("Tesseract version unavailable")
    version = version.splitlines()[0]
    output = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--dpi", str(dpi)],
                            env=env, input=png, capture_output=True, check=True, timeout=120)
    return dict(engine="tesseract", platform="tesseract", model="eng", quant="none",
                runtime=version, dpi=dpi, degenerate=False, text=output.stdout.decode().strip())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf")
    parser.add_argument("page", type=int)
    parser.add_argument("engine", choices=["tesseract", *MODELS])
    parser.add_argument("--dpi", type=int, default=200)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--model")
    args = parser.parse_args()
    try:
        with redirect_stdout(sys.stderr), fitz.open(args.pdf) as doc:
            if not 1 <= args.page <= len(doc):
                raise LocalError("Invalid page number")
            result = recognize(doc[args.page-1], args.engine, args.dpi, args.port, args.model)
        print(json.dumps(result, ensure_ascii=False))
    except (LocalError, OSError, subprocess.SubprocessError, ValueError) as error:
        print(str(error) if isinstance(error, LocalError) else "Local OCR failed", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
