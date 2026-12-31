"""Chat transcript follows speech, but detaches while the user scrolls/selects
and snaps back to the spoken word when the gesture ends."""
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, Qt, QPointF, QPoint
from PySide6.QtGui import QTextCursor, QWheelEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from ui.chat_panel import ChatPanel

_app = QApplication.instance() or QApplication([])


class TestChatSpeechScrollFollow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel = ChatPanel(lambda: {"speech_rate": 1.0})
        cls.panel.resize(900, 700)
        cls.panel.show()
        _app.processEvents()
        cls.panel.transcript.setPlainText(
            "\n".join(f"Spoken line {i} " + ("word " * 12) for i in range(220)))
        _app.processEvents()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.panel.close()
        except RuntimeError:
            pass

    def _end_cursor(self):
        cursor = QTextCursor(self.panel.transcript.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        return cursor

    def test_center_scrolls_when_following(self):
        panel = self.panel
        panel._speech_follow_suspended = False
        panel._last_highlight_cursor = None
        bar = panel.transcript.verticalScrollBar()
        with mock.patch.object(bar, "setValue") as set_value:
            panel._center_cursor_in_transcript(self._end_cursor())
        self.assertTrue(set_value.called)
        self.assertIsNotNone(panel._last_highlight_cursor)

    def test_center_is_paused_while_user_interacting(self):
        panel = self.panel
        panel._speech_follow_suspended = True
        bar = panel.transcript.verticalScrollBar()
        with mock.patch.object(bar, "setValue") as set_value:
            panel._center_cursor_in_transcript(self._end_cursor())
        self.assertFalse(set_value.called)
        # The latest highlight is still remembered for the snap-back.
        self.assertIsNotNone(panel._last_highlight_cursor)

    def test_resume_snaps_back_to_highlight(self):
        panel = self.panel
        panel._speech_active = True
        panel._speech_follow_suspended = True
        panel._last_highlight_cursor = self._end_cursor()
        bar = panel.transcript.verticalScrollBar()
        with mock.patch.object(bar, "setValue") as set_value:
            panel._resume_speech_follow()
        self.assertFalse(panel._speech_follow_suspended)
        self.assertTrue(set_value.called)

    def test_wheel_event_detaches_follow_without_accepting(self):
        panel = self.panel
        panel._speech_follow_suspended = False
        event = QWheelEvent(
            QPointF(10, 10), QPointF(10, 10),
            QPoint(0, 0), QPoint(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False)
        handled = panel.eventFilter(panel.transcript.viewport(), event)
        self.assertFalse(handled)  # default scrolling still happens
        self.assertTrue(panel._speech_follow_suspended)
        self.assertTrue(panel._speech_follow_resume_timer.isActive())
        self.assertEqual(panel._speech_follow_resume_timer.interval(), 2000)

    def test_hover_move_restarts_idle_while_browsing(self):
        panel = self.panel
        panel._speech_follow_suspended = True
        panel._speech_follow_resume_timer.stop()
        move = QMouseEvent(
            QEvent.Type.MouseMove, QPointF(8, 8),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier)
        panel.eventFilter(panel.transcript.viewport(), move)
        self.assertTrue(panel._speech_follow_resume_timer.isActive())

    def test_drag_move_does_not_arm_idle_before_release(self):
        panel = self.panel
        panel._speech_follow_suspended = True
        panel._speech_follow_resume_timer.stop()
        move = QMouseEvent(
            QEvent.Type.MouseMove, QPointF(8, 8),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)
        panel.eventFilter(panel.transcript.viewport(), move)
        self.assertFalse(panel._speech_follow_resume_timer.isActive())

    def test_press_begins_and_release_schedules_resume(self):
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QPoint, QEvent as QEvt
        panel = self.panel
        panel._speech_follow_suspended = False
        press = QMouseEvent(
            QEvt.Type.MouseButtonPress, QPointF(5, 5),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)
        panel.eventFilter(panel.transcript.viewport(), press)
        self.assertTrue(panel._speech_follow_suspended)
        release = QMouseEvent(
            QEvt.Type.MouseButtonRelease, QPointF(5, 5),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)
        with mock.patch.object(panel, "_resume_speech_follow") as resume:
            panel.eventFilter(panel.transcript.viewport(), release)
            # Release defers the snap via a short timer.
            self.assertFalse(resume.called)

    def test_active_selection_blocks_snap_until_deselected(self):
        panel = self.panel
        doc = panel.transcript.document()

        selection = QTextCursor(doc)
        selection.setPosition(40)
        selection.setPosition(120, QTextCursor.MoveMode.KeepAnchor)
        panel.transcript.setTextCursor(selection)
        self.assertTrue(panel.transcript.textCursor().hasSelection())

        panel._speech_active = True
        panel._speech_follow_suspended = False
        panel._last_highlight_cursor = self._end_cursor()
        bar = panel.transcript.verticalScrollBar()

        # Per-boundary centering is blocked while the user has a selection.
        with mock.patch.object(bar, "setValue") as set_value:
            panel._center_cursor_in_transcript(self._end_cursor())
        self.assertFalse(set_value.called)

        # Idle resume also stays detached instead of yanking to the word.
        panel._speech_follow_suspended = False
        panel._resume_speech_follow()
        self.assertTrue(panel._speech_follow_suspended)

        # A click elsewhere clears the selection; resume then snaps back.
        cleared = QTextCursor(doc)
        cleared.movePosition(QTextCursor.MoveOperation.Start)
        panel.transcript.setTextCursor(cleared)
        self.assertFalse(panel.transcript.textCursor().hasSelection())
        panel._speech_follow_suspended = True
        with mock.patch.object(bar, "setValue") as set_value:
            panel._resume_speech_follow()
        self.assertFalse(panel._speech_follow_suspended)
        self.assertTrue(set_value.called)


if __name__ == "__main__":
    unittest.main()
