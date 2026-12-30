"""In-memory PDFs exercising source order independently of OCR."""
import unittest

import pymupdf as fitz

from layout import extract
from run import process
from fusion import fuse


class ColumnOrder(unittest.TestCase):
    def setUp(self):
        doc = fitz.open()
        self.addCleanup(doc.close)
        self.page = doc.new_page(width=612, height=792)

    def put(self, x, y, text, size=11):
        self.page.insert_text((x, y), text, fontsize=size)

    def assert_coverage(self, page):
        source = {t["id"]: t for t in page["raw"]}
        refs = [r for b in page["native"] for r in b["refs"]]
        native = [n for r in refs for n in source[r].get("members", [r])]
        self.assertCountEqual(native + page["removed"], [r for r in source if r.startswith("n")])
        for block in page["native"]:
            for ref in block["refs"]:
                for raw_id in source[ref].get("members", [ref]):
                    self.assertEqual(source[raw_id].get("column"), block.get("column"))
                    self.assertEqual(source[raw_id]["kind"], "text")

    def test_staggered_baselines_off_center_gutter(self):
        # Both line starts are left of the page midline. The two baselines
        # never coincide, even though their vertical extents overlap.
        for i in range(3):
            self.put(277, 88 + i * 18, f"Right {i}")
            self.put(48, 80 + i * 18, f"Left {i}")
        page = extract(self.page)
        self.assertIn("columns", page["signals"])
        self.assertEqual([b["column"] for b in page["native"]], [0, 1])
        fallback = process(page, "text_direct")
        self.assertTrue(fallback["needs_ocr"])
        self.assertEqual(fallback["text"], "Left 0 Left 1 Left 2\n\nRight 0 Right 1 Right 2")
        self.assert_coverage(page)

    def test_column_equation_and_heading_between_spanning_blocks(self):
        self.put(215, 35, "A title over both columns", 19)
        self.put(330, 74, "Right first")
        self.put(48, 74, "Left first")
        self.put(330, 104, "Right heading", 18)
        self.put(123, 104, "x = 2", 14)
        self.put(330, 135, "Right last")
        self.put(48, 135, "Left last")
        self.put(290, 175, "z = 3", 15)
        for i in range(2):
            self.put(330, 210 + 16 * i, f"Right end {i}")
            self.put(48, 210 + 16 * i, f"Left end {i}")
        page = extract(self.page)
        blocks = page["native"]
        self.assertEqual([b["text"] for b in blocks], [
            "A title over both columns", "Left first", "x = 2", "Left last",
            "Right first", "Right heading", "Right last", "z = 3",
            "Left end 0\nLeft end 1", "Right end 0\nRight end 1"])
        self.assertEqual([b.get("column") for b in blocks], [None, 0, 0, 0, 1, 1, 1, None, 0, 1])
        self.assertEqual([b["text"] for b in blocks if b["kind"] == "math"], ["x = 2", "z = 3"])
        self.assert_coverage(page)

    def test_column_fraction_and_table_stay_in_place(self):
        for y in (80, 180):
            self.put(330, y, f"Right {y}")
            self.put(48, y, f"Left {y}")
        self.put(93, 132, "R =", 14)
        self.put(135, 120, "a + b")
        self.put(135, 145, "c + d")
        self.page.draw_line((125, 128), (175, 128))
        for x in (330, 400, 470):
            self.page.draw_line((x, 100), (x, 150))
        for y in (100, 125, 150):
            self.page.draw_line((330, y), (470, y))
        for i, (a, b) in enumerate([("Group", "N"), ("Pre", "10")]):
            self.put(340, 117 + i * 25, a)
            self.put(410, 117 + i * 25, b)
        page = extract(self.page)
        blocks = page["native"]
        self.assertEqual([b["kind"] for b in blocks], ["text", "math", "text", "text", "table", "text"])
        self.assertEqual(blocks[1]["fingerprint"], r"R =\frac{a + b}{c + d}")
        self.assertEqual([b["column"] for b in blocks], [0, 0, 0, 1, 1, 1])
        self.assert_coverage(page)

    def test_ocr_cannot_absorb_a_column_heading_into_body_text(self):
        for y in (74, 135):
            self.put(48, y, f"Left {y}")
            self.put(330, y, f"Right {y}")
        self.put(330, 104, "Right heading", 18)
        page = extract(self.page)
        receipt = "Left 74\n\nLeft 135\n\nRight 74\nRight heading\n\nRight 135"
        items, _, excluded = fuse(page["native"], receipt)
        self.assertEqual([i["text"] for i in items],
                         ["Left 74", "Left 135", "Right 74", "Right heading", "Right 135"])
        self.assertTrue(excluded)
        self.assert_coverage(page)

    def test_reversed_transcript_with_typeset_equations_keeps_original_evidence(self):
        # PDF drawing order and OCR order are both right-first. The two
        # equations have identical flattened strings, but different baselines.
        for x, label, dy in [(335, "B", 3), (45, "A", -5)]:
            self.put(x, 70, f"Sample {label}.")
            self.put(x, 148, f"Result {label}.")
            pos = x + 85
            for text, size, offset in [("y = x", 14, 0), ("2", 9, dy)]:
                self.put(pos, 110 + offset, text, size)
                pos += fitz.get_text_length(text, fontsize=size)
        page = extract(self.page)
        right = ["Sample B.", "$$y=x_2$$", "Result B."]
        left = ["Sample A.", "$$y=x^2$$", "Result A."]
        items, raw, excluded = fuse(page["native"], "\n\n".join(right + left))
        self.assertFalse(excluded)
        self.assertEqual([i["text"] for i in items], left + right)
        self.assertEqual([i["text"] for i in raw], right + left)
        self.assertEqual([i["ocr"][0] for i in items], ["o3", "o4", "o5", "o0", "o1", "o2"])
        self.assertTrue(all(i["order_repaired"] for i in items))
        self.assert_coverage(page)

    def test_one_pair_does_not_reorder_a_single_column(self):
        # The header has four independent text fragments but only one row.
        self.put(48, 80, "Publication")
        self.put(150, 80, "No. 4")
        self.put(330, 80, "Issue")
        self.put(450, 80, "December")
        self.put(48, 100, "Body text")
        page = extract(self.page)
        self.assertNotIn("columns", page["signals"])
        self.assertFalse(any("column" in b for b in page["native"]))
        self.assertEqual([b["text"] for b in page["native"]],
                         ["Publication", "No. 4", "Issue", "December", "Body text"])
        self.assert_coverage(page)

    def test_short_outer_titles_are_not_column_content(self):
        self.put(410, 45, "Overview", 20)
        self.put(48, 200, "Appendix", 20)
        for y in (100, 135):
            self.put(330, y, f"Right {y}")
            self.put(48, y, f"Left {y}")
        page = extract(self.page)
        self.assertEqual([b["text"] for b in page["native"]], [
            "Overview", "Left 100", "Left 135", "Right 100", "Right 135", "Appendix"])
        self.assertEqual([b.get("column") for b in page["native"]], [None, 0, 0, 1, 1, None])
        self.assert_coverage(page)

    def test_unpaired_long_line_belongs_to_wider_left_column(self):
        for y in (80, 140):
            self.put(354, y, f"Right {y}")
            self.put(48, y, f"Left {y}")
        middle = "The left column is wider than half of the printed page text."
        self.put(48, 110, middle)
        page = extract(self.page)
        self.assertGreater(page["raw"][-1]["box"][2], 306)
        self.assertLess(page["raw"][-1]["box"][2], 346)
        self.assertEqual([b["text"] for b in page["native"]], [
            "Left 80", middle, "Left 140", "Right 80", "Right 140"])
        self.assert_coverage(page)
