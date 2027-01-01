"""Single-instance hand-off for the Capio reader.

Double-clicking a PDF (or the floating translator forwarding one) launches a
new ``CapioReader.exe`` process. Instead of opening another window, every
later process connects to the already-running reader over a per-user local
named pipe, sends the document paths (possibly an empty "raise the window"
ping), and exits. The primary process opens the documents as tabs in the
existing window.

The transport is :class:`~PySide6.QtNetwork.QLocalServer` /
:class:`~PySide6.QtNetwork.QLocalSocket`, which uses Windows named pipes and
needs no network access.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("harmony_translator.single_instance")

#: How long a replacement/restart process waits for the old instance to
#: release the shared pipe before giving up and running standalone.
TAKEOVER_TIMEOUT_SECONDS = 10.0
_TAKEOVER_RETRY_SECONDS = 0.2


def server_name(app_key: str = "CapioReader") -> str:
    """Stable, per-user pipe name (different Windows sessions stay separate)."""
    user = (
        os.environ.get("USERNAME")
        or os.environ.get("USER")
        or os.environ.get("USERPROFILE", "")
        or "user"
    )
    user = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(user)).strip("._") or "user"
    return f"{app_key}.SingleInstance.{user}"


class SingleInstance(QObject):
    """Owns the primary instance's local server and forwards incoming paths."""

    def __init__(self, name: str, on_paths=None, parent: QObject | None = None):
        super().__init__(parent)
        self.name = name
        # Called with a list of path strings for every client message. An
        # empty list means "another process asked the window to come forward".
        self.on_paths = on_paths
        self.server: QLocalServer | None = None

    # ------------------------------------------------------------------ probe
    def is_another_running(self, timeout_ms: int = 250) -> bool:
        """Return True when a primary instance already owns the pipe."""
        socket = QLocalSocket()
        socket.connectToServer(self.name)
        connected = socket.waitForConnected(timeout_ms)
        if connected:
            socket.disconnectFromServer()
        socket.deleteLater()
        return connected

    # ----------------------------------------------------------------- primary
    def start_primary(self, *, wait_for_takeover: bool = False) -> bool:
        """Listen on the shared name.

        Returns True when this process owns the server. With
        ``wait_for_takeover`` (app restart hand-off), an old instance may still
        hold the pipe for a moment; retry until it exits and releases it.
        """
        deadline = time.monotonic() + TAKEOVER_TIMEOUT_SECONDS
        while True:
            # Remove a stale Unix socket / leftover address when no live server
            # owns it. Harmless on Windows for an active named pipe.
            QLocalServer.removeServer(self.name)
            server = QLocalServer(self)
            if server.listen(self.name):
                self.server = server
                self.server.newConnection.connect(self._accept_connection)
                log.info("Single-instance server listening on %r", self.name)
                return True
            server.deleteLater()
            if not wait_for_takeover or time.monotonic() >= deadline:
                log.warning(
                    "Could not listen on single-instance pipe %r; "
                    "continuing without IPC.", self.name)
                return False
            time.sleep(_TAKEOVER_RETRY_SECONDS)

    def close(self) -> None:
        if self.server is not None:
            try:
                self.server.close()
            except RuntimeError:
                pass
            self.server = None

    # ------------------------------------------------------------------ client
    @staticmethod
    def send_paths(name: str, paths, timeout_ms: int = 1500) -> bool:
        """Connect to the primary and deliver one JSON message, then leave."""
        socket = QLocalSocket()
        socket.connectToServer(name)
        if not socket.waitForConnected(timeout_ms):
            socket.deleteLater()
            return False
        payload = json.dumps(
            {"paths": [str(p) for p in (paths or [])]},
            ensure_ascii=False,
        ).encode("utf-8")
        try:
            socket.write(payload + b"\n")
            socket.flush()
            socket.waitForBytesWritten(timeout_ms)
            socket.disconnectFromServer()
            socket.waitForDisconnected(timeout_ms)
        except RuntimeError:
            pass
        finally:
            socket.deleteLater()
        return True

    # ----------------------------------------------------------------- server
    def _accept_connection(self) -> None:
        if self.server is None:
            return
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            buffer = bytearray()

            def read_available() -> None:
                try:
                    buffer.extend(bytes(socket.readAll()))
                except RuntimeError:
                    pass

            def handle_disconnected() -> None:
                read_available()
                data = bytes(buffer).decode("utf-8", "replace").strip()
                # A bare connectivity probe (e.g. is_another_running) opens and
                # closes the pipe without sending a message; ignore it.
                if not data:
                    try:
                        socket.deleteLater()
                    except RuntimeError:
                        pass
                    return
                paths = self._parse(data)
                try:
                    if self.on_paths is not None:
                        self.on_paths(paths)
                except Exception:
                    log.exception("Single-instance path handler failed")
                try:
                    socket.deleteLater()
                except RuntimeError:
                    pass

            socket.readyRead.connect(read_available)
            socket.disconnected.connect(handle_disconnected)
            # Reap a misbehaving client that never disconnects.
            QTimer.singleShot(5000, lambda s=socket: self._safe_delete(s))

    @staticmethod
    def _parse(data: str) -> list[str]:
        paths: list[str] = []
        for line in data.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(message, dict):
                continue
            raw_paths = message.get("paths") or []
            if isinstance(raw_paths, str):
                raw_paths = [raw_paths]
            for path in raw_paths:
                if isinstance(path, str) and path.strip():
                    paths.append(path.strip())
        return paths

    @staticmethod
    def _safe_delete(socket) -> None:
        try:
            socket.deleteLater()
        except RuntimeError:
            pass
