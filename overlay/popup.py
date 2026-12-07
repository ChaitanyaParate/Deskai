import threading
from typing import Dict, List, Optional, Tuple

from PyQt5.QtCore import QEvent, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizeGrip,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from overlay.client_api import check_health, save_note_api, stream_chat

MODES: List[Tuple[str, str]] = [
    ("Dict", "deskai-dict"),
    ("Explain", "deskai-context"),
    ("Study+Save", "deskai-study"),
    ("ELI5", "deskai-eli5"),
    ("Debug", "deskai-debug"),
    ("Offline", "deskai-offline"),
]

_STYLESHEET = """
QWidget#DeskAIPopupRoot {
    background-color: #1e222a;
    border: 1px solid #353b48;
    border-radius: 10px;
    color: #e5e9f0;
}
QWidget#HeaderBar {
    background-color: #262b35;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    border-bottom: 1px solid #353b48;
}
QLabel#TitleLabel {
    color: #f8fafc;
    font-size: 13px;
    font-weight: 600;
}
QLabel#ContextLabel {
    color: #94a3b8;
    font-size: 11px;
}
QPushButton.HeaderBtn {
    background-color: transparent;
    color: #cbd5e1;
    border: 1px solid #3b4252;
    border-radius: 5px;
    padding: 3px 8px;
    font-size: 11px;
}
QPushButton.HeaderBtn:hover {
    background-color: #353b48;
    color: #ffffff;
}
QPushButton.HeaderBtn:checked {
    background-color: #f59e0b;
    color: #111827;
    border-color: #f59e0b;
    font-weight: 600;
}
QPushButton.ModePill {
    background-color: #262b35;
    color: #cbd5e1;
    border: 1px solid #353b48;
    border-radius: 12px;
    padding: 4px 10px;
    font-size: 11px;
}
QPushButton.ModePill:hover {
    border-color: #f59e0b;
    color: #ffffff;
}
QPushButton.ModePill:checked {
    background-color: #f59e0b;
    color: #111827;
    border-color: #f59e0b;
    font-weight: 600;
}
QTextBrowser#ResponseView {
    background-color: #1e222a;
    color: #e5e9f0;
    border: none;
    padding: 6px 10px;
    font-size: 13px;
    selection-background-color: #3b82f6;
}
QLineEdit#FollowupInput {
    background-color: #262b35;
    color: #f8fafc;
    border: 1px solid #3b4252;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
}
QLineEdit#FollowupInput:focus {
    border-color: #f59e0b;
}
QPushButton#SendBtn {
    background-color: #f59e0b;
    color: #111827;
    border: none;
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#SendBtn:hover {
    background-color: #fbbf24;
}
"""


