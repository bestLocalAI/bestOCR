"""Regressions for mixed image pages, malformed markup and failed delivery."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import pymupdf as fitz
from fusion import fuse, parse, table_rows
from layout import extract, plan
from run import process, run

ROOT = Path(__file__).resolve().parent
PDF = ROOT / "fixtures/paper.pdf"
DATA = json.loads((ROOT / "fixtures/input.json").read_text())


class IncompleteScans(unittest.TestCase):
    @staticmethod
    def footer_scan():
        with fitz.open(PDF) as original, fitz.open() as doc:
            pix = original[2].get_pixmap()
            page = doc.new_page(width=612, height=792)
            for top in (0, 360):
                page.insert_image((0, top, 612, top + 360), pixmap=pix, keep_proportion=False)
            page.insert_text((270, 780), "Page 1")
            return extract(page)

    def test_tiled_scan_with_footer(self):
        page = self.footer_scan()
        self.assertGreater(page["image_fraction"], .9)
        self.assertEqual(plan(page, "text_direct"), ("ocr_full", "image_dominant"))

    def test_partial_text_cannot_replace_missing_scan(self):
        page = self.footer_scan()
        for receipt in (None, dict(DATA["ocr"]["3"], degenerate=True)):
            result = process(page, "ocr_full", receipt)
            self.assertIn("no_transcript", result["issues"])
            self.assertFalse(result["text"])
            self.assertEqual(result["raw"][0]["text"], "Page 1")

    def test_corrupt_layer_is_not_a_successful_fallback(self):
        with fitz.open(PDF) as doc:
            page = extract(doc[1])
        page["usable"] = False
        self.assertIn("no_transcript", process(page, "text_direct")["issues"])

    def test_missing_scan_keeps_diagnostics_only(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "request.json"
            output = Path(tmp) / "new"
            path.write_text(json.dumps(dict(DATA, ocr={})))
            cli = subprocess.run([sys.executable, str(ROOT/"run.py"), str(PDF), str(path),
                                  "--out", str(output)], capture_output=True)
            self.assertEqual(cli.returncode, 2)
            self.assertTrue((output / "fusion.json").is_file())
            self.assertFalse((output / "transcript.md").exists())
            self.assertEqual(output.stat().st_mode & 0o077, 0)

    def test_invalid_envelope(self):
        for bad in ({"version": 1}, dict(DATA, version=True), dict(DATA, version=1.0)):
            with self.assertRaises(ValueError):
                run(PDF, bad)


class Structure(unittest.TestCase):
    def test_reject_wrong_delimiter_or_body_width(self):
        for raw in ("| A | B |\n| --- |\n| C | D |",
                    "| A | B |\n| --- | --- |\n| C | D ||"):
            self.assertFalse(table_rows(raw))

    def test_preserve_empty_edge_cells(self):
        self.assertEqual(table_rows("| A | B |\n| --- | --- |\n| C ||"), [["A","B"],["C",""]])

    def test_unframed_markdown_table_is_atomic(self):
        table = "Group | N\n--- | ---\nA | 70\nB | 50"
        blocks = parse("Before\n" + table + "\nAfter")
        self.assertEqual([b["kind"] for b in blocks], ["text","table","text"])
        self.assertEqual(blocks[1]["text"], table)
        native = [dict(kind="table", text="Group | N\nA | 70\nB | 50", refs=["t0"])]
        self.assertEqual(fuse(native, table)[0][0]["source"], "ocr_structure")

    def test_repeated_normalized_structures_are_not_arbitrarily_assigned(self):
        native = [dict(kind="math", text="x = 2", refs=[str(i)]) for i in range(2)]
        items, _, _ = fuse(native, "$$x=2$$\n\n$$x=2$$")
        self.assertEqual([item["source"] for item in items], ["ocr_structure"]*2)
        items, _, _ = fuse(native, "$$x=2$$")
        self.assertEqual([item["reason"] for item in items], ["ambiguous_repeat"]*2)

    def test_preserve_cjk_across_blocks(self):
        native=[dict(kind="text", text=t, refs=[str(i)]) for i,t in enumerate(["學生先","回答問題。"])]
        self.assertEqual(fuse(native,"學生先回答問題。")[0][0]["text"], "學生先回答問題。")


class CostBounds(unittest.TestCase):
    def test_repeated_prose_avoids_quadratic_candidate_matcher(self):
        from unittest.mock import patch
        blocks = [dict(kind="text", text="sample " * 60 + str(i), refs=[f"n{i}"])
                  for i in range(24)]
        transcript = "\n\n".join(t["text"] for t in blocks)
        with patch("fusion.SequenceMatcher", side_effect=AssertionError("unexpected slow path")):
            items, _, excluded = fuse(blocks, transcript)
        self.assertFalse(excluded)
        self.assertEqual([x["refs"] for x in items], [x["refs"] for x in blocks])
        self.assertEqual("\n\n".join(x["text"] for x in items), transcript)

    def test_budget_applies_before_parsing(self):
        from unittest.mock import patch
        blocks = [dict(kind="text", text="Original.", refs=["n0"])]
        with patch("fusion.parse", side_effect=AssertionError("over budget")):
            items, rejected, excluded = fuse(blocks, "X" * 50001)
        self.assertEqual(items[0]["text"], "Original.")
        self.assertEqual(items[0]["reason"], "alignment_budget")
        self.assertEqual(rejected[0]["id"], excluded[0]["id"])
