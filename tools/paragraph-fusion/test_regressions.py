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
            self.assertFalse((output / "document.json").exists())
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


class ColumnFlow(unittest.TestCase):
    def test_equation_inside_one_column_does_not_split_the_other(self):
        with fitz.open() as doc:
            page = doc.new_page(width=612, height=792)
            for y, left, right in [(90,"Left first.","Right first."),
                                   (122,"x = 2","Right second."),
                                   (154,"Left last.","Right last.")]:
                page.insert_text((336, y), right)
                page.insert_text((145 if y == 122 else 54, y), left)
            actual = extract(page)
        self.assertEqual([t["text"] for t in actual["native"]],
                         ["Left first.","x = 2","Left last.","Right first.","Right second.","Right last."])
        self.assertEqual(actual["native"][1]["kind"], "math")
        self.assertIn("columns", actual["signals"])

    def test_one_column_table_and_spanning_heading(self):
        from layout import reading_order
        def block(x, y, width, text, kind="text"):
            return dict(box=[x,y,x+width,y+13], kind=kind, text=text, size=11)
        rows = [block(50,70,180,"left"), block(330,70,190,"right"),
                block(50,90,155,"table","table"), block(330,90,160,"note"),
                block(50,140,455,"section"), block(50,180,190,"new left"),
                block(330,180,170,"new right"), block(50,205,180,"continued"),
                block(330,205,180,"end")]
        ordered, cols = reading_order(rows, 612)
        self.assertTrue(cols)
        self.assertEqual([b["text"] for b in ordered], [
            "left","table","right","note","section","new left","continued","new right","end"])

    def test_inline_statistic_stays_prose(self):
        with fitz.open() as doc:
            page = doc.new_page(width=612, height=792)
            page.insert_text((190,100),"The mean score was significant (p = 0.02).")
            self.assertEqual(extract(page)["native"][0]["kind"], "text")


class DamagedMarkup(unittest.TestCase):
    def test_unclosed_math_does_not_swallow_the_next_formula(self):
        for opener in ("$$broken", r"\[broken", "<table><tr>"):
            pieces = parse(opener + "\n\nGood paragraph.\n\n$$x=2$$\n\nAfter")
            self.assertEqual([b["text"] for b in pieces],
                             [opener, "Good paragraph.", "$$x=2$$", "After"])
            self.assertFalse(pieces[0]["valid"])
            self.assertTrue(pieces[2]["valid"])
            self.assertEqual(pieces[2]["lines"], [5,5])

    def test_extra_opener_without_a_blank_line(self):
        pieces = parse("$$x = 3\n$$y = 4$$\nNext")
        self.assertEqual([b["valid"] for b in pieces], [False, True, True])

    def test_tex_commands_need_token_boundaries(self):
        native = [dict(kind="math", text="a × b", refs=["n"])]
        for raw, expected in [(r"$$a \times b$$", "ocr_structure"),
                              (r"$$a \timesb$$", "native_fallback")]:
            self.assertEqual(fuse(native, raw)[0][0]["source"], expected)

    def test_inline_math_cannot_consume_its_neighbor(self):
        native = [dict(kind="text", text="We use ax for the index.", refs=["n"])]
        out = fuse(native, "We use a$x$ for the index.")[0][0]
        self.assertEqual(out["text"], native[0]["text"])
        self.assertEqual(out["source"], "native_fallback")


class Evaluation(unittest.TestCase):
    def test_score_uses_original_ids_even_on_subset(self):
        from evaluate import score
        selected = [2, 7, 8]
        request = dict(DATA,
                       per_page_routes={str(n):DATA["per_page_routes"][str(n)] for n in selected},
                       ocr={str(n):DATA["ocr"][str(n)] for n in selected if n != 2})
        rows = run(PDF, request)["pages"]
        gold = json.loads((ROOT / "fixtures/gold.json").read_text())
        result = score(gold, rows, request["ocr"])
        self.assertEqual(result["fused_document"]["exact"], 3)
        self.assertEqual(result["fused_requested"]["exact"], 2)
        self.assertEqual(result["total_protected"], 2)

    def test_no_ocr_subset_has_no_error_rate(self):
        from evaluate import score
        rows = run(PDF, dict(version=1, per_page_routes={"2": "text_direct"}))["pages"]
        gold = json.loads((ROOT / "fixtures/gold.json").read_text())
        result = score(gold, rows, {})
        self.assertIsNone(result["raw_requested"]["ter"])
        self.assertEqual(result["fused_document"]["exact"], 1)

    def test_incomplete_run_cannot_be_scored_as_complete(self):
        from evaluate import score
        rows = run(PDF, dict(version=1, per_page_routes={"3": "ocr_full"}))["pages"]
        gold = json.loads((ROOT / "fixtures/gold.json").read_text())
        with self.assertRaises(ValueError):
            score(gold, rows, {"3":dict(DATA["ocr"]["3"], text="")})

    def test_missing_engine_does_not_discard_other_measurements(self):
        from unittest.mock import patch
        from evaluate import main
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "eval"
            with patch("sys.argv", ["evaluate.py","--out",str(out),"--tesseract","--poppler"]), \
                 patch("evaluate.subprocess.check_output", side_effect=FileNotFoundError("unavailable")), \
                 patch("sys.__stdout__"), self.assertRaises(SystemExit) as ex:
                main()
            self.assertEqual(ex.exception.code, 2)
            self.assertEqual(set(json.loads((out/"unavailable.json").read_text())), {"tesseract","poppler"})
            metrics = json.loads((out/"metrics.json").read_text())
            self.assertIn("scripted", metrics)
            self.assertNotIn("tesseract", metrics)


