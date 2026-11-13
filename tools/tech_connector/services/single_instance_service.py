"""Per-install desktop single-instance coordination."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

from PySide6.QtCore import QIODevice, QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def desktop_instance_name(
    executable: str | None = None,
    app_root: str | Path | None = None,
) -> str:
    """Return a stable key that keeps dev and installed copies independent."""

    executable_path = Path(executable or sys.executable).expanduser().resolve()
    root_path = Path(app_root or Path(__file__).resolve().parents[1]).expanduser().resolve()
    scope = f"{executable_path}|{root_path}".casefold().encode("utf-8", errors="replace")
    return "tech-connector-" + hashlib.sha256(scope).hexdigest()[:24]


class DesktopSingleInstance(QObject):
    """Route repeat launches to the existing window for the same install."""

    def __init__(self, server_name: str, parent=None) -> None:
        super().__init__(parent)
        self.server_name = str(server_name)
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self._accept_connections)
        self._owns_server = False
        self._activation_target = None
        self._activation_pending = False

    def claim(self, timeout_ms: int = 250) -> bool:
        """Claim this install scope, or notify the process that already owns it."""

        probe = QLocalSocket()
        probe.connectToServer(self.server_name, QIODevice.WriteOnly)
        if probe.waitForConnected(max(25, int(timeout_ms))):
            probe.write(b"activate")
            probe.flush()
            probe.waitForBytesWritten(max(25, int(timeout_ms)))
            probe.disconnectFromServer()
            return False

        # A crashed process can leave a stale endpoint on Unix. On Windows the
        # named pipe is normally removed by the OS, and removeServer is safe.
        QLocalServer.removeServer(self.server_name)
        self._owns_server = bool(self.server.listen(self.server_name))
        return self._owns_server

    def set_activation_target(self, target) -> None:
        self._activation_target = target
        if self._activation_pending:
            self._activation_pending = False
            self._activate_target()

    def _accept_connections(self) -> None:
        received_activation = False
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if socket is None:
                continue
            # A successful connection is itself the activation signal. Reading
            # the small payload is best-effort because a repeat launcher exits
            # immediately after notifying this process.
            received_activation = True
            if not socket.bytesAvailable():
                socket.waitForReadyRead(100)
            socket.readAll()
            socket.disconnectFromServer()
            socket.deleteLater()
        if received_activation:
            self._activate_target()

    def _activate_target(self) -> None:
        target = self._activation_target
        if target is None:
            self._activation_pending = True
            return
        try:
            if hasattr(target, "isMinimized") and target.isMinimized():
                target.showNormal()
            elif not target.isVisible():
                target.show()
            target.raise_()
            target.activateWindow()
        except Exception:
            pass

    def close(self) -> None:
        if not self._owns_server:
            return
        if self.server.isListening():
            self.server.close()
        QLocalServer.removeServer(self.server_name)
        self._owns_server = False
