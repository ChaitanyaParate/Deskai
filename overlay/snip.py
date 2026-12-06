import os
import tempfile
from typing import Optional

from PyQt5.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QWidget


class RegionSnipOverlay(QWidget):
    """Fullscreen frozen-screen rubber-band selector for OCR region snipping."""

    region_captured = pyqtSignal(str, int, int)
    cancelled = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("DeskAI · Snip")
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setMouseTracking(True)

        self._pixmap: Optional[QPixmap] = None
        self._screen_geo = QRect()
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._dragging = False

    def start_snip(self) -> None:
        """Freeze the monitor under the cursor and enter region selection."""
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            self.cancelled.emit()
            return

        self._screen_geo = screen.geometry()
        self._pixmap = screen.grabWindow(0)
        self._origin = None
        self._current = None
        self._dragging = False

        self.setGeometry(self._screen_geo)
        self.setCursor(Qt.CrossCursor)
        self.show()
        self.raise_()
        self.activateWindow()
        self.update()

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def paintEvent(self, event) -> None:
        if self._pixmap is None:
            return

        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self._pixmap)

        # Dim the entire screen, then redraw the un-dimmed region inside the selection.
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))

        sel = self._selection_rect()
        if not sel.isNull() and sel.width() > 1 and sel.height() > 1:
            painter.save()
            painter.setClipRect(sel)
            painter.drawPixmap(self.rect(), self._pixmap)
            painter.restore()

            pen = QPen(QColor("#f59e0b"), 2)
            painter.setPen(pen)
            painter.drawRect(sel.adjusted(0, 0, -1, -1))

            badge_text = f"{sel.width()} × {sel.height()}"
            badge_y = sel.top() - 22 if sel.top() >= 26 else sel.bottom() + 4
            badge_rect = QRect(sel.left(), badge_y, 88, 20)
            painter.fillRect(badge_rect, QColor(30, 34, 42, 220))
            painter.setPen(QColor("#f8fafc"))
            painter.drawText(badge_rect, Qt.AlignCenter, badge_text)
        else:
            hint_rect = QRect(20, 20, 310, 28)
            painter.fillRect(hint_rect, QColor(30, 34, 42, 220))
            painter.setPen(QColor("#f59e0b"))
            painter.drawRect(hint_rect.adjusted(0, 0, -1, -1))
            painter.setPen(QColor("#e5e9f0"))
            painter.drawText(
                hint_rect, Qt.AlignCenter, "Drag to select region  •  Esc to cancel"
            )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self._cancel()
            return
        if event.button() == Qt.LeftButton:
            self._origin = event.pos()
            self._current = event.pos()
            self._dragging = True
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._current = event.pos()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or not self._dragging:
            return
        self._dragging = False
        self._current = event.pos()
        sel = self._selection_rect()
        if self._pixmap is None or sel.width() < 12 or sel.height() < 12:
            self._cancel()
            return

        sx = self._pixmap.width() / max(1, self.width())
        sy = self._pixmap.height() / max(1, self.height())
        crop_rect = QRect(
            int(sel.x() * sx),
            int(sel.y() * sy),
            max(1, int(sel.width() * sx)),
            max(1, int(sel.height() * sy)),
        ).intersected(self._pixmap.rect())

        cropped = self._pixmap.copy(crop_rect)
        fd, png_path = tempfile.mkstemp(prefix="deskai_snip_", suffix=".png")
        os.close(fd)
        if not cropped.save(png_path, "PNG"):
            try:
                os.unlink(png_path)
            except OSError:
                pass
            self._cancel()
            return

        anchor_x = self._screen_geo.x() + sel.x()
        anchor_y = self._screen_geo.y() + sel.y() + sel.height() + 8
        self.hide()
        self.region_captured.emit(png_path, anchor_x, anchor_y)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._cancel()
            return
        super().keyPressEvent(event)

    def _cancel(self) -> None:
        self._dragging = False
        self.hide()
        self.cancelled.emit()

