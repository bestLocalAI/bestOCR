"""Small ruled PDFs with independent grid and transcription expectations."""
import unittest

import pymupdf as fitz
from fusion import fuse, table_rows
from layout import extract
from run import process


def grid(rows, *, merge_header=False, script=False, overprint=False):
    with fitz.open() as doc:
        page = doc.new_page()
        for i in range(len(rows)+1):
            page.draw_line((50, 50+50*i), (350, 50+50*i))
        for x in (50, 200, 350):
            top = 100 if merge_header and x == 200 else 50
            page.draw_line((x, top), (x, 50+50*len(rows)))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                point = (58+150*j, 69+50*i)
                if not value:
                    continue
                page.insert_text(point, value)
                if overprint:
                    page.insert_text(point, value)
                if script and (i,j) == (1,0):
                    page.insert_text((point[0]+fitz.get_text_length(value), point[1]-4), "2", fontsize=7)
        return extract(page)


PIPES = [["A|B", "N"], ["X|Y", "10"]]
PLAIN = [["Group", "N"], ["A", "12"]]


class CellEvidence(unittest.TestCase):
    def verify(self, page, ocr, accept):
        receipt = dict(engine="fixture.synthetic", platform="synthetic", model="scripted",
                       runtime="fixture", dpi=150, quant="none", text=ocr, degenerate=False)
        result = process(page, "text_direct", receipt)
        self.assertEqual(result["route"], "render_suspect_pages")
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(item["refs"], ["t0"])
        if accept:
            self.assertEqual(item["source"], "ocr_structure")
            self.assertEqual(item["text"], ocr)
            self.assertEqual(item["ocr"], ["o0"])
            self.assertFalse(result["excluded"])
        else:
            self.assertEqual(item["source"], "native_fallback")
            self.assertEqual(item["text"], page["native"][0]["text"])
            self.assertTrue(result["review"])
            self.assertEqual([e["id"] for e in result["excluded"]], ["o0"])
        return result

    def test_pipe_is_not_evidence_of_an_extra_column(self):
        self.verify(grid(PIPES), "| A | B | N |\n| --- | --- | --- |\n| X | Y | 10 |", False)

    def test_escaped_markdown_preserves_original_cell(self):
        self.verify(grid(PIPES), "| A\\|B | N |\n| --- | --- |\n| X\\|Y | 10 |", True)

    def test_html_entities_are_compared_as_cell_text(self):
        self.verify(grid(PIPES), "<table><tr><th>A&#124;B</th><th>N</th></tr>"
                    "<tr><td>X|Y</td><td>10</td></tr></table>", True)

    def test_multiline_cell_stays_in_its_row(self):
        page = grid([["Study", "N"], ["Before\npractice", "10"]])
        self.verify(page, "Study | N\n--- | ---\nBefore practice | 10", True)
        self.verify(page, "Study | N\n--- | ---\nBefore | practice 10", False)
        table = page["raw"][-1]
        self.assertEqual(table["cells"][1][0], "Before\npractice")
        self.assertEqual(table["cell_refs"], [[["n0"],["n1"]],[["n2","n3"],["n4"]]])

    def test_empty_cell_is_not_a_merge_or_zero(self):
        page = grid([["Group", "N"], ["A", ""], ["B", "0"]])
        self.verify(page, "|Group|N|\n|---|---|\n|A||\n|B|0|", True)
        self.verify(page, "|Group|N|\n|---|---|\n|A|0|\n|B||", False)
        self.assertEqual(page["raw"][-1]["cell_refs"][1][1], [])

    def test_merged_header_cannot_be_invented_as_empty_cell(self):
        page = grid([["Summary", ""], ["A", "12"], ["B", "18"]], merge_header=True)
        self.verify(page, "|Summary||\n|---|---|\n|A|12|\n|B|18|", False)

    def test_flattened_superscript_is_not_verified(self):
        page = grid([["Variable", "N"], ["x", "12"]], script=True)
        self.verify(page, "Variable | N\n--- | ---\nx2 | 12", False)

    def test_duplicate_paint_does_not_multiply_cell_references(self):
        page = grid(PLAIN, overprint=True)
        self.verify(page, "Group | N\n--- | ---\nA | 12", True)
        table = page["raw"][-1]
        refs = [ref for row in table["cell_refs"] for cell in row for ref in cell]
        self.assertEqual(refs, table["members"])
        self.assertEqual(len(set(refs)), 4)

    def test_two_grids_with_same_flat_text_are_not_repetitions(self):
        a = grid(PIPES)["native"][0]
        b = dict(a, refs=["t1"], cells=[["A","B","N"],["X","Y","10"]])
        items, _, _ = fuse([a,b], "A | B | N\n--- | --- | ---\nX | Y | 10")
        self.assertEqual([i["source"] for i in items], ["native_fallback","ocr_structure"])

    def test_self_closing_cell_is_not_a_valid_html_cell(self):
        self.assertFalse(table_rows("<table><tr><th>A</th><th>B</th></tr>"
                                    "<tr><td/><td>10</td></tr></table>"))

    def test_terminal_escaped_pipe_is_not_a_border(self):
        self.assertEqual(table_rows("Group | Value\n--- | ---\nA | x\\|"),
                         [["Group","Value"],["A","x|"]])

    def test_parser_runs_once_per_ocr_table_and_does_not_change_ids(self):
        from unittest.mock import patch
        table = grid(PLAIN)["native"][0]
        count = 35
        blocks = [dict(table, refs=[f"t{i}"]) for i in range(count)]
        raw = "\n\n".join(["Group | N\n--- | ---\nA | 12"] * count)
        with patch("fusion.table_rows", wraps=table_rows) as parser:
            items, ocr, excluded = fuse(blocks, raw)
            self.assertEqual(parser.call_count, count)
        self.assertFalse(excluded)
        self.assertEqual([item["ocr"] for item in items], [[f"o{i}"] for i in range(count)])
        self.assertEqual(ocr[0]["cells"], PLAIN)

    def test_cell_disagreement_keeps_all_pdf_source_text(self):
        from unittest.mock import patch
        from pymupdf.table import Table
        with patch.object(Table, "extract", return_value=[["Group","N"],["A","1"]]):
            page = grid(PLAIN)
        result = self.verify(page, "Group | N\n--- | ---\nA | 1", False)
        self.assertIn("12", result["text"])
        self.assertEqual(result["items"][0]["reason"], "cell_text_mismatch")

    def test_one_changed_cell_anywhere_rejects_entire_table(self):
        from itertools import product
        rows = [["Label","N"],["Baseline","15"],["Interim","20"],["Post","8"]]
        page = grid(rows)
        for i, j in product(range(len(rows)), range(2)):
            with self.subTest(row=i, col=j):
                changed = [list(r) for r in rows]
                changed[i][j] += "0"
                raw = [" | ".join(r) for r in changed]
                raw.insert(1, "--- | ---")
                self.verify(page, "\n".join(raw), False)
