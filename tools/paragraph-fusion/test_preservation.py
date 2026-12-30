"""Counterexamples from a second audit, independent of corpus generation."""
import unittest
import pymupdf as fitz
from fusion import fuse
from layout import extract
from run import process
from test_fusion import blocks, DATA
from test_layout_extra import grid


class Preservation(unittest.TestCase):
    def test_math_cannot_jump_to_next_identical_token(self):
        for native, ocr in [("Use a1 1 to code.", "Use a$1$ 1 to code."),
                            ("Use aa aa to code.", "Use a$a$ aa to code.")]:
            item = fuse(blocks(native), ocr)[0][0]
            self.assertEqual(item["text"], native)
            self.assertEqual(item["source"], "native_fallback")

    def test_two_inline_markers_and_whitespace(self):
        s = "We use $ x_i $ to compare \\(y_i\\) in models."
        item = fuse(blocks("We use x_i to compare y_i in models."),s)[0][0]
        self.assertEqual(item["text"], s)
        self.assertEqual(len(item["inline"]), 2)

    def test_only_local_word_can_confirm_a_join(self):
        a = blocks("The re-\nsigned contract was reviewed and she resigned.")
        output = fuse(a,"The signed contract was reviewed and she resigned.")[0][0]
        self.assertEqual(output["source"],"native_fallback")
        self.assertEqual(output["text"],"The re-signed contract was reviewed and she resigned.")

    def test_conflicting_table_text_cannot_become_a_third_number(self):
        with fitz.open() as doc:
            p=doc.new_page()
            grid(p,54,70)
            p.insert_text((161,110),"31")
            layer=extract(p)
        for ocr in ["| Phase | N |\n| --- | --- |\n| Pre | 391 |", "Phase N\nPre 39"]:
            result=process(layer, "text_direct", dict(DATA["ocr"]["1"],text=ocr))
            self.assertIn("overlap_conflict",result["issues"])
            self.assertIn("39",result["text"].splitlines())
            self.assertIn("31",result["text"].splitlines())
            self.assertNotIn("391",result["text"])
            self.assertEqual(result["items"][0]["source"],"native_fallback")

    def test_partial_table_agreement_cannot_authorize_a_grid(self):
        native=[dict(kind="table",text="Arm | N\nPre | 42",refs=["t"],
                     cells=[["Arm","N"],["Pre","42"]])]
        for ocr in ["Arm N\nPre 42\nPost 10","Pilot 11\nArm N\nPre 42"]:
            item=fuse(native,ocr,plain_tesseract=True)[0][0]
            self.assertEqual(item["source"],"native_fallback")

    def test_broken_html_cannot_consume_following_math(self):
        out, _, rejected=fuse([dict(kind="math",text="q = 7",refs=["n"])],
                               "<table><tr>\n$$q = 7$$")
        self.assertEqual(out[0]["source"],"ocr_structure")
        self.assertEqual(len(rejected),1)


class IntegratedEvidence(unittest.TestCase):
    def test_inline_alias_after_split_word_preserves_exact_span(self):
        prose = "The assessment used xᵢ² for this sample."
        ocr = r"The assess ment used $x_{i}^{2}$ for this sample."
        items, _, excluded = fuse(blocks(prose), ocr)
        self.assertFalse(excluded)
        self.assertEqual(items[0]["text"], prose.replace("xᵢ²", "$x_{i}^{2}$"))
        lo, hi, _ = items[0]["inline"][0]
        self.assertEqual(prose[lo:hi], "xᵢ²")
        self.assertEqual(items[0]["token_alignment"][1]["op"], "ocr_split")

    def test_reversible_split_does_not_excuse_a_weak_short_block(self):
        prose = "This long first sentence has an exact match in both readings."
        items, _, excluded = fuse(blocks(prose+" The assessment."), prose+"\n\nThe assess ment.")
        self.assertEqual(items[0]["source"], "native_fallback")
        self.assertEqual(len(excluded), 2)

    def test_plain_table_can_reorder_without_claiming_original_markup(self):
        native = [dict(kind="table", column=0, refs=["n0"], text="Arm | N\nPre | 42",
                       cells=[["Arm","N"],["Pre","42"]]),
                  dict(kind="text", column=1, refs=["n1"], text="The sample was small.")]
        raw = "The sample was small.\n\nArm N\nPre 42"
        result, audit, excluded = fuse(native, raw, plain_tesseract=True)
        self.assertFalse(excluded)
        self.assertEqual([i["ocr"] for i in result], [["o1"], ["o0"]])
        self.assertTrue(all(i["order_repaired"] for i in result))
        self.assertEqual(result[0]["source"], "native_verified_structure")
        self.assertEqual(audit[1]["text"], "Arm N\nPre 42")
        self.assertEqual(result[0]["text"], audit[1]["rendering"])

    def test_plain_witness_never_resolves_a_table_issue(self):
        for issue in ["merged_cell", "cell_text_mismatch", "typeset_cell"]:
            block = dict(kind="table", refs=["t0"], text="Arm | N\nPre | 42",
                         cells=[["Arm","N"],["Pre","42"]], table_issue=issue)
            for ocr in ["Arm N\nPre 42", "Arm | N\n--- | ---\nPre | 42"]:
                with self.subTest(issue=issue, ocr=ocr):
                    items, _, excluded = fuse([block], ocr, plain_tesseract=True)
                    self.assertEqual(items[0]["reason"], issue)
                    self.assertEqual(items[0]["source"], "native_fallback")
                    self.assertEqual([e["id"] for e in excluded], ["o0"])
