"""Dual-box interactive crop editor (Webcam + Content) and live 9:16 vertical preview widget."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from multitool.utils.crop_utils import CropRect


class DualCropWidget(QWidget):
    """Interactive frame editor with two color-coded draggable boxes: Webcam (blue) and Content (green)."""

    regions_changed = Signal(object, object)  # (webcam_crop: CropRect, content_crop: CropRect)

    _HANDLE_RADIUS = 12.0
    _MIN_NORM_SIZE = 0.08

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._webcam = CropRect(0.70, 0.03, 0.28, 0.34)
        self._content = CropRect(0.10, 0.04, 0.60, 0.92)
        self._active_target: str = "webcam"  # drawn on top & hit-tested first
        self._drag_target: str | None = None
        self._drag_mode: str | None = None
        self._drag_start_pos = QPointF()
        self._drag_start_crop = self._webcam

        self.setMouseTracking(True)
        self.setMinimumSize(360, 230)

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        self._pixmap = pixmap
        self.update()

    def set_regions(self, webcam: CropRect, content: CropRect, emit: bool = True) -> None:
        self._webcam = webcam.clamped()
        self._content = content.clamped()
        if emit:
            self.regions_changed.emit(self._webcam, self._content)
        self.update()

    def regions(self) -> tuple[CropRect, CropRect]:
        return self._webcam, self._content

    def _image_rect(self) -> QRectF:
        pad = 10.0
        avail_w = max(10.0, self.width() - 2 * pad)
        avail_h = max(10.0, self.height() - 2 * pad)
        if self._pixmap is None or self._pixmap.isNull() or self._pixmap.width() <= 0 or self._pixmap.height() <= 0:
            # 16:9 placeholder canvas
            scale = min(avail_w / 16.0, avail_h / 9.0)
            dw, dh = 16.0 * scale, 9.0 * scale
            return QRectF((self.width() - dw) / 2.0, (self.height() - dh) / 2.0, dw, dh)
        pw, ph = float(self._pixmap.width()), float(self._pixmap.height())
        scale = min(avail_w / pw, avail_h / ph)
        dw, dh = pw * scale, ph * scale
        return QRectF((self.width() - dw) / 2.0, (self.height() - dh) / 2.0, dw, dh)

    @staticmethod
    def _to_px_rect(img_r: QRectF, c: CropRect) -> QRectF:
        return QRectF(
            img_r.left() + c.x * img_r.width(),
            img_r.top() + c.y * img_r.height(),
            c.w * img_r.width(),
            c.h * img_r.height(),
        )

    @staticmethod
    def _handle_points(r: QRectF) -> dict[str, QPointF]:
        cx, cy = r.center().x(), r.center().y()
        return {
            "tl": QPointF(r.left(), r.top()),
            "tr": QPointF(r.right(), r.top()),
            "bl": QPointF(r.left(), r.bottom()),
            "br": QPointF(r.right(), r.bottom()),
            "t": QPointF(cx, r.top()),
            "b": QPointF(cx, r.bottom()),
            "l": QPointF(r.left(), cy),
            "r": QPointF(r.right(), cy),
        }

    def _hit_box(self, pos: QPointF, r: QRectF) -> str | None:
        for key, pt in self._handle_points(r).items():
            if abs(pos.x() - pt.x()) <= self._HANDLE_RADIUS and abs(pos.y() - pt.y()) <= self._HANDLE_RADIUS:
                return key
        edge_tol = 6.0
        if r.top() - edge_tol <= pos.y() <= r.bottom() + edge_tol:
            if abs(pos.x() - r.left()) <= edge_tol:
                return "l"
            if abs(pos.x() - r.right()) <= edge_tol:
                return "r"
        if r.left() - edge_tol <= pos.x() <= r.right() + edge_tol:
            if abs(pos.y() - r.top()) <= edge_tol:
                return "t"
            if abs(pos.y() - r.bottom()) <= edge_tol:
                return "b"
        if r.contains(pos):
            return "move"
        return None

    def _hit_test(self, pos: QPointF) -> tuple[str | None, str | None]:
        img_r = self._image_rect()
        order = [self._active_target, "content" if self._active_target == "webcam" else "webcam"]
        # First pass: check handles/edges on both boxes (so handles are always grabbable even when overlapped)
        for target in order:
            crop = self._webcam if target == "webcam" else self._content
            mode = self._hit_box(pos, self._to_px_rect(img_r, crop))
            if mode and mode != "move":
                return target, mode
        # Second pass: check interior drag
        for target in order:
            crop = self._webcam if target == "webcam" else self._content
            mode = self._hit_box(pos, self._to_px_rect(img_r, crop))
            if mode == "move":
                return target, mode
        return None, None

    @staticmethod
    def _cursor_for_mode(mode: str | None) -> Qt.CursorShape:
        if mode in ("tl", "br"):
            return Qt.CursorShape.SizeFDiagCursor
        if mode in ("tr", "bl"):
            return Qt.CursorShape.SizeBDiagCursor
        if mode in ("l", "r"):
            return Qt.CursorShape.SizeHorCursor
        if mode in ("t", "b"):
            return Qt.CursorShape.SizeVerCursor
        if mode == "move":
            return Qt.CursorShape.SizeAllCursor
        return Qt.CursorShape.ArrowCursor

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            target, mode = self._hit_test(event.position())
            if target and mode:
                self._active_target = target
                self._drag_target = target
                self._drag_mode = mode
                self._drag_start_pos = event.position()
                self._drag_start_crop = self._webcam if target == "webcam" else self._content
                self.setCursor(self._cursor_for_mode(mode))
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if not self._drag_target or not self._drag_mode:
            _, mode = self._hit_test(pos)
            self.setCursor(self._cursor_for_mode(mode))
            return

        img_r = self._image_rect()
        if img_r.width() <= 1 or img_r.height() <= 1:
            return

        dx = (pos.x() - self._drag_start_pos.x()) / img_r.width()
        dy = (pos.y() - self._drag_start_pos.y()) / img_r.height()
        s = self._drag_start_crop
        min_s = self._MIN_NORM_SIZE

        if self._drag_mode == "move":
            nx = max(0.0, min(1.0 - s.w, s.x + dx))
            ny = max(0.0, min(1.0 - s.h, s.y + dy))
            updated = CropRect(nx, ny, s.w, s.h)
        else:
            left, top, right, bottom = s.x, s.y, s.x + s.w, s.y + s.h
            if "l" in self._drag_mode:
                left = max(0.0, min(right - min_s, left + dx))
            if "r" in self._drag_mode:
                right = min(1.0, max(left + min_s, right + dx))
            if "t" in self._drag_mode:
                top = max(0.0, min(bottom - min_s, top + dy))
            if "b" in self._drag_mode:
                bottom = min(1.0, max(top + min_s, bottom + dy))
            updated = CropRect(left, top, right - left, bottom - top).clamped()

        if self._drag_target == "webcam":
            self._webcam = updated
        else:
            self._content = updated
        self.regions_changed.emit(self._webcam, self._content)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_target:
            self._drag_target = None
            self._drag_mode = None
            _, mode = self._hit_test(event.position())
            self.setCursor(self._cursor_for_mode(mode))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _draw_region(self, painter: QPainter, r: QRectF, color: QColor, label: str, active: bool) -> None:
        fill = QColor(color)
        fill.setAlpha(38 if active else 22)
        painter.fillRect(r, fill)

        painter.setPen(QPen(color, 2.4 if active else 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(r)

        # Label badge in top-left corner of region
        badge_font = QFont("Segoe UI", 8, QFont.Weight.Bold)
        painter.setFont(badge_font)
        bw = max(72.0, len(label) * 6.8 + 14.0)
        bh = 20.0
        bx = r.left() + 4.0
        by = r.top() + 4.0
        badge_bg = QColor(color)
        badge_bg.setAlpha(220)
        painter.setBrush(badge_bg)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(bx, by, bw, bh), 4.0, 4.0)
        painter.setPen(QColor("#0F1117"))
        painter.drawText(QRectF(bx, by, bw, bh), Qt.AlignmentFlag.AlignCenter, label)

        # 8 draggable handles
        for key, pt in self._handle_points(r).items():
            sz = 9.5 if len(key) == 2 else 7.5
            hr = QRectF(pt.x() - sz / 2.0, pt.y() - sz / 2.0, sz, sz)
            painter.setBrush(QColor("#F8FAFC"))
            painter.setPen(QPen(color, 1.8))
            painter.drawRoundedRect(hr, 2.0, 2.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        painter.fillRect(self.rect(), QColor("#0E1119"))
        img_r = self._image_rect()

        if self._pixmap is not None and not self._pixmap.isNull():
            painter.drawPixmap(img_r.toRect(), self._pixmap)
        else:
            painter.fillRect(img_r, QColor("#181D2B"))
            painter.setPen(QColor("#64748B"))
            painter.setFont(QFont("Segoe UI", 10))
            painter.drawText(img_r, Qt.AlignmentFlag.AlignCenter, "Vyberte video nebo načtěte náhled z odkazu")

        # Draw inactive box first, active box on top
        draw_order = ["content", "webcam"] if self._active_target == "webcam" else ["webcam", "content"]
        for target in draw_order:
            if target == "webcam":
                self._draw_region(
                    painter,
                    self._to_px_rect(img_r, self._webcam),
                    QColor("#38BDF8"),
                    "📷 Webka",
                    active=(self._active_target == "webcam"),
                )
            else:
                self._draw_region(
                    painter,
                    self._to_px_rect(img_r, self._content),
                    QColor("#34D399"),
                    "🎮 Obsah",
                    active=(self._active_target == "content"),
                )

        painter.end()


class VerticalPreviewWidget(QWidget):
    """Live 9:16 phone-proportion preview of the stacked Webcam + Content + Subtitle placement."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._webcam = CropRect(0.70, 0.03, 0.28, 0.34)
        self._content = CropRect(0.10, 0.04, 0.60, 0.92)
        self._webcam_position = "top"
        self._webcam_ratio = 0.40
        self._subtitles_enabled = True
        self._subtitle_position = "seam"
        self._subtitle_style = "reels"
        self.setFixedWidth(168)
        self.setMinimumHeight(250)

    def set_state(
        self,
        pixmap: QPixmap | None = None,
        webcam: CropRect | None = None,
        content: CropRect | None = None,
        webcam_position: str | None = None,
        webcam_ratio: float | None = None,
        subtitles_enabled: bool | None = None,
        subtitle_position: str | None = None,
        subtitle_style: str | None = None,
    ) -> None:
        if pixmap is not None:
            self._pixmap = pixmap
        if webcam is not None:
            self._webcam = webcam.clamped()
        if content is not None:
            self._content = content.clamped()
        if webcam_position is not None:
            self._webcam_position = webcam_position
        if webcam_ratio is not None:
            self._webcam_ratio = webcam_ratio
        if subtitles_enabled is not None:
            self._subtitles_enabled = subtitles_enabled
        if subtitle_position is not None:
            self._subtitle_position = subtitle_position
        if subtitle_style is not None:
            self._subtitle_style = subtitle_style
        self.update()

    def clear_pixmap(self) -> None:
        self._pixmap = None
        self.update()

    def _draw_cropped_fill(self, painter: QPainter, dst: QRectF, crop: CropRect, fallback_label: str, color: QColor) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            fill = QColor(color)
            fill.setAlpha(40)
            painter.fillRect(dst, fill)
            painter.setPen(color)
            painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            painter.drawText(dst, Qt.AlignmentFlag.AlignCenter, fallback_label)
            return

        pw, ph = self._pixmap.width(), self._pixmap.height()
        src = QRectF(crop.x * pw, crop.y * ph, max(1.0, crop.w * pw), max(1.0, crop.h * ph))
        # Center-crop src to match dst aspect ratio (mirrors FFmpeg increase+crop)
        dst_aspect = dst.width() / max(1.0, dst.height())
        src_aspect = src.width() / max(1.0, src.height())
        if src_aspect > dst_aspect:
            new_w = src.height() * dst_aspect
            src = QRectF(src.center().x() - new_w / 2.0, src.top(), new_w, src.height())
        else:
            new_h = src.width() / dst_aspect
            src = QRectF(src.left(), src.center().y() - new_h / 2.0, src.width(), new_h)

        painter.drawPixmap(dst, self._pixmap, src)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        pad = 6.0
        avail_w = max(20.0, self.width() - 2 * pad)
        avail_h = max(20.0, self.height() - 2 * pad)
        scale = min(avail_w / 9.0, avail_h / 16.0)
        dw, dh = 9.0 * scale, 16.0 * scale
        phone = QRectF((self.width() - dw) / 2.0, (self.height() - dh) / 2.0, dw, dh)

        painter.fillRect(phone, QColor("#0B0D14"))

        cam_h = dh * max(0.25, min(0.60, self._webcam_ratio))
        main_h = dh - cam_h

        if self._webcam_position == "top":
            cam_rect = QRectF(phone.left(), phone.top(), dw, cam_h)
            main_rect = QRectF(phone.left(), phone.top() + cam_h, dw, main_h)
            seam_y = phone.top() + cam_h
        else:
            main_rect = QRectF(phone.left(), phone.top(), dw, main_h)
            cam_rect = QRectF(phone.left(), phone.top() + main_h, dw, cam_h)
            seam_y = phone.top() + main_h

        self._draw_cropped_fill(painter, cam_rect, self._webcam, "📷 WEBKA", QColor("#38BDF8"))
        self._draw_cropped_fill(painter, main_rect, self._content, "🎮 OBSAH", QColor("#34D399"))

        # Subtle seam line
        painter.setPen(QPen(QColor(255, 255, 255, 90), 1.0))
        painter.drawLine(QPointF(phone.left(), seam_y), QPointF(phone.right(), seam_y))

        # Live subtitle preview indicator
        if self._subtitles_enabled:
            if self._subtitle_position == "top":
                sub_y = phone.top() + dh * 0.08
            elif self._subtitle_position == "bottom":
                sub_y = phone.bottom() - dh * 0.14
            else:
                sub_y = seam_y - 9.0

            sub_rect = QRectF(phone.left() + 6, sub_y, dw - 12, 22)
            if self._subtitle_style == "box":
                painter.setBrush(QColor(0, 0, 0, 170))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(sub_rect, 4, 4)

            painter.setFont(QFont("Arial", 8, QFont.Weight.Bold))
            # Shadow/outline
            painter.setPen(QColor("#000000"))
            painter.drawText(sub_rect.translated(1, 1), Qt.AlignmentFlag.AlignCenter, "Ukázka TITULKŮ")
            painter.setPen(QColor("#FACC15") if self._subtitle_style == "reels" else QColor("#FFFFFF"))
            painter.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, "Ukázka TITULKŮ")

        # Phone outer frame
        painter.setPen(QPen(QColor("#334155"), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(phone, 10, 10)
        painter.end()
