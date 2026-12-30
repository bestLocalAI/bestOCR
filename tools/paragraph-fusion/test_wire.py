"""Run the same incompatible wire payloads through Python and the Swift replay."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

from document import make_document, parts
from wire import decode, encode, load

ROOT = Path(__file__).resolve().parent


def mutations(doc):
    def raw(d):
        return encode(d).encode("utf-8")
    good = raw(doc)
    # Duplicate keys are invalid even when identical, escaped or nested.
    yield "duplicate", good.replace(b'"page":', b'"page":1,"page":', 1)
    yield "escaped-key", good.replace(b'"review":', b'"revi\\u0065w":true,"review":', 1)
    yield "extra", good.replace(b'"blocks":', b'"unknown":null,"blocks":', 1)
    yield "explicit-null", good.replace(b'"id":', b'"latex":null,"id":', 1)
    yield "float", good.replace(b'"version":2', b'"version":2.0')
    yield "exponent", good.replace(b'"version":2', b'"version":2e0')
    yield "negative-zero", good.replace(b'"item_index":0', b'"item_index":-0', 1)
    yield "trailing", good + b'{}'
    yield "bom", b'\xef\xbb\xbf' + good
    yield "utf16", good.decode().encode("utf-16")
    yield "alternate-escape", good.replace(b'bestocr.', b'bestocr\\u002e')
    yield "invalid-scalar", good.replace(b'bestocr.', b'bestocr\\ud800')
    yield "whitespace", good.replace(b'{"format"', b'{ "format"')
    yield "crlf", good[:-1] + b'\r\n'
    yield "missing-lf", good[:-1]
    yield "unknown-version", raw(dict(doc, version=3))
    yield "unsafe-number", raw(dict(doc, pdf_page_count=2**53))
    for name, change in [
        ("block-id", lambda p: p["blocks"][0].update(id="p99-b1")),
        ("duplicate-block", lambda p: p["blocks"][1].update(id=p["blocks"][0]["id"])),
        ("range", lambda p: p["blocks"][0].update(output_range=[0,999])),
        ("item-gap", lambda p: p["blocks"][0].update(item_index=1)),
        ("wrong-route", lambda p: p.update(route="ocr_full")),
        ("wrong-review", lambda p: p.update(review=not p["review"])),
        ("unsupported-issue", lambda p: p.update(issues=["no_transcript"], review=True)),
        ("newline-in-flag", lambda p: p.update(issues=["review\n"], review=True)),
    ]:
        other = deepcopy(doc)
        change(other["pages"][0])
        yield name, raw(other)
    for p, page in enumerate(doc["pages"]):
        for n, b in enumerate(page["blocks"]):
            for key in ("cells", "latex", "inline_math"):
                if key not in b:
                    continue
                other = deepcopy(doc)
                block = other["pages"][p]["blocks"][n]
                if key == "cells":
                    block[key][-1][-1] += "0"
                elif key == "latex":
                    block[key] += "-1"
                else:
                    block[key][0][1] -= 1
                yield f"{key}-{p}-{n}", raw(other)


def vectors(doc):
    cases = {}
    for name, data in mutations(doc):
        try:
            decode(data)
        except ValueError:
            cases[name] = base64.b64encode(data).decode("ascii")
        else:
            raise AssertionError(f"Accepted invalid case: {name}")
    return cases


class WireTests(unittest.TestCase):
    def setUp(self):
        self.path = ROOT/"fixtures/document.example.json"
        self.doc = decode(self.path.read_bytes())

    def test_closed_wire(self):
        cases = vectors(self.doc)
        self.assertGreaterEqual(len(cases), 27)
        self.assertEqual(encode(self.doc).encode(), self.path.read_bytes())

    def test_same_text_in_two_paragraphs_does_not_duplicate_math(self):
        # Native "$x$ x" gets a cut and only its second x becomes math.
        item = dict(kind="text", source="native_words_ocr_layout", text="$x$\n\n$x$",
                    cuts=[[3,4,"\n\n"]], inline=[[4,5,"$x$"]])
        first, second = parts(item)
        self.assertEqual(first[2:], ("plain", {}))
        self.assertEqual(second[2:], ("inline_latex", {"inline_math": [[0,3]]}))

    def test_inline_spans_include_earlier_edits_and_unicode(self):
        item = dict(kind="text", source="native_words_ocr_layout", text="𠮷 $x$ 及 \\(y\\)",
                    inline=[[2,3,"$x$"], [6,7,r"\(y\)"]])
        self.assertEqual(list(parts(item))[0][-1]["inline_math"], [[2,5],[8,13]])
        item["inline"][1][0] = 5
        with self.assertRaises(ValueError):
            list(parts(item))

    def test_stale_audit_edit_is_not_relocated_by_search(self):
        item = dict(kind="text", source="native_words_ocr_layout", text="A $x$ and $x$",
                    inline=[[0,1,"$x$"]])
        with self.assertRaises(ValueError):
            list(parts(item))

    def test_shape_is_not_sufficient(self):
        table = self.doc["pages"][1]["blocks"][2]
        for patch in [dict(markup="markdown"), dict(cells=[["Time","Mean"],["Pre","12"],["Post","150"]]),
                      dict(cells=[["Time","Mean"],["Pre"],["Post","15"]])]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                table.update(patch)
                decode(encode(self.doc).encode())
            self.doc = load(self.path)
            table = self.doc["pages"][1]["blocks"][2]

    def test_raw_scan_cannot_introduce_a_fake_page(self):
        text = "原件\n\n<!-- page 9 -->\n\n$$x=2$$"
        entry = dict(kind="page", source="ocr_page", text=text, ocr=["o0"])
        page = dict(route="ocr_full", page=2, text=text, items=[entry],
                    review=False, issues=[], excluded=[],
                    ocr_blocks=[dict(id="o0", kind="page", text=text)])
        doc = make_document(dict(version=1, pages=[page]))
        self.assertEqual(len(doc["pages"]), 1)
        self.assertEqual(doc["pages"][0]["blocks"][0]["text"], text)
        self.assertEqual(doc["pages"][0]["blocks"][0]["markup"], "verbatim")

    def test_conflicting_audit_grid_does_not_create_a_document(self):
        from test_document import audit
        data = audit(selection=[4])
        table = next(b for b in data["pages"][0]["ocr_blocks"] if b["kind"] == "table")
        table["cells"][-1][-1] = "150"
        with self.assertRaises(ValueError):
            make_document(data)

    def test_group_source_and_conflicting_reasons(self):
        page = self.doc["pages"][2]
        page["blocks"][1]["item_index"] = 0
        with self.assertRaises(ValueError):
            decode(encode(self.doc).encode())

    def test_noncanonical_flags_and_hidden_duplicate(self):
        self.doc["pages"][1]["issues"] = ["z", "a"]
        with self.assertRaises(ValueError):
            decode(encode(self.doc).encode())
        self.doc["pages"][1]["issues"] = ["a", "a"]
        with self.assertRaises(ValueError):
            decode(encode(self.doc).encode())


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    cases = vectors(decode((directory/"scripted-document.json").read_bytes()))
    (directory/"invalid-wire.json").write_text(json.dumps(cases))
    print(f"Rejected {len(cases)} invalid wire cases in Python")
