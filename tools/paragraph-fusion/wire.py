"""Normative bestocr.document v2 reader. Schema covers shape, this module covers meaning."""
from functools import lru_cache
import json
from pathlib import Path
import re

from math_validation import math_plain
from structures import table_rows, valid_inline

MAX_INT = (1 << 53) - 1
SOURCES = {
    "text_direct": {"native"},
    "render_suspect_pages": {"native_words_ocr_layout", "native_fallback",
                             "ocr_structure", "native_verified_structure"},
    "ocr_full": {"ocr_page", "native_fallback"},
}


def require(ok):
    if not ok:
        raise ValueError("Invalid or inconsistent document")


def unique_keys(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def reject_number(_):
    raise ValueError("Noncanonical number")


def load(path):
    # Fusion audits include floating point layout evidence. Never use this
    # permissive number grammar for a standard document.
    return json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=unique_keys,
                      parse_constant=reject_number)


def encode(document):
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False) + "\n"


@lru_cache(maxsize=1)
def schema():
    from jsonschema import Draft202012Validator
    return Draft202012Validator(load(Path(__file__).with_name("document.schema.json")))


def body(text, inline=False):
    raw = text if inline else text.strip()
    pairs = (("$", "$"), (r"\(", r"\)")) if inline else (("$$", "$$"), (r"\[", r"\]"))
    for left, right in pairs:
        if raw.startswith(left) and raw.endswith(right):
            value = raw[len(left):-len(right)].strip()
            require(value and math_plain(value) is not None)
            if inline:
                require("\n" not in raw and valid_inline(value))
            return value
    raise ValueError("Invalid formula delimiters")


def check_content(b):
    text, kind, markup = b["text"], b["kind"], b["markup"]
    if kind in {"heading", "paragraph"}:
        require("\n\n" not in text)
        last = 0
        for start, end in b.get("inline_math", []):
            require(last <= start < end <= len(text))
            body(text[start:end], inline=True)
            last = end
    elif markup == "latex":
        require(body(text) == b["latex"])
    elif kind == "table" and markup != "plain":
        require((markup == "html") == text.lstrip().lower().startswith("<table"))
        require(b["cells"] == table_rows(text))


def check_flags(flags):
    require(flags == sorted(set(flags)))
    require(all(re.fullmatch("[a-z][a-z0-9_]*", flag) for flag in flags))


def validate(document):
    require(schema().is_valid(document))
    previous = 0
    count = document["pdf_page_count"]
    for page in document["pages"]:
        number, blocks = page["page"], page["blocks"]
        require(previous < number <= (count if count is not None else MAX_INT))
        previous = number
        issues = page["issues"]
        check_flags(issues)
        require("no_transcript" not in issues)
        review = bool(issues)
        cursor, last = 0, -1
        for index, b in enumerate(blocks):
            require(b["id"] == f"p{number}-b{index+1}")
            require(b["source"] in SOURCES[page["route"]])
            require(b["kind"] != "scan" or len(blocks) == 1)
            reasons = b["review_reasons"]
            check_flags(reasons)
            review |= bool(reasons)
            require(b["item_index"] in (last, last+1))
            if b["item_index"] == last:
                prior = blocks[index-1]
                require(b["kind"] in {"heading", "paragraph"})
                require(all(prior[k] == b[k] for k in ("source", "kind", "review_reasons")))
            last = b["item_index"]
            end = cursor + len(b["text"])
            require(b["output_range"] == [cursor, end])
            cursor = end + 2
            check_content(b)
        require(page["review"] == review)
    return document


def decode(data):
    # Exact bytes reject duplicate/extra keys, alternate escapes, -0, 1.0,
    # lone surrogates, trailing values, BOM, CRLF and non-UTF-8 encodings.
    doc = json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys,
                     parse_float=reject_number, parse_constant=reject_number)
    require(encode(doc).encode("utf-8") == data)
    return validate(doc)