class DeskAIPopup(QWidget):
    """Frameless, always-on-top floating study & debug popup for DeskAI."""

    _chunk_sig = pyqtSignal(int, str)
    _done_sig = pyqtSignal(int)
    _err_sig = pyqtSignal(int, str)
    _ctx_sig = pyqtSignal(str)
    _model_sig = pyqtSignal(str)
    _save_sig = pyqtSignal(bool, str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("DeskAIPopupRoot")
        self.setWindowTitle("DeskAI · Lookup")
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumSize(380, 280)
        self.resize(540, 440)
        self.setStyleSheet(_STYLESHEET)

        self._pinned = False
        self._drag_offset: Optional[QPoint] = None
        self._request_id = 0
        self._cancel_event: Optional[threading.Event] = None

        self._current_model = "deskai-context"
        self._backend_model = ""
        self._ctx_summary = ""
        self._current_term = ""
        self._current_response = ""
        self._messages: List[Dict[str, str]] = []
        self._prior_turns: List[Tuple[str, str]] = []

        self._build_ui()

        self._chunk_sig.connect(self._on_chunk)
        self._done_sig.connect(self._on_done)
        self._err_sig.connect(self._on_error)
        self._ctx_sig.connect(self._on_ctx_summary)
        self._model_sig.connect(self._on_backend_model)
        self._save_sig.connect(self._on_save_result)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 6)
        root.setSpacing(6)

        # ---- Header ----
        self._header = QWidget()
        self._header.setObjectName("HeaderBar")
        self._header.installEventFilter(self)
        header_layout = QHBoxLayout(self._header)
        header_layout.setContentsMargins(12, 8, 10, 8)
        header_layout.setSpacing(6)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)
        self._title_lbl = QLabel("DeskAI")
        self._title_lbl.setObjectName("TitleLabel")
        self._ctx_lbl = QLabel("Local desktop intelligence")
        self._ctx_lbl.setObjectName("ContextLabel")
        title_col.addWidget(self._title_lbl)
        title_col.addWidget(self._ctx_lbl)
        header_layout.addLayout(title_col, 1)

        self._pin_btn = QPushButton("Pin")
        self._pin_btn.setProperty("class", "HeaderBtn")
        self._pin_btn.setCheckable(True)
        self._pin_btn.toggled.connect(self._on_pin_toggled)

        self._copy_btn = QPushButton("Copy")
        self._copy_btn.setProperty("class", "HeaderBtn")
        self._copy_btn.clicked.connect(self._copy_response)

        self._save_btn = QPushButton("Save")
        self._save_btn.setProperty("class", "HeaderBtn")
        self._save_btn.clicked.connect(self._save_current_note)

        self._close_btn = QPushButton("×")
        self._close_btn.setProperty("class", "HeaderBtn")
        self._close_btn.clicked.connect(self._close_and_cancel)

        for btn in (self._pin_btn, self._copy_btn, self._save_btn, self._close_btn):
            header_layout.addWidget(btn)

        root.addWidget(self._header)

        # ---- Mode Pills ----
        pill_row = QHBoxLayout()
        pill_row.setContentsMargins(10, 2, 10, 0)
        pill_row.setSpacing(6)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        for idx, (label, model_id) in enumerate(MODES):
            btn = QPushButton(label)
            btn.setProperty("class", "ModePill")
            btn.setCheckable(True)
            if model_id == self._current_model:
                btn.setChecked(True)
            btn.clicked.connect(lambda _chk, m=model_id: self._switch_mode(m))
            self._mode_group.addButton(btn, idx)
            pill_row.addWidget(btn)
        pill_row.addStretch(1)
        root.addLayout(pill_row)

        # ---- Markdown Response Body ----
        self._body = QTextBrowser()
        self._body.setObjectName("ResponseView")
        self._body.setOpenExternalLinks(True)
        root.addWidget(self._body, 1)

        # ---- Footer Follow-up Bar ----
        footer = QHBoxLayout()
        footer.setContentsMargins(10, 0, 6, 0)
        footer.setSpacing(6)

        self._input = QLineEdit()
        self._input.setObjectName("FollowupInput")
        self._input.setPlaceholderText("Ask a follow-up or enter a term...")
        self._input.returnPressed.connect(self._submit_followup)

        self._send_btn = QPushButton("Send")
        self._send_btn.setObjectName("SendBtn")
        self._send_btn.clicked.connect(self._submit_followup)

        self._grip = QSizeGrip(self)

        footer.addWidget(self._input, 1)
        footer.addWidget(self._send_btn)
        footer.addWidget(self._grip, 0, Qt.AlignBottom)
        root.addLayout(footer)

    def lookup_text(self, text: str, x: int, y: int) -> None:
        """Show popup near (x, y) and stream an explanation for the given text."""
        clean = (text or "").strip()
        if not clean:
            self.open_empty(x, y)
            return

        self._current_term = clean
        self._prior_turns = []
        self._messages = [{"role": "user", "content": clean}]
        self._set_title(clean)
        self._position_near(x, y)
        self._show_popup()
        self._refresh_context_label()
        self._start_stream()

    def open_empty(self, x: int, y: int) -> None:
        """Open popup ready for manual query input when nothing is highlighted."""
        self._cancel_active_stream()
        self._current_term = ""
        self._current_response = ""
        self._messages = []
        self._prior_turns = []
        self._title_lbl.setText("Ask DeskAI")
        self._body.setMarkdown(
            "_No text highlighted._ Type a question below, or use **Ctrl+T** to snip a screen region."
        )
        self._position_near(x, y)
        self._show_popup()
        self._refresh_context_label()
        self._input.setFocus()

    def show_message(self, message: str, x: int, y: int) -> None:
        """Display a status/error notice near (x, y)."""
        self._cancel_active_stream()
        self._title_lbl.setText("DeskAI")
        self._body.setMarkdown(message)
        self._position_near(x, y)
        self._show_popup()

    def _show_popup(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def _set_title(self, text: str) -> None:
        one_line = " ".join(text.split())
        if len(one_line) > 48:
            one_line = one_line[:45].rstrip() + "..."
        self._title_lbl.setText(one_line)

    def _position_near(self, x: int, y: int) -> None:
        screen = QGuiApplication.screenAt(QPoint(x, y)) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        w = self.width()
        h = self.height()

        px = x + 12
        py = y + 16
        if py + h > avail.bottom() - 8:
            py = y - h - 16
        px = max(avail.left() + 8, min(px, avail.right() - w - 8))
        py = max(avail.top() + 8, min(py, avail.bottom() - h - 8))
        self.move(px, py)

    def _update_subtitle(self) -> None:
        parts = [p for p in (self._backend_model, self._ctx_summary) if p]
        self._ctx_lbl.setText(" · ".join(parts) if parts else "Local desktop intelligence")

    def _on_ctx_summary(self, summary: str) -> None:
        self._ctx_summary = summary
        self._update_subtitle()

    def _on_backend_model(self, model: str) -> None:
        self._backend_model = model
        self._update_subtitle()

    def _refresh_context_label(self) -> None:
        selected_mode = self._current_model

        def _worker():
            try:
                health = check_health(timeout=1.0)
                model_key = "local_model" if selected_mode == "deskai-offline" else "active_model"
                backend_model = (health.get(model_key) or "").strip()
                if backend_model:
                    self._model_sig.emit(backend_model)
                ctx = health.get("context") or {}
                label = ctx.get("context_label") or "unknown"
                win = (ctx.get("window_title") or "").strip()
                if len(win) > 40:
                    win = win[:37].rstrip() + "..."
                summary = f"{label} · {win}" if win else label
                self._ctx_sig.emit(summary)
            except Exception:
                self._model_sig.emit("")
                self._ctx_sig.emit("Daemon offline — start deskai.service")

        threading.Thread(target=_worker, daemon=True).start()

    def _cancel_active_stream(self) -> None:
        self._request_id += 1
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._cancel_event = None

    def _start_stream(self) -> None:
        self._cancel_active_stream()
        req_id = self._request_id
        cancel_ev = threading.Event()
        self._cancel_event = cancel_ev
        self._current_response = ""
        self._render_turns(streaming_placeholder=True)

        messages_copy = [dict(m) for m in self._messages]
        model = self._current_model

        def _worker():
            try:
                for chunk in stream_chat(
                    model,
                    messages_copy,
                    cancel_event=cancel_ev,
                    on_backend_model=lambda m: self._model_sig.emit(m),
                ):
                    if cancel_ev.is_set():
                        return
                    self._chunk_sig.emit(req_id, chunk)
                if not cancel_ev.is_set():
                    self._done_sig.emit(req_id)
            except Exception as exc:
                if not cancel_ev.is_set():
                    self._err_sig.emit(req_id, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _render_turns(self, streaming_placeholder: bool = False) -> None:
        blocks: List[str] = []
        for idx, (user_q, ans) in enumerate(self._prior_turns):
            if idx == 0:
                blocks.append(ans)
            else:
                blocks.append(f"---\n**You:** {user_q}\n\n{ans}")

        if self._current_response:
            if self._prior_turns:
                last_q = self._messages[-1]["content"] if self._messages else ""
                blocks.append(f"---\n**You:** {last_q}\n\n{self._current_response}")
            else:
                blocks.append(self._current_response)
        elif streaming_placeholder:
            if self._prior_turns:
                last_q = self._messages[-1]["content"] if self._messages else ""
                blocks.append(f"---\n**You:** {last_q}\n\n_Thinking..._")
            else:
                blocks.append("_Connecting to DeskAI..._")

        sb = self._body.verticalScrollBar()
        at_bottom = sb.value() >= max(0, sb.maximum() - 24)
        self._body.setMarkdown("\n\n".join(blocks))
        if at_bottom:
            sb.setValue(sb.maximum())

    def _on_chunk(self, req_id: int, chunk: str) -> None:
        if req_id != self._request_id:
            return
        self._current_response += chunk
        self._render_turns()

    def _on_done(self, req_id: int) -> None:
        if req_id != self._request_id:
            return
        if self._current_response:
            self._messages.append({"role": "assistant", "content": self._current_response})

    def _on_error(self, req_id: int, err: str) -> None:
        if req_id != self._request_id:
            return
        self._current_response = (
            f"**DeskAI connection error:** `{err}`\n\n"
            "Check that `deskai.service` is running (`systemctl --user status deskai`)."
        )
        self._render_turns()

    def _switch_mode(self, model_id: str) -> None:
        self._current_model = model_id
        if self._current_term:
            self._prior_turns = []
            self._messages = [{"role": "user", "content": self._current_term}]
            self._start_stream()

    def _submit_followup(self) -> None:
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()

        if not self._current_term or not self._messages:
            self._current_term = text
            self._prior_turns = []
            self._messages = [{"role": "user", "content": text}]
            self._set_title(text)
            self._start_stream()
            return

        if self._current_response:
            prev_q = self._messages[-2]["content"] if len(self._messages) >= 2 and self._messages[-1]["role"] == "assistant" else self._current_term
            self._prior_turns.append((prev_q, self._current_response))
            if self._messages[-1]["role"] != "assistant":
                self._messages.append({"role": "assistant", "content": self._current_response})

        self._messages.append({"role": "user", "content": text})
        self._start_stream()

    def _on_pin_toggled(self, checked: bool) -> None:
        self._pinned = checked

    def _copy_response(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None and self._current_response:
            clipboard.setText(self._current_response)
            self._copy_btn.setText("Copied!")
            QTimer.singleShot(1500, lambda: self._copy_btn.setText("Copy"))

    def _save_current_note(self) -> None:
        if not self._current_term or not self._current_response:
            return
        term = self._current_term
        explanation = self._current_response

        def _worker():
            try:
                path = save_note_api(term, explanation)
                self._save_sig.emit(True, path)
            except Exception as exc:
                self._save_sig.emit(False, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_save_result(self, ok: bool, detail: str) -> None:
        self._save_btn.setText("Saved!" if ok else "Failed")
        if ok and detail:
            self._ctx_lbl.setText(f"Saved → {detail}")
        QTimer.singleShot(1800, lambda: self._save_btn.setText("Save"))

    def _close_and_cancel(self) -> None:
        self._cancel_active_stream()
        self.hide()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._close_and_cancel()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.WindowDeactivate and not self._pinned and self.isVisible():
            self.hide()
        super().changeEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if obj is self._header:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
                return True
            if event.type() == QEvent.MouseMove and self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
                self.move(event.globalPos() - self._drag_offset)
                return True
            if event.type() == QEvent.MouseButtonRelease:
                self._drag_offset = None
                return True
        return super().eventFilter(obj, event)

