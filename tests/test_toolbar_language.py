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

    def test_page_navigation_sits_between_pages_and_language_menus(self):
        from PySide6.QtWidgets import QToolBar

        toolbar = self.window.findChild(QToolBar)
        self.assertIsNotNone(toolbar)
        tokens = []
        for action in toolbar.actions():
            if action.isSeparator():
                continue
            label = action.text()
            if not label:
                widget = toolbar.widgetForAction(action)
                label = (
                    getattr(widget, "text", lambda: "")()
                    or getattr(widget, "objectName", lambda: "")()
                )
            tokens.append(label)

        def index_containing(needle):
            for i, token in enumerate(tokens):
                if needle in token:
                    return i
            self.fail(f"No toolbar control containing {needle!r}: {tokens}")

        pages = index_containing("Pages")
        previous = index_containing("◀")
        following = index_containing("▶")
        source = index_containing("From:")
        target = index_containing("To:")
        settings = index_containing("Settings")
        self.assertLess(pages, previous)
        self.assertLess(previous, following)
        self.assertLess(following, source)
        self.assertLess(source, target)
        self.assertLess(target, settings)


if __name__ == "__main__":
    unittest.main()
