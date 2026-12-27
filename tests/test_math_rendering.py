"""Math typesetting: LaTeX preservation, rendering, speech, and copy."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.settings import DEFAULTS  # noqa: E402
from translators import chain  # noqa: E402


class TestPreserveMathInChain(unittest.TestCase):
    def test_display_text_preserves_math_latex(self):
        source = (
            r"Les polynômes de classe $A^{(1)}$ et "
            r"$\frac{\hat{A}_n(z)}{n!}$."
            "\n\n"
            r"$$A(D)y(z) = f(z).\tag{2}$$"
        )
        prepared = chain._prepare_translation(source)
        self.assertIn(r"$\frac{\hat{A}_n(z)}{n!}$", prepared)
        self.assertIn(r"$$A(D)y(z) = f(z).\tag{2}$$", prepared)

    def test_preserve_mode_keeps_matrix_environment(self):
        source = r"$$\begin{bmatrix}a&b\\c&d\end{bmatrix}$$"
        preserved = chain.normalize_latex_output(source, preserve_math=True)
        self.assertIn(r"\begin{bmatrix}", preserved)
        self.assertIn(r"\end{bmatrix}", preserved)
        self.assertNotIn("```music", preserved)

    def test_preserve_mode_still_linearizes_musical_dollars(self):
        preserved = chain.normalize_latex_output(
            r"La note $D_9$ et $5f$ est claire.", preserve_math=True)
        self.assertIn("D₉", preserved)
        self.assertIn("5f", preserved)
        self.assertNotIn("$D_9$", preserved)

    def test_speech_linearization_no_longer_glues_commands(self):
        # Regression: flattening scripts first glued the subscript onto the
        # command name ("sumn…") and dropped accents to bare words ("hatA").
        linearized = chain.normalize_latex_output(
            r"$\sum_{n=0}^{\infty} \frac{\hat{A}_n(z)}{n!}$")
        self.assertNotIn("sumn", linearized)
        self.assertNotIn("hatA", linearized)
        self.assertIn("∑", linearized)
        self.assertIn("ₙ₌₀", linearized)
        self.assertIn("Â", linearized)
        self.assertIn("(Âₙ(z))/(n!)", linearized)

    def test_tag_linearizes_to_parenthesized_number(self):
        linearized = chain.normalize_latex_output(
            r"$$A(D)y(z) = f(z).\tag{2}$$")
        self.assertTrue(linearized.rstrip().endswith("(2)"))
        self.assertNotIn("tag", linearized)

    def test_math_is_excluded_from_language_detection_prose(self):
        arabic = (
            "هذا نص رياضي بالعربية يشرح كثيرات الحدود. "
            r"$\sum_{n=0}^{\infty} \frac{\hat{A}_n(z)}{n!}$ "
            "وهذه جملة عربية أخرى كاملة المعنى."
        )
        prose = chain._prose_for_language_detection(arabic)
        self.assertNotIn("sum", prose)
        self.assertNotIn("frac", prose)


class TestMathPreparation(unittest.TestCase):
    def test_complex_inline_math_becomes_a_segment(self):
        from popup.math_render import prepare_math_markdown

        prepared, segments = prepare_math_markdown(
            r"avant $\hat{A}_n(z)$ après")
        self.assertEqual(len(segments), 1)
        self.assertFalse(segments[0].display)
        self.assertIn(segments[0].placeholder, prepared)
        self.assertIn("Âₙ(z)", segments[0].alt)

    def test_simple_inline_math_stays_speakable_text(self):
        from popup.math_render import prepare_math_markdown

        prepared, segments = prepare_math_markdown(
            r"la classe $A^{(1)}$ et $x^2$")
        self.assertEqual(segments, [])
        self.assertIn("A⁽¹⁾", prepared)
        self.assertIn("x²", prepared)

    def test_display_math_becomes_display_segment(self):
        from popup.math_render import prepare_math_markdown

        _prepared, segments = prepare_math_markdown(
            "$$y(z) = \\sum_{k=0}^{\\infty} c_k A_k^*(z),$$")
        self.assertEqual(len(segments), 1)
        self.assertTrue(segments[0].display)
        self.assertIn("cₖ", segments[0].alt)

    def test_currency_and_code_are_not_math(self):
        from popup.math_render import prepare_math_markdown

        prepared, segments = prepare_math_markdown(
            "Prices $5 and $10; inline $x+1$.\n\n"
            "```python\nvalue = '$\\\\frac{1}{2}$'\n```"
        )
        self.assertEqual(segments, [])
        self.assertIn("$5 and $10", prepared)
        self.assertIn("x+1", prepared)
        self.assertIn(r"$\\frac{1}{2}$", prepared)


class TestMathImageRendering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_fraction_renders_taller_than_plain_text(self):
        from PySide6.QtGui import QColor
        from popup.math_render import render_math_image

        color = QColor("#222831")
        _img, _w, frac_h = render_math_image(
            r"\frac{\hat{A}_n(z)}{n!}", display=True,
            font_px=24.0, color=color)
        _img2, _w2, text_h = render_math_image(
            "A(t)", display=True, font_px=24.0, color=color)
        self.assertGreater(frac_h, text_h * 1.4)

    def test_rendered_image_has_ink(self):
        from PySide6.QtGui import QColor
        from popup.math_render import render_math_image

        image, width, height = render_math_image(
            r"\sum_{n=0}^{\infty} \frac{1}{2}", display=True,
            font_px=24.0, color=QColor("#222831"))
        self.assertFalse(image.isNull())
        self.assertGreater(width, 10)
        self.assertGreater(height, 10)
        dark = 0
        for yy in range(0, image.height(), 3):
            for xx in range(0, image.width(), 3):
                if image.pixelColor(xx, yy).alpha() > 128:
                    dark += 1
        self.assertGreater(dark, 20)


class TestPopupMathIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _popup_with_math(self, target_language="fr"):
        from popup.translate_popup import TranslatePopup

        with mock.patch.object(TranslatePopup, "_start_translation_worker"):
            popup = TranslatePopup(
                dict(DEFAULTS, target_language=target_language))
        self.addCleanup(popup.close)
        return popup

    def test_popup_typesets_display_and_inline_math(self):
        from PySide6.QtGui import QTextFormat
        from popup.translate_popup import (
            TranslatePopup, _expanded_document_text)

        popup = self._popup_with_math()
        popup._render_markdown(
            "définies par\n\n"
            r"$$A(t)e^{zt} = \sum_{n=0}^{\infty} "
            r"\frac{\hat{A}_n(z)}{n!} t^n,$$"
            "\n\n"
            r"où $\hat{A}_n(z)$ est défini et $A^{(1)}$ est la classe."
        )
        document = popup.result.document()
        alts = []
        block = document.begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if fragment.charFormat().isImageFormat():
                    alts.append(fragment.charFormat().property(
                        QTextFormat.Property.UserProperty))
                iterator += 1
            block = block.next()
        self.assertEqual(len(alts), 2)
        self.assertIn("∑", alts[0])
        self.assertIn("Â", alts[0])
        self.assertNotIn("\\frac", alts[0])

        plain = document.toPlainText()
        self.assertIn("\ufffc", plain)
        self.assertIn("A⁽¹⁾", plain)

        # Speech speaks the linearized formulas; copy expands them.
        speech = TranslatePopup._speech_text_from_document(document)
        self.assertNotIn("\ufffc", speech)
        self.assertIn("(Âₙ(z))/(n!)", speech)
        copied = _expanded_document_text(document)
        self.assertNotIn("\ufffc", copied)
        self.assertIn("∑", copied)

        # Document <-> speech offset mapping round-trips across formulas.
        from popup.translate_popup import (
            _map_doc_offset_to_speech, _map_speech_offset_to_doc)

        segments = popup._doc_speech_segments()
        self.assertTrue(segments)
        for speech_start, doc_start, speech_len, doc_len in segments:
            self.assertEqual(
                _map_doc_offset_to_speech(segments, doc_start), speech_start)
            self.assertEqual(
                _map_doc_offset_to_speech(
                    segments, doc_start + doc_len, is_end=True),
                speech_start + speech_len)
            self.assertEqual(
                _map_speech_offset_to_doc(segments, speech_start), doc_start)
            self.assertEqual(
                _map_speech_offset_to_doc(
                    segments, speech_start + speech_len, is_end=True),
                doc_start + doc_len)

    def test_music_fence_stays_silent_next_to_math(self):
        from popup.translate_popup import TranslatePopup

        popup = self._popup_with_math()
        popup._render_markdown(
            "Avant.\n\n```music\nS | D | T\n```\n\n"
            r"$$\frac{1}{2}$$"
        )
        speech = TranslatePopup._speech_text_from_document(
            popup.result.document())
        self.assertIn("Avant.", speech)
        self.assertNotIn("S | D | T", speech)
        self.assertIn("(1)/(2)", speech)


if __name__ == "__main__":
    unittest.main()