class RepeatedLayers(unittest.TestCase):
    def test_only_same_position_and_same_content_can_be_collapsed(self):
        with fitz.open() as doc:
            page = doc.new_page()
            for y in [40, 40, 80]:
                page.insert_text((40, y), "This statement appears twice.")
            layout = extract(page)
        for route, receipt in (("text_direct", None), ("render_suspect_pages", dict(
                DATA["ocr"]["1"], text="This statement appears twice.\n\nThis statement appears twice."))):
            result = process(layout, route, receipt)
            self.assertEqual(result["text"].count("appears twice"), 2)
            self.assertEqual(len(result["raw"]), 3)
            self.assertEqual(result["overprints"], {"n1": "n0"})
            self.assertEqual([ref for item in result["items"] for ref in item["refs"]], ["n0","n2"])
            self.assertTrue(result["review"])

    def test_conflicting_layers_do_not_silently_disappear(self):
        with fitz.open() as doc:
            page = doc.new_page()
            for value in ("N = 45", "N = 48"):
                page.insert_text((50, 90), value)
            result = process(extract(page), "text_direct")
        self.assertIn("N = 45", result["text"])
        self.assertIn("N = 48", result["text"])
        self.assertIn("overlap_conflict", result["issues"])
        self.assertTrue(result["review"])


class SelectedBenchmark(unittest.TestCase):
    def test_original_page_selection_reaches_all_comparisons(self):
        from unittest.mock import patch
        from evaluate import main
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "subset"
            with patch("sys.argv", ["evaluate.py","--out",str(out),"--pages","8","2","7","--poppler"]), \
                 patch("evaluate.subprocess.check_output", return_value="text") as extract_text, \
                 patch("sys.__stdout__"):
                main()
            metrics = json.loads((out/"metrics.json").read_text())
            self.assertEqual(metrics["suspect_only"]["pages"], [7,8])
            self.assertEqual(metrics["suspect_only"]["scripted_fused"]["exact"], 2)
            self.assertEqual(metrics["scripted"]["fused_document"]["exact"], 3)
            self.assertEqual([x.args[0][3] for x in extract_text.call_args_list], ["7","8"])


class PartialLayerRouting(unittest.TestCase):
    def test_layout_signal_does_not_override_full_scan(self):
        with fitz.open(PDF) as original, fitz.open() as doc:
            page = doc.new_page(width=612, height=792)
            page.insert_image((0,0,612,300), pixmap=original[2].get_pixmap(), keep_proportion=False)
            page.insert_text((290,330), "x = 2")
            layer = extract(page)
        self.assertIn("math", layer["signals"])
        self.assertEqual(plan(layer, "ocr_full"), ("ocr_full", "partial_layer"))
        receipt = dict(DATA["ocr"]["3"], text=DATA["ocr"]["3"]["text"]+"\n\n$$x = 2$$")
        self.assertEqual(process(layer, "ocr_full", receipt)["text"], receipt["text"])
        self.assertIn("no_transcript", process(layer, "ocr_full")["issues"])
        self.assertEqual(plan(layer, "render_suspect_pages")[0], "render_suspect_pages")

    def test_empty_tesseract_version_is_a_local_failure(self):
        from unittest.mock import patch
        from local_ocr import LocalError, recognize
        with fitz.open(PDF) as doc, patch("local_ocr.subprocess.check_output", return_value=""):
            with self.assertRaises(LocalError):
                recognize(doc[0], "tesseract", dpi=72)
