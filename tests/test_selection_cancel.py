"""Right-click during a left-drag page selection cancels the translation."""
import unittest

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication

from reader.continuous import PageLabel

_app = QApplication.instance() or QApplication([])


def _mouse(kind: QEvent.Type, x: int, y: int,
           button: Qt.MouseButton,
           buttons: Qt.MouseButton | None = None) -> QMouseEvent:
    return QMouseEvent(
        kind, QPointF(x, y), button,
        button if buttons is None else buttons,
        Qt.KeyboardModifier.NoModifier)


class TestPageLabelSelectionCancel(unittest.TestCase):
    def _label(self) -> PageLabel:
        label = PageLabel(7)
        label.resize(320, 420)
        pixmap = QPixmap(220, 320)
        pixmap.fill(QColor("white"))
        label.setPixmap(pixmap)
        return label

    def _left_drag(self, label: PageLabel) -> None:
        label.mousePressEvent(
            _mouse(QEvent.Type.MouseButtonPress, 30, 30,
                   Qt.MouseButton.LeftButton))
        label.mouseMoveEvent(
            _mouse(QEvent.Type.MouseMove, 150, 150,
                   Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton))

    def _left_release(self, label: PageLabel) -> None:
        label.mouseReleaseEvent(
            _mouse(QEvent.Type.MouseButtonRelease, 150, 150,
                   Qt.MouseButton.LeftButton))

    def test_normal_drag_emits_selection(self):
        label = self._label()
        received = []
        label.selected.connect(lambda index, rect: received.append((index, rect)))
        self._left_drag(label)
        self._left_release(label)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][0], 7)

    def test_right_press_during_drag_cancels_selection(self):
        label = self._label()
        received = []
        label.selected.connect(lambda index, rect: received.append((index, rect)))
        self._left_drag(label)

        label.mousePressEvent(
            _mouse(QEvent.Type.MouseButtonPress, 150, 150,
                   Qt.MouseButton.RightButton))
        self.assertTrue(label._drag_cancelled)
        self.assertFalse(label._band.isVisible())

        self._left_release(label)
        self.assertEqual(received, [])

    def test_cancel_chord_suppresses_context_menu_once(self):
        label = self._label()
        menus = []
        label.contextRequested.connect(lambda index, pos: menus.append(index))
        self._left_drag(label)
        label.mousePressEvent(
            _mouse(QEvent.Type.MouseButtonPress, 120, 120,
                   Qt.MouseButton.RightButton))

        event = QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(120, 120), QPoint(200, 200))
        label.contextMenuEvent(event)
        self.assertEqual(menus, [])
        self.assertFalse(label._suppress_context_menu)

        # A later ordinary right-click still opens the page menu.
        event2 = QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(10, 10), QPoint(90, 90))
        label.contextMenuEvent(event2)
        self.assertEqual(menus, [7])


if __name__ == "__main__":
    unittest.main()
