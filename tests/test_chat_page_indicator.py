"""The Chat header shows a persistent Page n / total indicator that follows
the reader, including successive-reading page turns (which scroll the book)."""
import time

from tests.test_app import _GuiCase, _make_pdf_file


class TestChatPageIndicator(_GuiCase):
    def _wait_for(self, predicate, timeout=15.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        self.app.processEvents()
        return predicate()

    def test_indicator_tracks_current_page(self):
        from main import MainWindow

        window = MainWindow()
        try:
            path = _make_pdf_file("chat_page_indicator.pdf", pages=4)
            book = window._add_tab(path)
            self.assertIsNotNone(book)
            self.assertTrue(self._wait_for(
                lambda: len(getattr(book.reader, "_labels", [])) == 4))

            window.show()
            window.chat_button.click()
            self.assertTrue(self._wait_for(
                lambda: window._chat_page_label is not None))
            self.app.processEvents()

            label = window._chat_page_label
            self.assertFalse(label.isHidden())
            self.assertEqual(label.text(), "Page 1 / 4")

            book.scroll_to_page(2)
            self.assertTrue(self._wait_for(
                lambda: book.current_page() == 2))
            self.app.processEvents()
            self.assertEqual(label.text(), "Page 3 / 4")

            book.scroll_to_page(0)
            self.assertTrue(self._wait_for(
                lambda: book.current_page() == 0))
            self.app.processEvents()
            self.assertEqual(label.text(), "Page 1 / 4")
        finally:
            window.close()
            self.app.processEvents()

    def test_indicator_hidden_without_a_book(self):
        from main import MainWindow

        window = MainWindow()
        try:
            window.show()
            window.chat_button.click()
            self.assertTrue(self._wait_for(
                lambda: window._chat_page_label is not None))
            label = window._chat_page_label
            self.assertEqual(label.text(), "")
            self.assertTrue(label.isHidden())
        finally:
            window.close()
            self.app.processEvents()
