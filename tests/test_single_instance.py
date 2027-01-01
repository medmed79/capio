"""Single-instance hand-off: later reader processes forward documents over
a local named pipe to the already-running reader."""
import os
import time
import unittest
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from single_instance import SingleInstance, server_name

_app = QApplication.instance() or QApplication([])


def _unique_name() -> str:
    return f"CapioTest.SingleInstance.{uuid.uuid4().hex}"


def _pump_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    _app.processEvents()
    return predicate()


class SingleInstanceProtocolTest(unittest.TestCase):
    def test_server_name_is_stable_per_user(self):
        name = server_name("CapioReader")
        self.assertTrue(name.startswith("CapioReader.SingleInstance."))
        self.assertNotIn(" ", name)

    def test_send_to_missing_server_returns_false(self):
        self.assertFalse(
            SingleInstance.send_paths(_unique_name(), ["a.pdf"], timeout_ms=200))

    def test_primary_receives_forwarded_paths(self):
        name = _unique_name()
        received = []
        primary = SingleInstance(name, on_paths=received.append)
        try:
            self.assertTrue(primary.start_primary())
            self.assertTrue(primary.is_another_running())

            paths = [r"C:\Books\هارموني.pdf", "/tmp/other.pdf"]
            self.assertTrue(SingleInstance.send_paths(name, paths))

            self.assertTrue(_pump_until(lambda: bool(received)))
            self.assertEqual(received, [paths])
        finally:
            primary.close()

    def test_empty_message_still_invokes_handler(self):
        name = _unique_name()
        pings = []
        primary = SingleInstance(name, on_paths=pings.append)
        try:
            primary.start_primary()
            self.assertTrue(SingleInstance.send_paths(name, []))
            self.assertTrue(_pump_until(lambda: bool(pings)))
            self.assertEqual(pings, [[]])
        finally:
            primary.close()

    def test_parse_ignores_bad_lines(self):
        parsed = SingleInstance._parse(
            '{"paths": ["a.pdf", 7, "b.pdf"]}\n'
            "not json\n"
            '{"other": 1}\n'
        )
        self.assertEqual(parsed, ["a.pdf", "b.pdf"])


if __name__ == "__main__":
    unittest.main()
