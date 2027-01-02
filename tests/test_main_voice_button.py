"""Compact ♫ voice picker for the reader toolbar (Chat Read-aloud voice)."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ui.voice_menu import VoiceMenuButton, group_edge_voices

_app = QApplication.instance() or QApplication([])

VOICES = [
    {
        "ShortName": "en-US-AriaNeural",
        "Locale": "en-US",
        "FriendlyName": "Microsoft Aria Online (Natural) - English (United States)",
        "Gender": "Female",
    },
    {
        "ShortName": "en-US-BrianMultilingualNeural",
        "Locale": "en-US",
        "FriendlyName": "Microsoft Brian Online (Natural) - Multilingual (English)",
        "Gender": "Male",
    },
    {
        "ShortName": "ar-SA-ZariyahNeural",
        "Locale": "ar-SA",
        "FriendlyName": "Microsoft Zariyah Online (Natural) - Arabic (Saudi Arabia)",
        "Gender": "Female",
    },
    {"ShortName": "malformed", "Locale": "x"},
]

PREFERRED = {"ar", "de", "en", "es", "fr", "hi", "it", "ja", "ko", "pt", "ru", "zh"}


def _short_names(countries):
    names = set()
    for voices in countries.values():
        names.update(v["ShortName"] for v in voices)
    return names


class GroupEdgeVoicesTest(unittest.TestCase):
    def test_groups_by_language_and_country_and_skips_bad_entries(self):
        grouped, multilingual = group_edge_voices(VOICES, PREFERRED)
        self.assertIn("En", grouped)
        self.assertIn("Ar", grouped)
        self.assertIn("en-US-AriaNeural", _short_names(grouped["En"]))
        self.assertIn("ar-SA-ZariyahNeural", _short_names(grouped["Ar"]))
        # The malformed locale entry is ignored.
        self.assertNotIn("malformed", _short_names(grouped["En"]))

    def test_multilingual_voices_are_bucketed(self):
        _grouped, multilingual = group_edge_voices(VOICES, PREFERRED)
        names = _short_names(multilingual)
        self.assertIn("en-US-BrianMultilingualNeural", names)


class VoiceMenuButtonTest(unittest.TestCase):
    def setUp(self):
        self.settings = {"speech_voice": "en-US-BrianMultilingualNeural"}
        self.selected = []
        self.button = VoiceMenuButton(lambda: self.settings)
        self.button.voiceSelected.connect(
            lambda voice, label: self.selected.append((voice, label)))

    def test_compact_icon_button_matches_page_button_width(self):
        self.assertEqual(self.button.objectName(), "mainVoiceButton")
        self.assertEqual(self.button.text(), "♫")
        # Fixed compact width, like the ◀ / ▶ buttons; height follows the toolbar.
        self.assertEqual(self.button.minimumWidth(), 34)
        self.assertEqual(self.button.maximumWidth(), 34)
        self.assertIn("en-US-BrianMultilingualNeural", self.button.toolTip())

    def test_populate_checks_the_current_voice(self):
        countries = {"United States": [VOICES[0], VOICES[1]]}
        self.button._populate_countries(
            self.button._menu, countries,
            "en-US-BrianMultilingualNeural")
        self.assertEqual(len(self.button._voice_actions), 2)
        checked = [a for a in self.button._voice_actions if a.isChecked()]
        self.assertEqual(len(checked), 1)
        self.assertEqual(
            checked[0].data(), "en-US-BrianMultilingualNeural")

    def test_choose_updates_settings_tooltip_and_emits(self):
        countries = {
            "United States": [VOICES[0], VOICES[1]],
            "Saudi Arabia": [VOICES[2]],
        }
        self.button._populate_countries(
            self.button._menu, countries,
            "en-US-BrianMultilingualNeural")
        self.button._choose("ar-SA-ZariyahNeural", "Zariyah (Arabic)")
        self.assertEqual(
            self.settings["speech_voice"], "ar-SA-ZariyahNeural")
        self.assertEqual(len(self.selected), 1)
        self.assertEqual(
            self.selected[0][0], "ar-SA-ZariyahNeural")
        self.assertIn("Zariyah", self.button.toolTip())
        # The new choice is reflected in the action check state.
        checked = [a for a in self.button._voice_actions if a.isChecked()]
        self.assertEqual(
            [a.data() for a in checked], ["ar-SA-ZariyahNeural"])


if __name__ == "__main__":
    unittest.main()
