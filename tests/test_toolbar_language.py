"""Main-toolbar From/To language menus for Chat translations."""
import unittest

from PySide6.QtWidgets import QApplication

from main import MainWindow

_app = QApplication.instance() or QApplication([])


class TestToolbarLanguageButtons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.window = MainWindow()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.window.close()
        except RuntimeError:
            pass

    def test_buttons_show_current_languages(self):
        win = self.window
        self.assertEqual(win.source_language_btn.text(), "From: Auto")
        self.assertEqual(win.target_language_btn.text(), "To: العربية")
        self.assertIn("auto", win._toolbar_language_actions["source"])
        self.assertIn("ar", win._toolbar_language_actions["target"])

    def test_choosing_target_language_updates_combo_settings_and_label(self):
        win = self.window
        win._toolbar_language_actions["target"]["fr"].trigger()
        self.assertEqual(win.target_combo.currentData(), "fr")
        self.assertEqual(win.target_language_btn.text(), "To: Français")
        self.assertEqual(win.settings["target_language"], "fr")
        self.assertTrue(
            win._toolbar_language_actions["target"]["fr"].isChecked())

    def test_choosing_source_language_updates_combo_and_label(self):
        win = self.window
        win._toolbar_language_actions["source"]["en"].trigger()
        self.assertEqual(win.source_combo.currentData(), "en")
        self.assertEqual(win.source_language_btn.text(), "From: English")
        self.assertEqual(win.settings["source_language"], "en")

    def test_toolbar_controls_follow_the_requested_order(self):
        from PySide6.QtWidgets import QToolBar

        toolbar = self.window.findChild(QToolBar)
        self.assertIsNotNone(toolbar)

        keys = []
        for action in toolbar.actions():
            if action.isSeparator():
                continue
            parts = [action.text() or ""]
            widget = toolbar.widgetForAction(action)
            if widget is not None:
                parts.append(widget.objectName() or "")
                text = getattr(widget, "text", None)
                if callable(text):
                    parts.append(text() or "")
            keys.append(" ".join(part for part in parts if part))

        def index_of(needle):
            for i, key in enumerate(keys):
                if needle in key:
                    return i
            self.fail(f"No toolbar control matching {needle!r} in {keys}")

        # The exact relative order requested for the reader toolbar.
        expected = [
            "fileMenuButton",   # File
            "Open",
            "−",                # zoom out
            "+",                # zoom in
            "Fit",
            "Pages",
            "selectionModeButton",  # Image / OCR mode
            "From:",
            "To:",
            "Settings",
            "themeButton",      # Themes
            "mainVolumeButton",  # playback volume
            "mainVoiceButton",   # Chat reading voice (♫)
            "◀",                # previous page
            "▶",                # next page
            "mainChatButton",   # Chat
            "chatTranslationButton",  # Chat Tr.
        ]
        indices = [index_of(token) for token in expected]
        self.assertEqual(len(set(indices)), len(indices), keys)
        self.assertEqual(indices, sorted(indices), keys)

    def test_tabs_have_a_fixed_uniform_width_and_elide(self):
        from PySide6.QtCore import Qt

        win = self.window
        bar = win.tabs.tabBar()

        # Long titles must not grow the tab: the width is a fixed constant.
        self.assertEqual(
            win._uniform_tab_width_value(), MainWindow.TAB_FIXED_WIDTH)
        self.assertEqual(MainWindow.TAB_FIXED_WIDTH, 360)

        win._apply_uniform_tab_width()
        style = win.tabs.styleSheet()
        self.assertIn("width: 360px", style)
        self.assertIn("max-width: 360px", style)

        # Text is elided and tabs never expand to fill the bar.
        self.assertEqual(bar.elideMode(), Qt.TextElideMode.ElideRight)
        self.assertFalse(bar.expanding())

        # Even an exceptionally long title cannot grow the tab's size hint.
        from PySide6.QtWidgets import QWidget

        win.tabs.addTab(QWidget(), "Short title")
        win.tabs.addTab(
            QWidget(),
            "Encyclopaedia of Mathematics — A very long title " * 4)
        for index in range(win.tabs.count()):
            self.assertEqual(
                bar.tabSizeHint(index).width(),
                MainWindow.TAB_FIXED_WIDTH)


if __name__ == "__main__":
    unittest.main()
