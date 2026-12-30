"""bestocr.document v2. Project a completed local audit without touching the PDF."""
import argparse
from pathlib import Path
import sys

from structures import table_rows
from wire import body, decode, encode, load, require, validate

FORMAT = "bestocr.document"
VERSION = 2
ROUTES = {"text_direct", "render_suspect_pages", "ocr_full"}
STRUCTURED = {"ocr_structure", "native_verified_structure"}
SOURCES = STRUCTURED | {"native", "native_fallback", "native_words_ocr_layout", "ocr_page"}


def inline_ranges(item):
    """Map verified edits into final scalar coordinates, never search for a substring."""
    events = [(lo, hi, value, True) for lo, hi, value in item.get("inline", [])]
    events += [(lo, hi, value, False) for lo, hi, value in item.get("cuts", [])]
    ranges = []
    shift = previous = 0
    for lo, hi, value, inline in sorted(events):
        require(type(lo) is int and type(hi) is int and previous <= lo <= hi)
        start = lo + shift
        end = start + len(value)
        require(item["text"][start:end] == value)
        if inline:
            require(lo < hi and item["source"] == "native_words_ocr_layout")
            body(value, inline=True)
            ranges.append([start, end])
        else:
            require(value == "\n\n")
        previous = hi
        shift += len(value) - (hi-lo)
    require(item.get("inline_output", ranges) == ranges)
    return ranges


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
        ranges = iter(inline_ranges(item))
        current = next(ranges, None)
        offset = 0
        for paragraph in text.split("\n\n"):
            require(paragraph.strip())
            local = []
            while current and current[0] < offset + len(paragraph):
                start, end = current
                require(offset <= start and end <= offset + len(paragraph))
                local.append([start-offset, end-offset])
                current = next(ranges, None)
            yield ("heading" if item.get("heading") else "paragraph", paragraph,
                   "inline_latex" if local else "plain", {"inline_math": local} if local else {})
            offset += len(paragraph) + 2
        require(current is None)
    elif kind in ("math", "table"):
        if source not in STRUCTURED:
            require(source in ("native", "native_fallback"))
            yield kind, text, "plain", {}
        elif kind == "math":
            yield kind, text, "latex", {"latex": body(text)}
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
    witness = {b["id"]: b for b in page.get("ocr_blocks", [])}
    native = {b["id"]: b for b in page.get("raw", [])}
    require(len(witness) == len(page.get("ocr_blocks", [])))
    require(len(native) == len(page.get("raw", [])))
    blocks = []
    cursor = 0
    for index, item in enumerate(page["items"]):
        source = item["source"]
        require(type(item.get("heading", False)) is bool)
        if source == "ocr_page":
            require(page["route"] == "ocr_full" and len(page["items"]) == 1)
        if source in STRUCTURED or source == "ocr_page":
            require(len(item["ocr"]) == 1)
            record = witness[item["ocr"][0]]
            require(record["kind"] == item["kind"])
            if source == "native_verified_structure":
                require(len(item["refs"]) == 1 and record["verified_for"] == item["refs"])
                require(record["rendering"] == item["text"])
                record = native[item["refs"][0]]
            else:
                require(record["text"] == item["text"])
            if item["kind"] == "table":
                require(record["cells"] == table_rows(item["text"]))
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
                               output_range=[cursor, end], review_reasons=sorted(set(reasons)), **payload))
            cursor = end + 2
    require(page["review"] or not (issues or any(b["review_reasons"] for b in blocks)))
    require(page["text"] == "\n\n".join(b["text"] for b in blocks))
    return dict(page=number, route=page["route"], review=page["review"], issues=sorted(set(issues)), blocks=blocks)


def make_document(audit):
    require(type(audit["version"]) is int and audit["version"] == 1)
    count = audit.get("pdf_page_count")  # Legacy audits did not record the full PDF length.
    ids = [p["page"] for p in audit["pages"]]
    require(ids and all(type(n) is int and n > 0 for n in ids) and ids == sorted(set(ids)))
    require(count is None or (type(count) is int and count >= ids[-1]))
    return validate(dict(format=FORMAT, version=VERSION, pdf_page_count=count,
                         pages=[project_page(p) for p in audit["pages"]]))


def markdown(document):
    pages = []
    for page in document["pages"]:
        body = "\n\n".join(b["text"] for b in page["blocks"])
        pages.append(f"<!-- page {page['page']} -->\n\n{body}")
    return "\n\n".join(pages) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path, nargs="?")
    parser.add_argument("--validate", type=Path, help="Check a standalone v2 document")
    parser.add_argument("--check", type=Path, help="Check a document against the schema and source audit")
    parser.add_argument("--markdown", type=Path, help="Also compare the Markdown bytes")
    args = parser.parse_args()
    if bool(args.audit) == bool(args.validate) or (args.validate and args.check):
        parser.error("provide an audit or --validate document.json")
    if args.markdown and not args.check:
        parser.error("--markdown requires --check")
    try:
        if args.validate:
            decode(args.validate.read_bytes())
            return
        document = make_document(load(args.audit))
        if args.check:
            data = args.check.read_bytes()
            decode(data)
            require(data == encode(document).encode("utf-8"))
            if args.markdown:
                require(args.markdown.read_bytes() == markdown(document).encode("utf-8"))
        else:
            sys.stdout.buffer.write(encode(document).encode("utf-8"))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
        parser.error("Cannot verify document, audit or Markdown")


if __name__ == "__main__":
    main()
