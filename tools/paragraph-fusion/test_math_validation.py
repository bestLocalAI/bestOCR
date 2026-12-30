"""Regression cases for accepting markup without changing the underlying equation."""
import unittest

from fusion import fuse


def equation(text, **metadata):
    return dict(kind="math", text=text, refs=["n0"], **metadata)


class MathValidation(unittest.TestCase):
    def assert_verified(self, native, transcription):
        items, _, excluded = fuse([native], transcription)
        self.assertFalse(excluded)
        self.assertEqual(items[0]["source"], "ocr_structure")
        self.assertEqual(items[0]["text"], transcription)

    def assert_fallback(self, native, transcription):
        items, _, excluded = fuse([native], transcription)
        self.assertEqual(items[0]["source"], "native_fallback")
        self.assertEqual(items[0]["text"], native["text"])
        self.assertEqual(items[0]["refs"], native["refs"])
        self.assertEqual([e["id"] for e in excluded], ["o0"])

    def test_verified_display_aliases(self):
        for text, raw in [
            ("y = xᵢ² − 3", r"$$y=x_{i}^{2}-3$$"),
            ("x₁₂ ≤ α × y", r"\[ x_{12} \leq \alpha \times y \]"),
            ("x_i = (y + z)^2", r"$$x_{i}=(y+z)^{2}$$"),
        ]:
            with self.subTest(text=text):
                self.assert_verified(equation(text), raw)

    def test_fraction_uses_geometry_and_group_boundaries(self):
        native = equation("R =\na + b\nc − d", fingerprint=r"R = \frac{a + b}{c − d}")
        self.assert_verified(native, r"$$ R = \dfrac{a+b}{c-d} $$")
        for raw in [r"$$R=\frac{c-d}{a+b}$$", r"$$R=\frac{a+b}{c}-d$$",
                    r"$$R=\frac{a+b}{c+d}$$", r"$$R=a+b/c-d$$"]:
            with self.subTest(raw=raw):
                self.assert_fallback(native, raw)

    def test_command_prefix_is_not_an_operator(self):
        self.assert_fallback(equation("x = a × b"), r"$$x = a \timesb$$")
        self.assert_fallback(equation("x = a × b"), r"$$x = a \ti mes b$$")

    def test_scope_sign_case_and_script_are_significant(self):
        for text, raw in [
            ("x₁₂ = 1", "$$x_12=1$$"),
            ("x² = a", "$$x_2=a$$"),
            ("x² = a", "$$x2=a$$"),
            ("x² = a", "$$x^2=A$$"),
            ("x_i = y", "$$x^i=y$$"),
            ("x = (a + b)c", "$$x=a+bc$$"),
            ("x = a × b", r"$$x=a\cdot b$$"),
            ("x ≤ y", "$$x<y$$"),
        ]:
            with self.subTest(text=text, raw=raw):
                self.assert_fallback(equation(text), raw)

    def test_invalid_but_identical_markup_is_not_evidence(self):
        for text in ("x = }y{", "x = ([y)]", "x = y^", "x = y_{}", r"x = \frac{a}",
                     r"x = \frac{}{a}", "x = y^{2", "x = y$$z", r"x = \unknown{z}",
                     "x = y^2^3", "x = y_{i}^{2}_{j}"):
            with self.subTest(text=text):
                self.assert_fallback(equation(text), "$$" + text + "$$")

    def test_inline_rejects_invalid_grouping_even_if_native_matches(self):
        text = "We use x_{i to model the outcome."
        native = dict(kind="text", text=text, refs=["n0"])
        self.assert_fallback(native, "We use $x_{i$ to model the outcome.")

    def test_aliases_respect_repeated_equation_ambiguity(self):
        native = [equation("x₁ = 2"), dict(equation("x_1 = 2"), refs=["n1"])]
        items, _, excluded = fuse(native, "$$x_{1}=2$$")
        self.assertEqual([item["reason"] for item in items], ["ambiguous_repeat"] * 2)
        self.assertEqual([e["id"] for e in excluded], ["o0"])

    def test_multiple_inline_spans_preserve_native_words_and_offsets(self):
        text = "We use x_i  and α with y^2 for this score."
        source = r"We use $x_{i}$ and \(\alpha\) with $y^{2}$ for this sc0re."
        native = dict(kind="text", text=text, refs=["n0"])
        items, _, excluded = fuse([native], source)
        self.assertFalse(excluded)
        self.assertEqual(items[0]["text"], r"We use $x_{i}$  and \(\alpha\) with $y^{2}$ for this score.")
        self.assertEqual([text[lo:hi] for lo, hi, _ in items[0]["inline"]], ["x_i", "α", "y^2"])
        self.assertEqual([e["native"] for e in items[0]["conflicts"]], ["score"])

    def test_inline_literal_braces_are_not_lost(self):
        text = "We use x_{i} to model the outcome."
        source = "We use $x_{i}$ to model the outcome."
        native = dict(kind="text", text=text, refs=["n0"])
        items, _, excluded = fuse([native], source)
        self.assertFalse(excluded)
        self.assertEqual(items[0]["text"], source)

    def test_inline_unicode_scripts_are_checked_at_the_chosen_position(self):
        text = "We use xᵢ² to model the outcome."
        native = dict(kind="text", text=text, refs=["n0"])
        source = "We use $x_{i}^{2}$ to model the outcome."
        items, _, excluded = fuse([native], source)
        self.assertFalse(excluded)
        self.assertEqual(items[0]["text"], source)
        self.assert_fallback(native, "We use $x_{i2}$ to model the outcome.")


