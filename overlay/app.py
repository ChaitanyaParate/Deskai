import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading

# Ensure repo root is importable when invoked via script path.
_ROOT_DIR = Path(__file__).resolve().parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from PyQt5.QtCore import QObject, QTimer, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QSystemTrayIcon

from overlay.popup import DeskAIPopup
from overlay.selection import ocr_image_file, read_x11_selection
from overlay.snip import RegionSnipOverlay

OVERLAY_SOCK = os.path.expanduser("~/.local/share/deskai/overlay.sock")


def send_overlay_command(cmd: str, socket_path: str = OVERLAY_SOCK) -> bool:
    """Send a short command to an already-running DeskAI overlay instance."""
    if not os.path.exists(socket_path):
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(1.0)
    try:
        sock.connect(socket_path)
        sock.sendall((cmd.strip() + "\n").encode("utf-8"))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _create_tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#f59e0b"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 12, 12)
    painter.setPen(QColor("#111827"))
    font = QFont("Sans", 32, QFont.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignCenter, "D")
    painter.end()
    return QIcon(pix)


class OverlayController(QObject):
    """Owns the persistent hidden popup, region snip overlay, tray menu, and UDS listener."""

    command_received = pyqtSignal(str)
    _ocr_ready_sig = pyqtSignal(str, int, int)

    def __init__(self, app: QApplication, socket_path: str = OVERLAY_SOCK) -> None:
        super().__init__()
        self._app = app
        self._socket_path = socket_path
        self._stopping = False
        self._server_sock = None

        self._popup = DeskAIPopup()
        self._snip = RegionSnipOverlay()

        self._snip.region_captured.connect(self._on_region_captured)
        self.command_received.connect(self.handle_command)
        self._ocr_ready_sig.connect(self._on_ocr_ready)

        self._setup_tray()
        self._start_ipc_listener()

    def _setup_tray(self) -> None:
        self._tray = QSystemTrayIcon(_create_tray_icon(), self)
        self._tray.setToolTip("DeskAI Overlay")
        menu = QMenu()

        act_popup = QAction("Lookup Selection (Alt+D)", menu)
        act_popup.triggered.connect(lambda: self.handle_command("popup"))
        menu.addAction(act_popup)

        act_snip = QAction("Snip Region (Ctrl+T)", menu)
        act_snip.triggered.connect(lambda: self.handle_command("snip"))
        menu.addAction(act_snip)

        act_notes = QAction("Open Study Notes", menu)
        act_notes.triggered.connect(self._open_notes_dir)
        menu.addAction(act_notes)

        menu.addSeparator()

        act_deactivate = QAction("Deactivate DeskAI (Alt+Shift+E)", menu)
        act_deactivate.triggered.connect(self._deactivate_deskai)
        menu.addAction(act_deactivate)

        act_quit = QAction("Quit DeskAI Overlay", menu)
        act_quit.triggered.connect(lambda: self.handle_command("quit"))
        menu.addAction(act_quit)

        self._tray.setContextMenu(menu)
        self._tray.show()

    def _open_notes_dir(self) -> None:
        notes_dir = Path(os.environ.get("DESKAI_NOTES_DIR", os.path.expanduser("~/DeskAI_Notes")))
        notes_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(notes_dir)))

    def _deactivate_deskai(self) -> None:
        deskai_bin = os.path.expanduser("~/.local/bin/deskai")
        try:
            subprocess.Popen(
                [deskai_bin, "off"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self.handle_command("quit")

    def _start_ipc_listener(self) -> None:
        sock_dir = os.path.dirname(self._socket_path)
        os.makedirs(sock_dir, exist_ok=True)
        if os.path.exists(self._socket_path):
            try:
                os.remove(self._socket_path)
            except OSError:
                pass

        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(self._socket_path)
        server.listen(5)
        self._server_sock = server

        def _accept_loop():
            while not self._stopping:
                try:
                    conn, _ = server.accept()
                except OSError:
                    break
                try:
                    data = conn.recv(1024).decode("utf-8", errors="ignore").strip()
                    if data:
                        self.command_received.emit(data)
                except OSError:
                    pass
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass

        threading.Thread(target=_accept_loop, daemon=True).start()

    def handle_command(self, cmd: str) -> None:
        action = (cmd or "").strip().lower()
        if action == "popup":
            text = read_x11_selection()
            pos = QCursor.pos()
            self._popup.lookup_text(text, pos.x(), pos.y())
        elif action == "snip":
            if self._popup.isVisible():
                self._popup.hide()
            self._snip.start_snip()
        elif action == "quit":
            self.shutdown()
            self._app.quit()

    def _on_region_captured(self, png_path: str, anchor_x: int, anchor_y: int) -> None:
        def _worker():
            text = ""
            try:
                text = ocr_image_file(png_path)
            finally:
                try:
                    os.unlink(png_path)
                except OSError:
                    pass
            self._ocr_ready_sig.emit(text, anchor_x, anchor_y)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ocr_ready(self, text: str, anchor_x: int, anchor_y: int) -> None:
        if text:
            self._popup.lookup_text(text, anchor_x, anchor_y)
        else:
            self._popup.show_message(
                "No text detected in the snipped region.", anchor_x, anchor_y
            )

    def shutdown(self) -> None:
        self._stopping = True
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        if os.path.exists(self._socket_path):
            try:
                os.remove(self._socket_path)
            except OSError:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description="DeskAI Native PyQt5 Overlay")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--daemon", action="store_true", help="Run persistent overlay daemon")
    group.add_argument("--popup", action="store_true", help="Open lookup popup for selection")
    group.add_argument("--snip", action="store_true", help="Open screen region snip overlay")
    group.add_argument("--quit", action="store_true", help="Stop running overlay daemon")
    args = parser.parse_args()

    if args.quit:
        return 0 if send_overlay_command("quit") else 1

    if args.popup and send_overlay_command("popup"):
        return 0
    if args.snip and send_overlay_command("snip"):
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName("DeskAI Overlay")
    app.setQuitOnLastWindowClosed(False)

    controller = OverlayController(app)
    app.aboutToQuit.connect(controller.shutdown)

    if args.popup:
        QTimer.singleShot(50, lambda: controller.handle_command("popup"))
    elif args.snip:
        QTimer.singleShot(50, lambda: controller.handle_command("snip"))

    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())

