"""bestocr.document v1. Project a completed local audit without touching the PDF."""
import argparse
import json
from pathlib import Path
import sys

from structures import table_rows

FORMAT = "bestocr.document"
VERSION = 1
ROUTES = {"text_direct", "render_suspect_pages", "ocr_full"}
STRUCTURED = {"ocr_structure", "native_verified_structure"}
SOURCES = STRUCTURED | {"native", "native_fallback", "native_words_ocr_layout", "ocr_page"}


def require(condition):
    if not condition:
        raise ValueError("Inconsistent or incomplete fusion output")


def parts(item):
    """Split only prose. An OCR page, formula or table is always opaque to this step."""
    text = item["text"]
    kind, source = item["kind"], item["source"]
    require(source in SOURCES and isinstance(text, str) and text.strip())
    if kind == "page":
        require(source == "ocr_page")
        yield "scan", text, "verbatim", {}
    elif kind == "text":
        require(source not in STRUCTURED and source != "ocr_page")
        for paragraph in text.split("\n\n"):
            require(paragraph.strip())
            markup = "markdown" if any(span[2] in paragraph for span in item.get("inline", [])) else "plain"
            yield "heading" if item.get("heading") else "paragraph", paragraph, markup, {}
    elif kind in ("math", "table"):
        if source not in STRUCTURED:
            require(source in ("native", "native_fallback"))
            yield kind, text, "plain", {}
        elif kind == "math":
            raw = text.strip()
            require((raw[:2], raw[-2:]) in (("$$", "$$"), (r"\[", r"\]")) and raw[2:-2].strip())
            yield kind, text, "latex", {"latex": raw[2:-2].strip()}
        else:
            rows = table_rows(text)
            require(rows)
            markup = "html" if text.lstrip().lower().startswith("<table") else "markdown"
            yield kind, text, markup, {"cells": rows}
    else:
        raise ValueError("Unknown fusion item kind")


def project_page(page):
    number = page["page"]
    require(page["route"] in ROUTES and type(page["review"]) is bool)
    require(isinstance(page["issues"], list) and isinstance(page["excluded"], list))
    issues = list(page["issues"])
    require("no_transcript" not in issues and page["items"])
    if page["excluded"]:
        issues.append("excluded_ocr")
    blocks = []
    cursor = 0
    for index, item in enumerate(page["items"]):
        if item["source"] == "ocr_page":
            require(page["route"] == "ocr_full" and len(page["items"]) == 1)
        reasons = [item["reason"]] if item.get("reason") else []
        if item.get("conflicts"):
            reasons.append("word_conflict")
        if item.get("order_repaired"):
            reasons.append("order_repaired")
        require(item["source"] not in ("native_fallback", "native_verified_structure") or reasons)
        if "output_range" in item:
            require(item["output_range"] == [cursor, cursor + len(item["text"])])
        for kind, text, markup, payload in parts(item):
            end = cursor + len(text)
            blocks.append(dict(id=f"p{number}-b{len(blocks)+1}", kind=kind, text=text,
                               markup=markup, source=item["source"], item_index=index,
                               output_range=[cursor, end], review_reasons=reasons, **payload))
            cursor = end + 2
    require(page["review"] or not (issues or any(b["review_reasons"] for b in blocks)))
    require(page["text"] == "\n\n".join(b["text"] for b in blocks))
    return dict(page=number, route=page["route"], review=page["review"], issues=issues, blocks=blocks)


def make_document(audit):
    require(type(audit["version"]) is int and audit["version"] == 1)
    count = audit.get("pdf_page_count")  # Legacy audits did not record the full PDF length.
    ids = [p["page"] for p in audit["pages"]]
    require(ids and all(type(n) is int and n > 0 for n in ids) and ids == sorted(set(ids)))
    require(count is None or (type(count) is int and count >= ids[-1]))
    return dict(format=FORMAT, version=VERSION, pdf_page_count=count,
                pages=[project_page(p) for p in audit["pages"]])


def markdown(document):
    pages = []
    for page in document["pages"]:
        body = "\n\n".join(b["text"] for b in page["blocks"])
        pages.append(f"<!-- page {page['page']} -->\n\n{body}")
    return "\n\n".join(pages) + "\n"


def encode(document):
    return json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def unique_keys(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def load(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_keys)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("--check", type=Path, help="Check a document against the schema and source audit")
    parser.add_argument("--markdown", type=Path, help="Also compare the Markdown bytes")
    args = parser.parse_args()
    if args.markdown and not args.check:
        parser.error("--markdown requires --check")
    try:
        document = make_document(load(args.audit))
        if args.check:
            from jsonschema import Draft202012Validator
            candidate = load(args.check)
            schema = load(Path(__file__).with_name("document.schema.json"))
            require(Draft202012Validator(schema).is_valid(candidate))
            require(json.dumps(candidate, sort_keys=True) == json.dumps(document, sort_keys=True))
            if args.markdown:
                require(args.markdown.read_bytes() == markdown(document).encode("utf-8"))
        else:
            sys.stdout.buffer.write(encode(document).encode("utf-8"))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        parser.error("Cannot verify document, audit or Markdown")


if __name__ == "__main__":
    main()
