"""Toolbar volume button: pop-up slider, persisted preference, player wiring."""
import json
import os
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tests.test_app import _GuiCase

_app = QApplication.instance() or QApplication([])


class _FakeAudioOutput:
    def __init__(self):
        self.volume = 1.0

    def setVolume(self, value):
        self.volume = value


class VolumeToolButtonTest(unittest.TestCase):
    def test_initial_value_and_icon(self):
        from ui.volume_control import VolumeToolButton, volume_icon

        button = VolumeToolButton(70)
        try:
            self.assertEqual(button.volume(), 70)
            self.assertEqual(button._value_label.text(), "70%")
            self.assertEqual(button.text(), volume_icon(70))
            self.assertEqual(button.text(), "🔊")
            button.set_volume(25)
            self.assertEqual(button.text(), "🔉")
        finally:
            button.deleteLater()

    def test_slider_updates_icon_label_and_signal(self):
        from ui.volume_control import VolumeToolButton

        button = VolumeToolButton(60)
        values = []
        button.volumeChanged.connect(values.append)
        try:
            button._slider.setValue(0)
            self.assertEqual(values[-1], 0)
            self.assertEqual(button.text(), "🔇")
            self.assertEqual(button._value_label.text(), "0%")

            button._slider.setValue(85)
            self.assertEqual(values[-1], 85)
            self.assertEqual(button.text(), "🔊")
            self.assertEqual(button._value_label.text(), "85%")
        finally:
            button.deleteLater()

    def test_set_volume_clamps_bad_input(self):
        from ui.volume_control import VolumeToolButton

        button = VolumeToolButton(250)
        try:
            self.assertEqual(button.volume(), 100)
            button.set_volume(-40)
            self.assertEqual(button.volume(), 0)
            button.set_volume("not-a-number")
            self.assertEqual(button.volume(), 100)
        finally:
            button.deleteLater()


class SpeechVolumeSettingsTest(unittest.TestCase):
    def test_fraction_clamps_and_validates(self):
        from config.settings import playback_volume_fraction

        self.assertEqual(playback_volume_fraction({"speech_volume": 150}), 1.0)
        self.assertEqual(playback_volume_fraction({"speech_volume": -5}), 0.0)
        self.assertAlmostEqual(
            playback_volume_fraction({"speech_volume": "40"}), 0.4)
        self.assertEqual(playback_volume_fraction({}), 1.0)
        self.assertEqual(
            playback_volume_fraction({"speech_volume": "bad"}), 1.0)

    def test_speech_volume_persists(self):
        from config import settings as settings_module

        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "settings.json"
            with mock.patch.object(settings_module, "SETTINGS_PATH", path):
                settings = settings_module.load()
                settings["speech_volume"] = 33
                settings_module.save(settings)
                reloaded = settings_module.load()
                self.assertEqual(reloaded["speech_volume"], 33)
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(raw["speech_volume"], 33)


class MainWindowVolumeWiringTest(_GuiCase):
    def test_toolbar_button_updates_settings_and_live_outputs(self):
        from config import settings as settings_module
        from main import MainWindow
        from ui.volume_control import VolumeToolButton

        window = MainWindow()
        original_popups = list(window.popups)
        fake_popup = SimpleNamespace(_audio_output=_FakeAudioOutput())
        try:
            self.assertIsInstance(window.volume_button, VolumeToolButton)
            self.assertEqual(window.volume_button.volume(), 100)
            # The old percentage combo is kept but removed from the toolbar.
            self.assertFalse(
                window._toolbar.isAncestorOf(window.zoom_combo))
            self.assertTrue(
                window._toolbar.isAncestorOf(window.volume_button))

            window.popups = [fake_popup]
            window.volume_button.volumeChanged.emit(40)

            self.assertEqual(window.settings["speech_volume"], 40)
            self.assertAlmostEqual(
                settings_module._PLAYBACK_VOLUME, 0.4)
            self.assertAlmostEqual(fake_popup._audio_output.volume, 0.4)

            # Persist immediately (the slider normally debounces this).
            window._volume_save_timer.stop()
            window._save_volume_setting()
            saved = json.loads(
                settings_module.SETTINGS_PATH.read_text(encoding="utf-8"))
            self.assertEqual(saved["speech_volume"], 40)
        finally:
            # Never leave a non-widget fake in popups: closeEvent closes them.
            window.popups = original_popups
            timer = getattr(window, "_volume_save_timer", None)
            if timer is not None:
                timer.stop()
            window.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
