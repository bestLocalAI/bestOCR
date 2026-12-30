"""Public v1 interchange format. Gold, schema and worker are separate checks."""
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator

from document import encode, load, make_document, markdown
from run import run

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "fixtures"
SCHEMA = load(ROOT / "document.schema.json")


def audit(folder=FIX, replay=False, selection=None):
    request = load(folder / "input.json")
    if replay:
        results = ROOT/"results" if folder == FIX else ROOT/"results"/"challenge"
        request["ocr"] = load(results / "tesseract.json")
    if selection:
        for field in ("per_page_routes", "ocr"):
            request[field] = {str(n): request[field][str(n)] for n in selection
                              if str(n) in request[field]}
    return run(folder / "paper.pdf", request)


class DocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Draft202012Validator.check_schema(SCHEMA)
        cls.validator = Draft202012Validator(SCHEMA)
        cls.paper = audit()
        cls.challenge = audit(FIX/"challenge")

    def test_both_suites_and_sources_reconstruct_unchanged_markdown(self):
        for original in (self.paper, self.challenge, audit(replay=True), audit(FIX/"challenge", True)):
            doc = make_document(original)
            self.validator.validate(doc)
            expected = "\n\n".join(f"<!-- page {p['page']} -->\n\n{p['text']}"
                                   for p in original["pages"]) + "\n"
            self.assertEqual(markdown(doc).encode(), expected.encode())
            for p, raw in zip(doc["pages"], original["pages"], strict=True):
                for n, block in enumerate(p["blocks"], 1):
                    self.assertEqual(block["id"], f"p{p['page']}-b{n}")
                    lo, hi = block["output_range"]
                    self.assertEqual(raw["text"][lo:hi], block["text"])
                    self.assertEqual(raw["items"][block["item_index"]]["source"], block["source"])

    def test_sparse_example_is_stable_and_contains_no_raw_alternatives(self):
        doc = make_document(audit(selection=[7,2,4]))
        self.assertEqual(doc, load(FIX/"document.example.json"))
        self.assertEqual(doc["pdf_page_count"], 8)
        self.assertEqual(doc["pages"], [make_document(self.paper)["pages"][i] for i in [1,3,6]])
        self.assertNotIn("sc0re", encode(doc))
        self.assertIn("word_conflict", doc["pages"][2]["blocks"][1]["review_reasons"])
        self.assertIn("excluded_ocr", doc["pages"][1]["issues"])

    def test_eight_verified_paragraphs_share_one_alignment_item(self):
        page = make_document(self.challenge)["pages"][3]
        groups = {}
        for b in page["blocks"]:
            groups.setdefault(b["item_index"], []).append(b)
        group = max(groups.values(), key=len)
        self.assertEqual(len(group), 8)
        self.assertTrue(all(b["kind"] == "paragraph" for b in group))

    def test_scan_is_opaque_and_complete(self):
        scan = make_document(self.paper)["pages"][2]["blocks"]
        self.assertEqual(len(scan), 1)
        self.assertEqual(scan[0]["kind"], "scan")
        self.assertEqual(scan[0]["text"], self.paper["pages"][2]["text"])
        self.assertIn("\n\n", scan[0]["text"])

    def test_only_verified_structures_have_machine_fields(self):
        blocks = [b for p in make_document(self.paper)["pages"] for b in p["blocks"]]
        self.assertEqual([b["markup"] for b in blocks if b["kind"] == "table"], ["markdown", "html"])
        self.assertEqual([b["cells"][-1] for b in blocks if "cells" in b], [["B","50"],["Post","15"]])
        self.assertIn("z = x + 3", [b.get("latex") for b in blocks])
        uncertain = make_document(self.challenge)["pages"][2]["blocks"]
        fallback = [b for b in uncertain if b["kind"] in ("table", "math")]
        self.assertEqual(len(fallback), 2)
        for b in fallback:
            self.assertEqual(b["markup"], "plain")
            self.assertNotIn("cells", b)
            self.assertNotIn("latex", b)
            self.assertTrue(b["review_reasons"])

    def test_unicode_offsets_are_code_points(self):
        raw = deepcopy(self.paper)
        page = raw["pages"][1]
        page["items"] = [dict(text="𠮷e\u0301\n\n參與者", source="native", kind="text")]
        page["text"] = page["items"][0]["text"]
        blocks = make_document(raw)["pages"][1]["blocks"]
        self.assertEqual([b["output_range"] for b in blocks], [[0,3],[5,8]])

    def test_reject_empty_misordered_incomplete_or_stale_audit(self):
        for change in (lambda a: a.update(version=True), lambda a: a.update(pdf_page_count=7),
                       lambda a: a.update(pages=[]), lambda a: a["pages"].reverse(),
                       lambda a: a["pages"][0].update(review=False),
                       lambda a: a["pages"][0].update(text="stale"),
                       lambda a: a["pages"][0]["items"][0].update(output_range=[0,99]),
                       lambda a: a["pages"][2]["issues"].append("no_transcript")):
            raw = deepcopy(self.paper)
            change(raw)
            with self.assertRaises(ValueError):
                make_document(raw)

    def test_legacy_count_is_unknown_not_the_largest_selected_page(self):
        raw = audit(selection=[2])
        del raw["pdf_page_count"]
        doc = make_document(raw)
        self.validator.validate(doc)
        self.assertIsNone(doc["pdf_page_count"])

    def test_schema_rejects_wrong_version_leaks_and_unverified_structure(self):
        for field in (dict(version=2), dict(format="unknown"), dict(raw="private")):
            self.assertFalse(self.validator.is_valid(dict(make_document(self.paper), **field)))
        doc = make_document(self.challenge)
        table = next(b for b in doc["pages"][2]["blocks"] if b["kind"] == "table")
        table["cells"] = [["A","B"],["1","2"]]
        self.assertFalse(self.validator.is_valid(doc))

    def test_cli_and_integrity_check(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)/"result"
            subprocess.run([sys.executable, str(ROOT/"run.py"), str(FIX/"paper.pdf"),
                            str(FIX/"input.json"), "--out", str(out)], check=True, capture_output=True)
            cmd = [sys.executable, str(ROOT/"document.py"), str(out/"fusion.json")]
            path = out/"document.json"
            self.assertEqual(subprocess.check_output(cmd), path.read_bytes())
            check = cmd + ["--check", str(path), "--markdown", str(out/"transcript.md")]
            subprocess.run(check, check=True, capture_output=True)
            (out/"transcript.md").write_text("stale")
            self.assertNotEqual(subprocess.run(check, capture_output=True).returncode, 0)
            doc = load(path)
            doc["pages"][0]["blocks"][0]["id"] = "p1-b9"
            path.write_text(encode(doc))
            self.assertNotEqual(subprocess.run(check[:-2], capture_output=True).returncode, 0)
