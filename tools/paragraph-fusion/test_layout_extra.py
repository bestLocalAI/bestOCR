"""Geometry regressions. All pages are created here from synthetic primitives."""
import unittest

import pymupdf as fitz

from layout import extract, plan
from run import process


def grid(page, x, y):
    for row in range(3):
        page.draw_line((x, y + row * 24), (x + 198, y + row * 24))
    for col in range(3):
        page.draw_line((x + col * 99, y), (x + col * 99, y + 48))
    for i, row in enumerate([("Phase", "N"), ("Pre", "39")]):
        for j, value in enumerate(row):
            page.insert_text((x + j * 99 + 8, y + i * 24 + 16), value)


def records(page):
    return [block["text"] for block in page["native"]]


class ReadingOrder(unittest.TestCase):
    def setUp(self):
        self.doc = fitz.open()
        self.addCleanup(self.doc.close)
        self.page = self.doc.new_page(width=612, height=792)

    def put(self, x, y, text, size=11):
        self.page.insert_text((x, y), text, fontsize=size)

    def extract(self):
        # Include PDF serialization and parsing in every test.
        with fitz.open(stream=self.doc.tobytes(), filetype="pdf") as pdf:
            return extract(pdf[0])

    def test_shifted_baselines_drive_triage_and_keep_column_wraps(self):
        for x, y, s in [(324, 98, "Later responses"), (54, 90, "Early responses"),
                        (324, 114, "were slower."), (54, 106, "were faster.")]:
            self.put(x, y, s)
        p = self.extract()
        self.assertEqual(records(p), ["Early responses\nwere faster.", "Later responses\nwere slower."])
        self.assertEqual(p["signals"], ["columns"])
        for stale in ("text_direct", "ocr_full"):
            self.assertEqual(plan(p, stale)[0], "render_suspect_pages")

    def test_local_structures_do_not_interrupt_the_opposite_column(self):
        self.put(324, 83, "The next group was tested.")
        self.put(54, 75, "We enrolled one group.")
        grid(self.page, 54, 100)
        self.put(390, 121, "z = x + 3", 14)
        self.put(324, 180, "Both estimates were positive.")
        self.put(54, 172, "Practice preceded testing.")
        p = self.extract()
        gold = ["We enrolled one group.", "Phase | N\nPre | 39", "Practice preceded testing.",
                "The next group was tested.", "z = x + 3", "Both estimates were positive."]
        self.assertEqual(records(p), gold)
        self.assertEqual(set(p["signals"]), {"columns", "math", "table"})
        self.assertEqual([b["kind"] for b in p["native"]], ["text", "table", "text", "text", "math", "text"])
        self.assertEqual(p["native"][1]["cells"], [["Phase", "N"], ["Pre", "39"]])
        ocr = list(gold)
        ocr[1] = "| Phase | N |\n| --- | --- |\n| Pre | 39 |"
        ocr[4] = "$$z = x + 3$$"
        result = process(p, "text_direct", dict(engine="fixture.synthetic", platform="synthetic",
                         model="scripted", runtime="fixture-1", quant="none", dpi=150,
                         degenerate=False, text="\n\n".join(ocr)))
        self.assertFalse(result["review"])
        self.assertEqual(result["text"], "\n\n".join(ocr))
        raw = {line["id"]: line for line in p["raw"]}
        for pos, block in enumerate(p["native"]):
            top = raw[block["refs"][0]]
            for ref in [top["id"]] + top.get("members", []):
                self.assertEqual(raw[ref]["column"], int(pos >= 3))
                self.assertEqual(raw[ref]["reading_index"], pos)

    def test_cross_column_table_splits_independent_bands(self):
        for y, name in [(72, "Upper"), (230, "Lower")]:
            for x, shift, side in [(324, 8, "right"), (54, 0, "left")]:
                self.put(x, y + shift, name + " " + side)
                self.put(x, y + shift + 16, "paragraph.")
        grid(self.page, 207, 132)
        p = self.extract()
        self.assertEqual(records(p), ["Upper left\nparagraph.", "Upper right\nparagraph.",
                                       "Phase | N\nPre | 39", "Lower left\nparagraph.",
                                       "Lower right\nparagraph."])
        raw = {line["id"]: line for line in p["raw"]}
        self.assertEqual([raw[b["refs"][0]]["band"] for b in p["native"]], [0, 0, 1, 2, 2])

    def test_column_fraction_preserves_numerator_before_denominator(self):
        self.put(54, 76, "The ratio used both counts.")
        self.put(324, 84, "No ratio was discarded.")
        self.put(93, 134, "R =", 14)
        self.put(138, 122, "a + b", 14)
        self.put(138, 149, "c + d", 14)
        self.page.draw_line((130, 130), (190, 130))
        self.put(324, 138, "Protocol versions agreed.")
        self.put(54, 186, "We used the same scale.")
        self.put(324, 194, "Timing was prespecified.")
        p = self.extract()
        self.assertEqual(p["native"][1].get("fingerprint"), r"R =\frac{a + b}{c + d}")
        self.assertEqual(records(p)[2:4], ["We used the same scale.", "No ratio was discarded."])

    def test_small_footer_follows_both_columns(self):
        for y in (72, 106):
            self.put(54, y, f"Left response {y}.")
            self.put(324, y, f"Right response {y}.")
        self.put(54, 740, "Supplementary note.", 8)
        self.assertEqual(records(self.extract())[-1], "Supplementary note.")

    def test_margin_annotations_do_not_make_a_second_body_column(self):
        for y in (70, 110):
            self.put(54, y, f"Observation {y}.")
            self.put(547, y, f"({y})", 9)
        p = self.extract()
        self.assertNotIn("columns", p["signals"])
        self.assertEqual(records(p), ["Observation 70.", "(70)", "Observation 110.", "(110)"])

    def test_table_beside_wrapped_paragraph(self):
        grid(self.page, 324, 70)
        self.put(54, 86, "A single table")
        self.put(54, 102, "summarizes the counts.")
        p = self.extract()
        self.assertEqual(records(p), ["A single table\nsummarizes the counts.", "Phase | N\nPre | 39"])
        self.assertIn("columns", p["signals"])

    def test_isolated_heading_splits_bands_but_local_heading_stays_in_its_column(self):
        for y, name in [(72, "Upper"), (220, "Lower")]:
            for x, side in [(324, "right"), (54, "left")]:
                self.put(x, y, name + " " + side)
                self.put(x, y + 16, "paragraph.")
        self.put(54, 152, "Section II", 19)
        self.put(324, 270, "Details", 18)
        self.put(54, 270, "A final observation.")
        self.assertEqual(records(self.extract()), ["Upper left\nparagraph.", "Upper right\nparagraph.",
                                                   "Section II", "Lower left\nparagraph.",
                                                   "A final observation.", "Lower right\nparagraph.", "Details"])

    def test_one_left_aligned_equation_and_inline_prose(self):
        self.put(54, 80, "We used n = 32 observations.")
        self.put(54, 125, "x = y + 2.75", 13)
        p = self.extract()
        self.assertEqual([b["kind"] for b in p["native"]], ["text", "math"])
        self.assertEqual(plan(p, "text_direct")[0], "render_suspect_pages")


if __name__ == "__main__":
    unittest.main()
