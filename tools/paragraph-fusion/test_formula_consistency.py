"""The same structural evidence must be required by every math entry point."""
import unittest

from math_validation import verified_math
from structures import compatible, math_plain, parse, valid_inline


class FormulaConsistency(unittest.TestCase):
    def test_supported_symbols_and_glyph_scripts_share_one_key(self):
        native = r"Σ + Δ + Ω + χ + ν + ∏ + \sqrt{xᵢ²}"
        ocr = r"\Sigma+\Delta+\Omega+\chi+\nu+\prod+\sqrt{x_{i}^{2}}"
        self.assertTrue(verified_math(native, ocr))
        self.assertEqual(math_plain(native), math_plain(ocr))
        self.assertTrue(valid_inline(ocr))
        self.assertTrue(compatible(dict(kind="math", text=native), parse("$$"+ocr+"$$")[0]))

    def test_invalid_math_cannot_reenter_through_another_path(self):
        for body in ("x = 1 2", "q = z^2^3", r"x=\frac{a}", r"x=\sqrt", "x=2\x003"):
            with self.subTest(body=body):
                self.assertFalse(verified_math(body, body))
                self.assertFalse(valid_inline(body))
                self.assertFalse(parse("$$"+body+"$$")[0]["valid"])
                self.assertFalse(compatible(dict(kind="math", text=body),
                                            dict(kind="math", valid=True, text="$$"+body+"$$")))

    def test_overlapping_glyphs_cannot_become_column_anchors(self):
        self.assertFalse(compatible(dict(kind="math", text="x=3", unverifiable=True),
                                    parse("$$x=3$$")[0]))
