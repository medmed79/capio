"""Ctrl + left-drag on a PDF page pans the view (hand tool) instead of
drawing the translation selection; Ctrl also swaps the cross cursor for a hand."""
import unittest

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication

from reader.continuous import ContinuousReader, PageLabel

_app = QApplication.instance() or QApplication([])


class _Bar:
    def __init__(self, value=0):
        self._value = value

    def value(self):
        return self._value

    def setValue(self, value):
        self._value = value


def _mouse(kind, x, y, button, buttons=None,
           modifiers=Qt.KeyboardModifier.NoModifier, gx=None, gy=None):
    global_pos = QPointF(x if gx is None else gx, y if gy is None else gy)
    return QMouseEvent(
        kind, QPointF(x, y), global_pos, button,
        button if buttons is None else buttons, modifiers)


class TestCtrlHandPan(unittest.TestCase):
    def _label(self, h=200, v=300):
        label = PageLabel(3)
        label.resize(320, 420)
        pixmap = QPixmap(220, 320)
        pixmap.fill(QColor("white"))
        label.setPixmap(pixmap)
        label._pan_hbar = _Bar(h)
        label._pan_vbar = _Bar(v)
        return label

    def test_ctrl_drag_pans_both_scrollbars_without_selection(self):
        label = self._label()
        selected = []
        label.selected.connect(lambda index, rect: selected.append(index))

        label.mousePressEvent(_mouse(
            QEvent.Type.MouseButtonPress, 40, 40,
            Qt.MouseButton.LeftButton,
            modifiers=Qt.KeyboardModifier.ControlModifier))

        self.assertTrue(label._panning)
        self.assertFalse(label._dragging)
        self.assertEqual(
            label.cursor().shape(), Qt.CursorShape.ClosedHandCursor)

        # Drag up-left by (-30, +50): content follows the hand.
        label.mouseMoveEvent(_mouse(
            QEvent.Type.MouseMove, 10, 90,
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ControlModifier))

        self.assertEqual(label._pan_hbar.value(), 230)
        self.assertEqual(label._pan_vbar.value(), 250)
        self.assertEqual(selected, [])

        label.mouseReleaseEvent(_mouse(
            QEvent.Type.MouseButtonRelease, 10, 90,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier))

        self.assertFalse(label._panning)
        # Ctrl still held at release -> open hand, ready for another pan.
        self.assertEqual(
            label.cursor().shape(), Qt.CursorShape.OpenHandCursor)
        self.assertEqual(selected, [])

    def test_ctrl_hover_shows_open_hand_and_release_restores_cross(self):
        label = self._label()

        label.set_ctrl_pan_cursor(True)
        self.assertEqual(
            label.cursor().shape(), Qt.CursorShape.OpenHandCursor)

        # A hover move carrying Ctrl updates the cursor without a drag.
        label.mouseMoveEvent(_mouse(
            QEvent.Type.MouseMove, 50, 60,
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier))
        self.assertEqual(
            label.cursor().shape(), Qt.CursorShape.OpenHandCursor)

        label.set_ctrl_pan_cursor(False)
        self.assertEqual(
            label.cursor().shape(), Qt.CursorShape.CrossCursor)

    def test_plain_drag_still_makes_selection(self):
        label = self._label()
        selected = []
        label.selected.connect(lambda index, rect: selected.append(index))

        label.mousePressEvent(_mouse(
            QEvent.Type.MouseButtonPress, 30, 30,
            Qt.MouseButton.LeftButton))
        self.assertTrue(label._dragging)
        self.assertFalse(label._panning)
        label.mouseMoveEvent(_mouse(
            QEvent.Type.MouseMove, 150, 150,
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton))
        label.mouseReleaseEvent(_mouse(
            QEvent.Type.MouseButtonRelease, 150, 150,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton))
        self.assertEqual(selected, [3])

    def test_reader_wires_scrollbars_into_pages(self):
        reader = ContinuousReader(lambda _i, _z: None)
        try:
            reader.set_document([(200.0, 300.0)], render=False)
            self.assertEqual(len(reader._labels), 1)
            page = reader._labels[0]
            self.assertIs(page._pan_hbar, reader.horizontalScrollBar())
            self.assertIs(page._pan_vbar, reader.verticalScrollBar())
        finally:
            reader._timer.stop()
            reader._pump.stop()
            reader.deleteLater()
            _app.processEvents()

    def test_ctrl_key_events_trigger_cursor_refresh(self):
        from unittest import mock
        from PySide6.QtGui import QKeyEvent

        reader = ContinuousReader(lambda _i, _z: None)
        try:
            with mock.patch.object(
                    reader, "_refresh_hovered_page_cursor") as refresh:
                press = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Control,
                    Qt.KeyboardModifier.NoModifier)
                reader.eventFilter(reader, press)
                refresh.assert_called_once_with(True)

                release = QKeyEvent(
                    QEvent.Type.KeyRelease, Qt.Key.Key_Control,
                    Qt.KeyboardModifier.NoModifier)
                reader.eventFilter(reader, release)
                refresh.assert_called_with(False)
        finally:
            reader._timer.stop()
            reader._pump.stop()
            reader.deleteLater()
            _app.processEvents()


if __name__ == "__main__":
    unittest.main()
