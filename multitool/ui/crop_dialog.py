"""Interactive visual video crop dialog with draggable corner and edge handles."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from multitool.utils.crop_utils import CropRect


class ImageCropWidget(QWidget):
    """Canvas displaying a video preview frame with a draggable 8-handle crop box."""

    crop_changed = Signal(object)  # emits CropRect

    _HANDLE_RADIUS = 13.0
    _MIN_NORM_SIZE = 0.06

    def __init__(
        self,
        pixmap: QPixmap,
        initial_crop: CropRect | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pixmap = pixmap
        self._crop: CropRect = (initial_crop or CropRect()).clamped()
        self._aspect_ratio: float | None = None  # width / height in pixels, or None for freeform
        self._drag_mode: str | None = None       # "tl","tr","bl","br","t","b","l","r","move"
        self._drag_start_pos = QPointF()
        self._drag_start_crop = self._crop

        self.setMouseTracking(True)
        self.setMinimumSize(420, 260)

    def crop_rect(self) -> CropRect:
        return self._crop

    def set_crop_rect(self, crop: CropRect) -> None:
        self._crop = crop.clamped()
        self.crop_changed.emit(self._crop)
        self.update()

    def reset_crop(self) -> None:
        self._aspect_ratio = None
        self.set_crop_rect(CropRect(0.0, 0.0, 1.0, 1.0))

    def set_aspect_ratio(self, ratio: float | None) -> None:
        """Apply an aspect ratio preset (e.g. 16/9, 9/16, 1.0, or None for freeform)."""
        self._aspect_ratio = ratio
        if ratio is None or self._pixmap.isNull() or self._pixmap.height() <= 0:
            self.update()
            return

        img_aspect = self._pixmap.width() / float(self._pixmap.height())
        # Target normalized w/h ratio = ratio / img_aspect
        norm_ratio = ratio / img_aspect
        if norm_ratio >= 1.0:
            w = 1.0
            h = min(1.0, 1.0 / norm_ratio)
        else:
            h = 1.0
            w = min(1.0, norm_ratio)
        x = (1.0 - w) / 2.0
        y = (1.0 - h) / 2.0
        self.set_crop_rect(CropRect(x, y, w, h))

    def _image_rect(self) -> QRectF:
        """Compute the centered destination rect of the preview pixmap inside this widget."""
        if self._pixmap.isNull() or self._pixmap.width() <= 0 or self._pixmap.height() <= 0:
            return QRectF(12, 12, max(10, self.width() - 24), max(10, self.height() - 24))
        pad = 14.0
        avail_w = max(10.0, self.width() - 2 * pad)
        avail_h = max(10.0, self.height() - 2 * pad)
        pw = float(self._pixmap.width())
        ph = float(self._pixmap.height())
        scale = min(avail_w / pw, avail_h / ph)
        dw = pw * scale
        dh = ph * scale
        dx = (self.width() - dw) / 2.0
        dy = (self.height() - dh) / 2.0
        return QRectF(dx, dy, dw, dh)

    def _crop_pixel_rect(self, img_rect: QRectF) -> QRectF:
        c = self._crop
        return QRectF(
            img_rect.left() + c.x * img_rect.width(),
            img_rect.top() + c.y * img_rect.height(),
            c.w * img_rect.width(),
            c.h * img_rect.height(),
        )

    def _handle_points(self, r: QRectF) -> dict[str, QPointF]:
        cx = r.center().x()
        cy = r.center().y()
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

    def _hit_test(self, pos: QPointF) -> str | None:
        img_r = self._image_rect()
        crop_r = self._crop_pixel_rect(img_r)
        # Check corners first, then edge midpoints
        for key, pt in self._handle_points(crop_r).items():
            if abs(pos.x() - pt.x()) <= self._HANDLE_RADIUS and abs(pos.y() - pt.y()) <= self._HANDLE_RADIUS:
                return key
        # Check edges themselves for easy grabbing along the whole border
        edge_tol = 7.0
        if crop_r.top() - edge_tol <= pos.y() <= crop_r.bottom() + edge_tol:
            if abs(pos.x() - crop_r.left()) <= edge_tol:
                return "l"
            if abs(pos.x() - crop_r.right()) <= edge_tol:
                return "r"
        if crop_r.left() - edge_tol <= pos.x() <= crop_r.right() + edge_tol:
            if abs(pos.y() - crop_r.top()) <= edge_tol:
                return "t"
            if abs(pos.y() - crop_r.bottom()) <= edge_tol:
                return "b"
        if crop_r.contains(pos):
            return "move"
        return None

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
            pos = event.position()
            mode = self._hit_test(pos)
            if mode:
                self._drag_mode = mode
                self._drag_start_pos = pos
                self._drag_start_crop = self._crop
                self.setCursor(self._cursor_for_mode(mode))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if not self._drag_mode:
            self.setCursor(self._cursor_for_mode(self._hit_test(pos)))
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
            self.set_crop_rect(CropRect(nx, ny, s.w, s.h))
            return

        left = s.x
        top = s.y
        right = s.x + s.w
        bottom = s.y + s.h

        if "l" in self._drag_mode:
            left = max(0.0, min(right - min_s, left + dx))
        if "r" in self._drag_mode:
            right = min(1.0, max(left + min_s, right + dx))
        if "t" in self._drag_mode:
            top = max(0.0, min(bottom - min_s, top + dy))
        if "b" in self._drag_mode:
            bottom = min(1.0, max(top + min_s, bottom + dy))

        w = right - left
        h = bottom - top

        # Enforce locked aspect ratio if active
        if self._aspect_ratio and self._pixmap.height() > 0:
            img_aspect = self._pixmap.width() / float(self._pixmap.height())
            norm_ratio = self._aspect_ratio / img_aspect
            if self._drag_mode in ("l", "r"):
                target_h = w / norm_ratio
                cy = (top + bottom) / 2.0
                top = max(0.0, cy - target_h / 2.0)
                bottom = min(1.0, top + target_h)
                top = max(0.0, bottom - target_h)
                h = bottom - top
                w = h * norm_ratio
                if "l" in self._drag_mode:
                    left = max(0.0, right - w)
                else:
                    right = min(1.0, left + w)
            else:
                target_w = h * norm_ratio
                if "l" in self._drag_mode:
                    left = max(0.0, right - target_w)
                    w = right - left
                    h = w / norm_ratio
                    if "t" in self._drag_mode:
                        top = max(0.0, bottom - h)
                    else:
                        bottom = min(1.0, top + h)
                else:
                    right = min(1.0, left + target_w)
                    w = right - left
                    h = w / norm_ratio
                    if "t" in self._drag_mode:
                        top = max(0.0, bottom - h)
                    else:
                        bottom = min(1.0, top + h)

        self.set_crop_rect(CropRect(left, top, right - left, bottom - top))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_mode:
            self._drag_mode = None
            self.setCursor(self._cursor_for_mode(self._hit_test(event.position())))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Dark canvas background
        painter.fillRect(self.rect(), QColor("#0E1119"))

        img_r = self._image_rect()
        if not self._pixmap.isNull():
            painter.drawPixmap(img_r.toRect(), self._pixmap)

        crop_r = self._crop_pixel_rect(img_r)

        # Darken the cropped-out regions around the selection
        shade = QColor(0, 0, 0, 165)
        painter.fillRect(QRectF(img_r.left(), img_r.top(), img_r.width(), max(0.0, crop_r.top() - img_r.top())), shade)
        painter.fillRect(QRectF(img_r.left(), crop_r.bottom(), img_r.width(), max(0.0, img_r.bottom() - crop_r.bottom())), shade)
        painter.fillRect(QRectF(img_r.left(), crop_r.top(), max(0.0, crop_r.left() - img_r.left()), crop_r.height()), shade)
        painter.fillRect(QRectF(crop_r.right(), crop_r.top(), max(0.0, img_r.right() - crop_r.right()), crop_r.height()), shade)

        # Rule-of-thirds subtle grid inside crop selection
        grid_pen = QPen(QColor(255, 255, 255, 75), 1.0, Qt.PenStyle.DashLine)
        painter.setPen(grid_pen)
        for frac in (1.0 / 3.0, 2.0 / 3.0):
            gx = crop_r.left() + crop_r.width() * frac
            gy = crop_r.top() + crop_r.height() * frac
            painter.drawLine(QPointF(gx, crop_r.top()), QPointF(gx, crop_r.bottom()))
            painter.drawLine(QPointF(crop_r.left(), gy), QPointF(crop_r.right(), gy))

        # Bright cyan border around selected area
        painter.setPen(QPen(QColor("#38BDF8"), 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(crop_r)

        # 8 crisp draggable handles (4 corners + 4 edges)
        for key, pt in self._handle_points(crop_r).items():
            is_corner = len(key) == 2
            hw = 11.0 if is_corner else 9.0
            hh = 11.0 if is_corner else 9.0
            hr = QRectF(pt.x() - hw / 2.0, pt.y() - hh / 2.0, hw, hh)
            painter.setBrush(QColor("#F8FAFC"))
            painter.setPen(QPen(QColor("#0284C7"), 2.0))
            painter.drawRoundedRect(hr, 2.5, 2.5)

        painter.end()


class VideoCropDialog(QDialog):
    """Modal dialog for visually cropping a video/GIF preview frame."""

    def __init__(
        self,
        pixmap: QPixmap,
        initial_crop: CropRect | None = None,
        video_size: tuple[int, int] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("✂️ Oříznout obraz videa")
        self.resize(780, 560)
        self._video_size = video_size
        self._result_crop: CropRect | None = initial_crop
        self._preset_buttons: list[tuple[QPushButton, float | None]] = []
        self._setup_ui(pixmap, initial_crop)

    def _setup_ui(self, pixmap: QPixmap, initial_crop: CropRect | None) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hint = QLabel("Táhněte za bílé úchyty na rozích nebo okrajích pro výběr oblasti obrazu, kterou chcete zachovat:")
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # Aspect ratio preset bar
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        lbl_p = QLabel("Poměr stran:")
        lbl_p.setObjectName("MutedLabel")
        preset_row.addWidget(lbl_p)

        presets: list[tuple[str, float | None]] = [
            ("Volný", None),
            ("16:9", 16.0 / 9.0),
            ("9:16 (Shorts)", 9.0 / 16.0),
            ("1:1 (Čtverec)", 1.0),
            ("4:3", 4.0 / 3.0),
            ("4:5 (IG)", 4.0 / 5.0),
        ]
        for label, ratio in presets:
            btn = QPushButton(label)
            btn.setObjectName("SegmentButton")
            btn.setStyleSheet("padding: 5px 10px;")
            btn.clicked.connect(lambda _c=False, r=ratio, b=btn: self._select_preset(r, b))
            self._preset_buttons.append((btn, ratio))
            preset_row.addWidget(btn)
        preset_row.addStretch()
        layout.addLayout(preset_row)

        self.crop_widget = ImageCropWidget(pixmap, initial_crop=initial_crop, parent=self)
        self.crop_widget.crop_changed.connect(self._update_info_label)
        layout.addWidget(self.crop_widget, 1)

        self.info_label = QLabel("")
        self.info_label.setObjectName("MutedLabel")
        layout.addWidget(self.info_label)

        btn_row = QHBoxLayout()
        btn_reset = QPushButton("🔄 Celý obraz (reset)")
        btn_reset.clicked.connect(self._on_reset)
        btn_cancel = QPushButton("Zrušit")
        btn_cancel.clicked.connect(self.reject)
        btn_apply = QPushButton("✂️ Použít ořez")
        btn_apply.setObjectName("PrimaryButton")
        btn_apply.clicked.connect(self._on_apply)

        btn_row.addWidget(btn_reset)
        btn_row.addStretch()
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_apply)
        layout.addLayout(btn_row)

        self._highlight_preset(self._preset_buttons[0][0])
        self._update_info_label(self.crop_widget.crop_rect())

    def _highlight_preset(self, active_btn: QPushButton) -> None:
        for btn, _ in self._preset_buttons:
            btn.setProperty("selected", "true" if btn is active_btn else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _select_preset(self, ratio: float | None, btn: QPushButton) -> None:
        self._highlight_preset(btn)
        self.crop_widget.set_aspect_ratio(ratio)

    def _update_info_label(self, crop: CropRect) -> None:
        if crop.is_full():
            self.info_label.setText("Vybrán celý obraz (bez ořezu).")
            return
        extra = ""
        if self._video_size and self._video_size[0] > 0 and self._video_size[1] > 0:
            pw = max(2, int(self._video_size[0] * crop.w) // 2 * 2)
            ph = max(2, int(self._video_size[1] * crop.h) // 2 * 2)
            extra = f"  •  cca {pw} × {ph} px"
        self.info_label.setText(f"✂️ Vybraná oblast: {crop.summary_text()}{extra}")

    def _on_reset(self) -> None:
        self._highlight_preset(self._preset_buttons[0][0])
        self.crop_widget.reset_crop()

    def _on_apply(self) -> None:
        c = self.crop_widget.crop_rect()
        self._result_crop = None if c.is_full() else c
        self.accept()

    def get_crop(self) -> CropRect | None:
        """Return selected CropRect, or None if full frame (no crop)."""
        return self._result_crop
