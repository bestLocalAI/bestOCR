"""Hand-written counterexamples for audit-preserving structure projection."""
import unittest

from fusion import fuse
from structures import parse, table_rows


def block(kind, text, **extra):
    return dict(kind=kind, text=text, refs=["n0"], **extra)


class Structures(unittest.TestCase):
    def assert_fallback(self, native, ocr):
        items, parsed, excluded = fuse([native], ocr)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["text"], native["text"])
        self.assertEqual(items[0]["source"], "native_fallback")
        self.assertEqual([x["id"] for x in excluded], [x["id"] for x in parsed])
        self.assertTrue(excluded)

    def assert_structure(self, native, ocr):
        items, parsed, excluded = fuse([native], ocr)
        self.assertFalse(excluded)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "ocr_structure")
        self.assertEqual(items[0]["text"], ocr)
        self.assertEqual(items[0]["ocr"], ["o0"])
        self.assertEqual(items[0]["refs"], ["n0"])

    def test_control_word_boundaries(self):
        native = block("math", "y = a × b")
        self.assert_structure(native, r"$$y = a \times b$$")
        self.assert_fallback(native, r"$$y = a \timesb$$")
        self.assert_fallback(block("math", "x ≤ slant"), r"$$x \leqslant$$")

    def test_indices_and_comparators_are_significant(self):
        native = block("math", "β₁² − β₀ ≥ 0")
        good = r"\[\beta_{1}^{2} - \beta_0 \geq 0\]"
        self.assert_structure(native, good)
        for wrong in ("β₁₂ − β₀ ≥ 0", "β₁² + β₀ ≥ 0", "β₁² − β₀ > 0", "β₁² − β₀ ≥ 1"):
            with self.subTest(wrong=wrong):
                self.assert_fallback(native, "$$" + wrong + "$$")

    def test_multiple_digits_and_groups(self):
        native = block("math", "x¹² = 12")
        self.assert_structure(native, "$$x^{12} = 12$$")
        for wrong in ("x^12 = 12", "x12 = 12", "x_{12} = 12", "x^{12} = 1 2"):
            with self.subTest(wrong=wrong):
                self.assert_fallback(native, "$$" + wrong + "$$")

    def test_malformed_group_order_and_inline_currency(self):
        for bad in ("}a{", "(x]", "a^", r"\notAnOperator"):
            self.assertFalse(parse("$$" + bad + "$$")[0]["valid"])
        self.assert_fallback(block("text", "We use }x{ to compare two measures."),
                             "We use $}x{$ to compare two measures.")
        self.assert_fallback(block("text", "Fees varied from 5 to 10 per session."),
                             "Fees varied from $5 to $10 per session.")

    def test_fraction_swap_and_sign(self):
        native = block("math", "r =\na + b\nc − d", fingerprint=r"r = \frac{a+b}{c−d}")
        self.assert_structure(native, r"$$r=\dfrac{a+b}{c-d}$$")
        for wrong in (r"$$r=\frac{c-d}{a+b}$$", r"$$r=\frac{a+b}{c+d}$$"):
            self.assert_fallback(native, wrong)

    def test_malformed_block_does_not_consume_next_paragraph(self):
        for bad in ("$$\nx=2", r"\[x=2", "<table>\n<tr><td>Number</td>", "Group | N\n-- | ---\nA | 70"):
            with self.subTest(bad=bad):
                continuation = "Each participant completed two sessions."
                items, parsed, excluded = fuse([block("text", continuation)], bad + "\n\n" + continuation)
                self.assertEqual([p["valid"] for p in parsed], [False, True])
                self.assertEqual([p["id"] for p in excluded], ["o0"])
                self.assertEqual(items[0]["ocr"], ["o1"])
                self.assertEqual(parsed[1]["lines"], [len(bad.splitlines()) + 2] * 2)

    def test_unsupported_environment_is_not_prose(self):
        raw = "Before\n\\begin{align}\nx&=2\\\\\ny&=3\n\\end{align}\nAfter"
        parsed = parse(raw)
        self.assertEqual([p["kind"] for p in parsed], ["text", "math", "text"])
        self.assertFalse(parsed[1]["valid"])
        self.assertEqual(parsed[1]["lines"], [2, 5])

    def test_nested_table_cannot_supply_a_matching_fragment(self):
        inner = ("<table>\n<tr><th>Group</th><th>N</th></tr>\n"
                 "<tr><td>B</td><td>7</td></tr>\n</table>")
        outer = "<table>\n<tr><td>\n" + inner + "\n</td></tr>\n</table>"
        self.assertEqual(len(parse(outer)), 1)
        self.assert_fallback(block("table", "Group | N\nB | 7"), outer)

    def test_native_matrix_prevents_separator_ambiguity(self):
        native = block("table", "Group | N\nA|B | 70", cells=[["Group", "N"], ["A|B", "70"]])
        self.assert_structure(native, "| Group | N |\n| --- | --- |\n| A\\|B | 70 |")
        self.assert_fallback(native, "| Group | N |\n| --- | --- |\n| A|B | 70 |")
        self.assert_fallback(native, "| Group | N |\n| --- | --- |\n| A\\|B | 7O |")

    def test_wrapped_native_cell_and_character_reference(self):
        native = block("table", "Study\narm | N\nA & B | 70",
                       cells=[["Study\narm", "N"], ["A & B", "70"]])
        raw = ("<table>\n<thead><tr><th>Study arm</th><th>N</th></tr></thead>\n\n"
               "<tbody><tr><td>A &amp; B</td><td>70</td></tr></tbody>\n</table>")
        self.assert_structure(native, raw)
        for broken in (raw.replace("</td>", "</td extra>"), raw.replace("<td>", "<td/>"),
                       raw.replace("<tbody>", "<tbody id='x'>"), raw.replace("</table>", "")):
            self.assertEqual(table_rows(broken), [])
            self.assert_fallback(native, broken)


if __name__ == "__main__":
    unittest.main()
