"""Changing the toolbar ♫ voice resets the Chat read-aloud session.

The next Read aloud after a voice change must synthesise in the newly chosen
voice instead of resuming the previous session's audio/word position.
"""
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from main import MainWindow

_app = QApplication.instance() or QApplication([])


class TestChatVoiceSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.window = MainWindow()
        cls.window.show()
        cls.window.chat_button.setChecked(True)
        deadline = time.time() + 15
        while cls.window._chat_panel is None and time.time() < deadline:
            cls._pump()
        cls.panel = cls.window._chat_panel

    @classmethod
    def _pump(cls):
        _app.processEvents()
        time.sleep(0.02)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.window.close()
        except RuntimeError:
            pass
        _app.processEvents()

    def test_chat_panel_exists(self):
        self.assertIsNotNone(self.panel)

    def test_voice_change_clears_resumable_session_and_updates_setting(self):
        win, panel = self.window, self.panel
        # Simulate a stopped-but-resumable old-voice read.
        panel._speech_active = True
        panel._speech_paused = False
        panel._speech_text = "Previously spoken text"
        panel._speech_resume_position = 1234
        panel._speech_resume_message_start = 0
        panel._speech_index = 3
        panel._speech_paths = {}
        panel._speech_boundaries = {}

        win._on_main_voice_selected(
            "ar-SA-ZariyahNeural", "Zariyah (Arabic)")
        _app.processEvents()

        self.assertEqual(
            win.settings["speech_voice"], "ar-SA-ZariyahNeural")
        # The toolbar button and the Chat panel share the same settings source.
        self.assertEqual(
            win.voice_button._current_voice(), "ar-SA-ZariyahNeural")
        # The old session/resume bookmark is gone, so the next Read is fresh.
        self.assertFalse(panel._speech_active)
        self.assertIsNone(panel._speech_resume_position)
        self.assertIsNone(panel._speech_resume_message_start)
        self.assertEqual(panel._speech_text, "")
        self.assertEqual(panel._speech_index, 0)

    def test_reset_is_safe_when_idle(self):
        panel = self.panel
        panel._speech_active = False
        panel._speech_resume_position = None
        # Must not raise when nothing is loaded.
        panel.reset_speech_for_voice_change()
        self.assertIsNone(panel._speech_resume_position)


if __name__ == "__main__":
    unittest.main()
