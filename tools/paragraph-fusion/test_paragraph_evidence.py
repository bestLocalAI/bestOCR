"""End-to-end paragraph decisions given an ordered native layer and a raw receipt."""
import unittest
from itertools import combinations

from fusion import fuse
from run import process


def native(*rows):
    return [dict(text=text, kind=kind, refs=[f"n{i}"],
                 **({"column": column} if column is not None else {}))
            for i, (text, column, kind) in enumerate(rows)]


def texts(*strings):
    return native(*[(s, None, "text") for s in strings])


def joined(items):
    return "\n\n".join(t["text"] for t in items)


class ParagraphEvidence(unittest.TestCase):
    left = "The sample in group A had high scores."
    right = "The sample in group B had high scores."

    def test_swapped_similar_paragraphs_have_true_source_ids(self):
        blocks = native((self.left, 0, "text"), (self.right, 1, "text"))
        page = dict(page=1, signals=["columns"], native=blocks, raw=[], removed=[],
                    image_fraction=0, usable=True)
        ocr = self.right + "\n\n" + self.left
        receipt = dict(text=ocr, platform="synthetic", engine="fixture", runtime="test",
                       model="fixture", quant="none", dpi=200, degenerate=False)
        result = process(page, "text_direct", receipt)
        self.assertEqual(result["text"], self.left + "\n\n" + self.right)
        self.assertEqual([t["ocr"] for t in result["items"]], [["o1"], ["o0"]])
        self.assertEqual(joined(result["ocr_blocks"]), ocr)
        self.assertTrue(all(t["order_repaired"] and not t["conflicts"] for t in result["items"]))
        self.assertTrue(result["review"])

    def test_interleaved_equations_stay_in_their_columns(self):
        blocks = native(("Results", None, "text"), (self.left, 0, "text"),
                        ("x₁ = 3", 0, "math"), (self.right, 1, "text"),
                        ("x₂ = 4", 1, "math"), ("Discussion", None, "text"))
        ocr = ["Results", self.left, self.right, "$$x_{1}=3$$", "$$x_{2}=4$$", "Discussion"]
        items, source, excluded = fuse(blocks, "\n\n".join(ocr))
        self.assertEqual(excluded, [])
        self.assertEqual([t["text"] for t in source], ocr)
        self.assertEqual([t["ocr"] for t in items], [[f"o{i}"] for i in (0, 1, 3, 2, 4, 5)])
        self.assertEqual([t["refs"] for t in items], [b["refs"] for b in blocks])
        self.assertEqual([t["source"] for t in items if t["kind"] == "math"], ["ocr_structure"] * 2)
        self.assertFalse(items[0].get("order_repaired") or items[-1].get("order_repaired"))

    def test_no_reordering_across_unrelated_ocr_or_within_one_column(self):
        blocks = native((self.left, 0, "text"), (self.right, 1, "text"))
        for middle in ["An unrelated sentence.", "$$x=1$$"]:
            items, source, excluded = fuse(blocks, "\n\n".join([self.right, middle, self.left]))
            self.assertEqual(joined(items), self.left + "\n\n" + self.right)
            self.assertFalse(any(t.get("order_repaired") or t.get("conflicts") for t in items))
            self.assertTrue(excluded)
            self.assertCountEqual([x["id"] for x in source],
                                  [r for t in items for r in t["ocr"]] + [x["id"] for x in excluded])
        blocks.insert(1, dict(kind="text", column=0, text="Second left.", refs=["n2"]))
        items, _, _ = fuse(blocks, "\n\n".join([self.right, "Second left.", self.left]))
        self.assertFalse(any(t.get("order_repaired") for t in items))

    def test_finished_sentence_cannot_be_fused_across_columns(self):
        for left, right in [(self.left, self.right), ("學生先作答。", "研究者再計分。"),
                            ("Discussion", "Methods were unchanged.")]:
            with self.subTest(left=left):
                blocks = native((left, 0, "text"), (right, 1, "text"))
                items, _, excluded = fuse(blocks, left + " " + right)
                self.assertEqual(joined(items), left + "\n\n" + right)
                self.assertTrue(all(t["source"] == "native_fallback" for t in items))
                self.assertEqual([e["id"] for e in excluded], ["o0"])

    def test_continuation_needs_agreement_on_both_sides_of_gutter(self):
        first = "We used a fixed procedure to measure academic"
        second = "effort after feedback."
        blocks = native((first, 0, "text"), (second, 1, "text"))
        good = first + " " + second
        items, _, excluded = fuse(blocks, good)
        self.assertFalse(excluded)
        self.assertEqual(joined(items), good)
        items, _, excluded = fuse(blocks, good.replace("academic", "social"))
        self.assertEqual(joined(items), first + "\n\n" + second)
        self.assertTrue(excluded)

    def test_long_match_cannot_hide_short_unrelated_paragraph(self):
        for region in [self.left + "\n\nY.", self.left + " Y."]:
            items, _, excluded = fuse(texts(self.left, "X."), region)
            self.assertEqual(joined(items), self.left + "\n\nX.")
            self.assertEqual(items[-1]["source"], "native_fallback")
            self.assertTrue(excluded)
            if "\n\n" in region:
                self.assertEqual(items[0]["source"], "native_words_ocr_layout")

    def test_short_ocr_block_cannot_hide_inside_long_match(self):
        paragraph = self.left + " X."
        items, _, excluded = fuse(texts(paragraph), self.left + "\n\nY.")
        self.assertEqual(joined(items), paragraph)
        self.assertEqual(items[0]["source"], "native_fallback")
        self.assertEqual(len(excluded), 2)

    def test_ambiguous_repeated_columns_cannot_move_equations(self):
        blocks = native((self.left, 0, "text"), ("a = 1", 0, "math"),
                        (self.left, 1, "text"), ("b = 2", 1, "math"))
        ocr = [self.left, "$$b=2$$", self.left, "$$a=1$$"]
        items, _, excluded = fuse(blocks, "\n\n".join(ocr))
        self.assertFalse(any(t.get("order_repaired") for t in items))
        self.assertTrue(excluded)
        self.assertEqual(joined(items).count(self.left), 2)

    def test_folded_inline_scripts_are_not_exact_column_anchors(self):
        text = "We compared x² in each sample."
        blocks = native((text, 0, "text"), (self.right, 1, "text"))
        # NFKC folds ² to 2. This is insufficient proof for a column permutation.
        ocr = self.right + "\n\nWe compared $x2$ in each sample."
        items, _, excluded = fuse(blocks, ocr)
        self.assertTrue(excluded)
        self.assertFalse(any(t.get("order_repaired") for t in items))
        self.assertEqual(joined(items), text + "\n\n" + self.right)

    def test_all_two_column_interleavings_and_single_omissions(self):
        blocks = native((self.left, 0, "text"), ("x₁ = 3", 0, "math"), ("End A.", 0, "text"),
                        (self.right, 1, "text"), ("x₂ = 4", 1, "math"), ("End B.", 1, "text"))
        expected = [self.left, "$$x_1=3$$", "End A.", self.right, "$$x_2=4$$", "End B."]
        # There are 20 ways to interleave two ordered triples. Repeat each
        # with one of the six OCR blocks missing to exercise the refusal path.
        for left_slots in combinations(range(6), 3):
            left, right = iter(range(3)), iter(range(3, 6))
            order = [next(left if i in left_slots else right) for i in range(6)]
            for omit in [None, *range(6)]:
                with self.subTest(order=order, omit=omit):
                    ocr = "\n\n".join(expected[i] for i in order if i != omit)
                    items, raw, excluded = fuse(blocks, ocr)
                    self.assertEqual([r for t in items for r in t["refs"]], [f"n{i}" for i in range(6)])
                    used = [k for t in items for k in t["ocr"]] + [e["id"] for e in excluded]
                    self.assertCountEqual(used, [o["id"] for o in raw])
                    if omit is None:
                        self.assertEqual([t["text"] for t in items], expected)
                        self.assertEqual([t["ocr"] for t in items],
                                         [[f"o{order.index(i)}"] for i in range(6)])
                    else:
                        self.assertFalse(any(t.get("order_repaired") for t in items))
