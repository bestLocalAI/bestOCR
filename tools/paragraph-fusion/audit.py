"""Generate a self-contained inspection report for the two bundled synthetic suites."""
import argparse
import base64
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys
import pymupdf as fitz

from run import run

ROOT = Path(__file__).resolve().parent


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def corpus():
    records = []
    for name, sub in (("基礎案例", ""), ("進階案例", "challenge")):
        fixtures = ROOT/"fixtures"/sub
        pdf = fixtures/"paper.pdf"
        data = load(fixtures/"input.json")
        stored = load(ROOT/"results"/sub/"tesseract.json")
        scripted = run(pdf,data)["pages"]
        measured = run(pdf,dict(data,ocr=stored))["pages"]
        gold = load(fixtures/"gold.json")
        with fitz.open(pdf) as doc:
            for page, a, b, truth in zip(doc,scripted,measured,gold,strict=True):
                png = page.get_pixmap(dpi=140).tobytes("png")
                records.append(dict(suite=name, num=a["page"], width=page.rect.width,
                                    height=page.rect.height, image=base64.b64encode(png).decode(),
                                    gold="\n\n".join(truth), scripted=a, tesseract=b))
    return records


def build(path):
    if path.exists():
        raise FileExistsError(path)
    template = (ROOT/"audit_template.html").read_text(encoding="utf-8")
    data = json.dumps(corpus(),ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")
    with path.open("x",encoding="utf-8") as output:
        output.write(template.replace("/*CORPUS*/[]", data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("new_file",type=Path)
    with redirect_stdout(sys.stderr):
        build(parser.parse_args().new_file)
