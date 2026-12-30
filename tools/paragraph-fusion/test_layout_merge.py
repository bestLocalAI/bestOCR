"""Cross-check off-centre gutters with consolidated tables and source provenance."""
import unittest

import pymupdf as fitz

from layout import extract
from test_layout_extra import grid


class UnequalTableColumns(unittest.TestCase):
    def test_table_and_overprint_retain_reading_positions(self):
        with fitz.open() as doc:
            page = doc.new_page(width=612, height=792)
            # The right column's table crosses the physical page centre.
            grid(page, 275, 70)
            page.insert_text((54, 80), "A test")
            for _ in range(2):
                page.insert_text((54, 96), "paragraph.")
            page.insert_text((54, 703), "Footnote.", fontsize=8)
            result = extract(page)
        self.assertEqual([b["text"] for b in result["native"]],
                         ["A test\nparagraph.", "Phase | N\nPre | 39", "Footnote."])
        self.assertEqual([b.get("column") for b in result["native"]], [0, 1, None])
        self.assertEqual(result["native"][1]["cells"], [["Phase", "N"], ["Pre", "39"]])
        raw = {t["id"]: t for t in result["raw"]}

        def position(ref):
            return tuple(raw[ref][key] for key in ("band", "column", "reading_index"))

        table = result["native"][1]["refs"][0]
        for ref in [table, *raw[table]["members"]]:
            self.assertEqual(position(ref), (0, 1, 2))
        self.assertEqual(len(result["overprints"]), 1)
        for copy, original in result["overprints"].items():
            self.assertEqual(position(copy), position(original))
            self.assertEqual(position(copy), (0, 0, 1))

    def test_table_beside_fragments_of_a_single_row_is_not_column_evidence(self):
        with fitz.open() as doc:
            page = doc.new_page(width=612, height=792)
            grid(page, 324, 70)
            page.insert_text((54, 82), "Piece A")
            page.insert_text((148, 82), "Piece B")
            result = extract(page)
        self.assertNotIn("columns", result["signals"])
        self.assertFalse(any("column" in b for b in result["native"]))
