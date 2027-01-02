"""Chat header model label: word-aware middle elision and a zero minimum width.

The long custom-provider name
``Google Gemini (models/gemini-robotics-er-2-preview)`` used to force the Chat
dock title bar (and the dock itself) to stay ~770px wide, leaving no room to
move the translation window to the right. The header now keeps the leading
word(s), drops the long model id whole, and leaves the level/timing suffix in
a separate non-compressible label.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from main import _LeadingElidedLabel, elide_leading_words

_app = QApplication.instance() or QApplication([])

LONG_NAME = "Google Gemini (models/gemini-robotics-er-2-preview)"


def _measure(char_width: int = 7):
    return lambda text: char_width * len(text)


class ElideLeadingWordsTest(unittest.TestCase):
    def test_text_that_fits_is_unchanged(self):
        measure = _measure()
        self.assertEqual(
            elide_leading_words("Google Gemini", 10_000, measure),
            "Google Gemini",
        )

    def test_empty_and_zero_width(self):
        measure = _measure()
        self.assertEqual(elide_leading_words("", 500, measure), "")
        self.assertEqual(elide_leading_words("Google", 0, measure), "")

    def test_drops_long_model_token_but_keeps_two_words(self):
        measure = _measure()
        # Exactly "Google Gemini" (13 chars) + the ellipsis (1 char).
        width = 7 * (len("Google Gemini") + 1)
        result = elide_leading_words(LONG_NAME, width, measure)
        self.assertEqual(result, "Google Gemini…")
        self.assertNotIn("gemini-robotics", result)

    def test_narrower_keeps_only_first_word(self):
        measure = _measure()
        width = 7 * (len("Google") + 1)  # "Google" + ellipsis
        result = elide_leading_words(LONG_NAME, width, measure)
        self.assertEqual(result, "Google…")

    def test_tiny_width_falls_back_to_characters(self):
        measure = _measure()
        # Wider than the ellipsis alone (7) but too narrow for a whole word.
        result = elide_leading_words(LONG_NAME, 20, measure)
        self.assertTrue(result.endswith("…"))
        self.assertTrue(result.startswith("G"))
        self.assertNotIn("gemini-robotics", result)

    def test_never_keeps_a_partial_long_token(self):
        measure = _measure()
        for width in range(60, 220, 10):
            result = elide_leading_words(LONG_NAME, width, measure)
            self.assertNotIn("models/", result)
            self.assertNotIn("preview", result)


class LeadingElidedLabelTest(unittest.TestCase):
    def test_minimum_width_is_zero(self):
        label = _LeadingElidedLabel()
        self.assertEqual(label.minimumSizeHint().width(), 0)
        self.assertEqual(label.minimumWidth(), 0)

    def test_wide_label_shows_full_name(self):
        label = _LeadingElidedLabel()
        label.set_full_text(LONG_NAME)
        label.resize(2000, 24)
        label._recompute()
        self.assertNotIn("…", label.text())
        self.assertIn("gemini-robotics-er-2-preview", label.text())
        self.assertEqual(label.full_text(), LONG_NAME)

    def test_narrow_label_keeps_first_word_and_drops_model_id(self):
        label = _LeadingElidedLabel()
        label.set_full_text(LONG_NAME)
        label.resize(230, 24)
        label._recompute()
        text = label.text()
        self.assertIn("…", text)
        self.assertTrue(text.startswith("Google"))
        self.assertNotIn("gemini-robotics", text)
        # The full value is retained for the tooltip even when elided.
        self.assertEqual(label.full_text(), LONG_NAME)

    def test_empty_name_clears_text(self):
        label = _LeadingElidedLabel()
        label.set_full_text("Google")
        label.set_full_text("")
        self.assertEqual(label.text(), "")

    def test_elision_state_and_signal(self):
        label = _LeadingElidedLabel()
        states = []
        label.elisionChanged.connect(states.append)
        label.set_full_text(LONG_NAME)
        label.resize(2000, 24)
        label._recompute()
        self.assertFalse(label.is_elided())
        label.resize(220, 24)
        label._recompute()
        self.assertTrue(label.is_elided())
        self.assertIn(True, states)
        label.resize(2000, 24)
        label._recompute()
        self.assertFalse(label.is_elided())
        self.assertIn(False, states)


if __name__ == "__main__":
    unittest.main()
