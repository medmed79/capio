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

    def test_highlight_splits_around_music_example_in_popup_and_chat(self):
        from popup.translate_popup import _map_doc_offset_to_speech
        from ui.chat_panel import ChatPanel

        popup = self._popup_with_math()
        markdown = (
            "Première phrase avec l'accord parfait majeur\n\n"
            "```music\n♪ ♪ ♪\n```\n\n"
            "et la suite immédiate du texte."
        )
        popup._render_markdown(markdown)
        chat = ChatPanel(lambda: dict(DEFAULTS, target_language="fr"))
        self.addCleanup(chat.close)
        chat.show()
        self.app.processEvents()
        chat.show_translation("src", markdown, "")
        self.app.processEvents()
        popup.speechHighlightChanged.connect(
            lambda start, end, word="":
                chat.highlight_routed_speech_range(start, end, word))

        plain = popup.result.toPlainText()
        self.assertIn("♪ ♪ ♪", plain)
        start = plain.index("majeur")
        end = plain.index("et la suite") + 2
        segments = popup._doc_speech_segments()
        popup._highlight_translation_range(
            _map_doc_offset_to_speech(segments, start),
            _map_doc_offset_to_speech(segments, end, is_end=True),
        )
        for widget, text in (
            (popup.result, plain),
            (chat.transcript, chat.transcript.toPlainText()),
        ):
            pieces = [
                text[selection.cursor.selectionStart():
                     selection.cursor.selectionEnd()]
                for selection in widget.extraSelections()
            ]
            self.assertEqual(len(pieces), 2)
            self.assertTrue(all("♪" not in piece for piece in pieces))
            self.assertEqual(pieces[0].strip(), "majeur")
            self.assertEqual(pieces[1].strip(), "et")

    def test_routed_highlight_anchors_whole_words_and_recovers_after_a_jump(self):
        from ui.chat_panel import ChatPanel

        chat = ChatPanel(lambda: dict(DEFAULTS, target_language="fr"))
        self.addCleanup(chat.close)
        chat.show()
        self.app.processEvents()
        markdown = (
            "La première phrase avec un accord parfait.\n\n"
            "```music\n♪ ♪ ♪\n```\n\n"
            "Puis la suite a une autre valeur, accord compris."
        )
        chat.show_translation("src", markdown, "")
        self.app.processEvents()

        def selected_spans():
            spans = []
            for selection in chat.transcript.extraSelections():
                cursor = selection.cursor
                spans.append((
                    cursor.selectionStart(), cursor.selectionEnd()))
            return spans

        def selected():
            plain = chat.transcript.toPlainText()
            return [
                plain[start:end] for start, end in selected_spans()
            ]

        text = chat._routed_speech_text
        # A one-letter word must anchor on the standalone word, never on the
        # "a" inside "parfait".
        chat._routed_highlight_cursor = 0
        standalone_a = text.index(" a ", text.index("Puis")) + 1
        chat.highlight_routed_speech_range(
            standalone_a, standalone_a + 1, "a")
        self.assertEqual(selected(), ["a"])

        # Repeated words advance occurrence by occurrence in reading order.
        first_accord = text.index("accord")
        second_accord = text.index("accord", first_accord + 6)
        chat._routed_highlight_cursor = 0
        chat.highlight_routed_speech_range(
            first_accord, first_accord + 6, "accord")
        first_start = selected_spans()[0][0]
        chat.highlight_routed_speech_range(
            second_accord, second_accord + 6, "accord")
        second_start = selected_spans()[0][0]
        self.assertLess(first_start, second_start)
        self.assertEqual(selected(), ["accord"])
        self.assertEqual(
            second_start - chat._routed_speech_document_start,
            second_accord,
        )

        # Jumping back to a previous repeated word (restart / click) anchors
        # on the occurrence nearest the popup offset, not the stale cursor.
        chat.highlight_routed_speech_range(
            first_accord, first_accord + 6, "accord")
        jumped_start = selected_spans()[0][0]
        self.assertEqual(
            jumped_start - chat._routed_speech_document_start,
            first_accord,
        )

    def test_chat_own_speech_highlights_words_around_music_example(self):
        from PySide6.QtCore import QObject, Signal
        import ui.chat_panel as chat_module
        from ui.chat_panel import ChatPanel

        chat = ChatPanel(lambda: dict(DEFAULTS, target_language="fr"))
        self.addCleanup(chat.close)
        chat.show()
        self.app.processEvents()
        chat.show_translation(
            "src",
            "Première phrase avec l'accord parfait majeur\n\n"
            "```music\n♪ ♪ ♪\n```\n\n"
            "et la suite immédiate du texte.",
            "",
        )
        self.app.processEvents()

        class FakeWorker(QObject):
            segment_stream_ready = Signal(int, str)
            word_boundary_ready = Signal(int, object)
            segment_ready = Signal(int, str)
            word_boundaries = Signal(int, object)
            failed = Signal(str)
            finished = Signal()

            def __init__(self, *_args, **_kwargs):
                super().__init__()

            def start(self):
                pass

            def isRunning(self):
                return True

            def requestInterruption(self):
                pass

            def cleanup_output(self):
                pass

        with mock.patch.object(
                chat_module, "speech_available", lambda *a, **k: True,
        ), mock.patch.object(chat_module, "SpeechWorker", FakeWorker):
            chat._read_latest_chat_aloud()
            self.app.processEvents()
            speech = chat._speech_text
            self.assertNotIn("♪", speech)
            plain = chat.transcript.toPlainText()
            speech_start = speech.index("majeur")
            speech_end = speech.index("et la suite", speech_start) + 2
            chat._highlight_speech_range(speech_start, speech_end)
            pieces = [
                plain[selection.cursor.selectionStart():
                      selection.cursor.selectionEnd()]
                for selection in chat.transcript.extraSelections()
            ]
            self.assertEqual(len(pieces), 2)
            self.assertTrue(all("♪" not in piece for piece in pieces))
            for word in ("et", "suite", "immédiate"):
                position = speech.index(word)
                chat._highlight_speech_range(position, position + len(word))
                selection = chat.transcript.extraSelections()[0]
                self.assertEqual(
                    plain[selection.cursor.selectionStart():
                          selection.cursor.selectionEnd()],
                    word,
                )
            chat._stop_speech()


if __name__ == "__main__":
    unittest.main()