class TypesetEquations(unittest.TestCase):
    """Use different glyph origins, not Unicode superscripts in the PDF string."""
    def extract_formula(self, script, rise, size=9):
        import pymupdf as fitz
        from layout import extract
        with fitz.open() as doc:
            page = doc.new_page(width=612, height=792)
            x = 265
            for text, pt, offset in [("y = x", 14, 0), (script, size, rise), (" + 3", 14, 0)]:
                page.insert_text((x, 80 - offset), text, fontsize=pt)
                x += fitz.get_text_length(text, fontsize=pt)
            return extract(page)

    def test_origin_and_font_size_distinguish_scripts_from_flat_text(self):
        for script, rise, expected in [("2", 5, "^2"), ("i", -3, "_i"),
                                       ("12", 6, "^{12}"), ("10", -4, "_{10}")]:
            with self.subTest(script=script):
                page = self.extract_formula(script, rise)
                flat = f"y = x{script} + 3"
                self.assertEqual(page["raw"][0]["text"], flat)
                raw = f"$$y=x{expected}+3$$"
                items, _, excluded = fuse(page["native"], raw)
                self.assertFalse(excluded)
                self.assertEqual(items[0]["text"], raw)
                self.assertEqual(items[0]["source"], "ocr_structure")
                items, _, excluded = fuse(page["native"], "$$" + flat + "$$")
                self.assertEqual(items[0]["text"], flat)
                self.assertEqual(items[0]["reason"], "structure_unverified")
                self.assertTrue(excluded)

    def test_small_font_on_same_baseline_is_not_a_script(self):
        page = self.extract_formula("2", 0)
        items, _, _ = fuse(page["native"], "$$y=x^2+3$$")
        self.assertEqual(items[0]["source"], "native_fallback")
        items, _, _ = fuse(page["native"], "$$y=x2+3$$")
        self.assertEqual(items[0]["source"], "ocr_structure")

    def test_inline_geometry_must_be_covered_by_a_verified_math_span(self):
        import pymupdf as fitz
        from layout import extract, plan
        with fitz.open() as doc:
            p = doc.new_page(width=612, height=792)
            p.insert_text((45, 62), "The first line introduces the measurement.", fontsize=12)
            x = 45
            for text, pt, dy in [("We use x", 12, 0), ("i", 8, 3), (" as the starting score.", 12, 0)]:
                p.insert_text((x, 78 + dy), text, fontsize=pt)
                x += fitz.get_text_length(text, fontsize=pt)
            page = extract(p)
        self.assertEqual(plan(page, "text_direct")[0], "render_suspect_pages")
        self.assertEqual(len(page["native"]), 1)
        text = page["native"][0]["text"].replace("\n", " ")
        self.assertIn("use xi as", text)
        ocr = text.replace(" xi ", " $x_{i}$ ").replace("score", "sc0re")
        items, _, excluded = fuse(page["native"], ocr)
        self.assertFalse(excluded)
        self.assertEqual(items[0]["text"], text.replace(" xi ", " $x_{i}$ "))
        lo, hi = items[0]["conflicts"][0]["offset"]
        self.assertEqual(items[0]["projection"][lo:hi], "score")
        for wrong in ("xi", "$xi$", "$x^i$", "x_i"):
            items, _, excluded = fuse(page["native"], text.replace(" xi ", " " + wrong + " "))
            self.assertEqual(items[0]["text"], text)
            self.assertEqual(items[0]["source"], "native_fallback")
            self.assertTrue(excluded)
