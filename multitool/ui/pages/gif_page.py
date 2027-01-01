"""GIF Studio page: Local Video -> GIF and Social Link (Twitter/IG/TikTok/YT) -> GIF/Video/Format."""

from __future__ import annotations

from pathlib import Path

import requests
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from multitool.config import AppConfig
from multitool.core.downloader import RemoteMediaInfo, detect_platform, fetch_media_info
from multitool.core.gif_maker import (
    GIF_QUALITY_PRESETS,
    URL_GIF_OUTPUT_FORMATS,
    GifSettings,
    process_url_to_gif_or_format,
    video_to_gif,
)
from multitool.ui.crop_dialog import VideoCropDialog
from multitool.ui.widgets import Card, DropZone, SimpleWorkerThread, WorkerThread
from multitool.utils.crop_utils import CropRect, extract_video_frame_bytes
from multitool.utils.ffmpeg_helper import MediaInfo, probe_media
from multitool.utils.file_utils import (
    format_duration,
    format_size,
    open_in_file_explorer,
    parse_time_to_seconds,
)


def _probe_local_with_frame(path: Path, custom_ffmpeg_path: str) -> tuple[MediaInfo, bytes | None]:
    info = probe_media(path, custom_ffmpeg_path)
    at_sec = min(1.0, (info.duration or 0.0) * 0.25) if info.duration else 0.0
    frame = extract_video_frame_bytes(path, at_sec=at_sec, custom_ffmpeg_path=custom_ffmpeg_path)
    return info, frame


def _fetch_url_info_and_thumb(url: str, cookies_browser: str) -> tuple[RemoteMediaInfo, bytes | None]:
    info = fetch_media_info(url, cookies_browser=cookies_browser)
    thumb: bytes | None = None
    if info.thumbnail_url:
        try:
            r = requests.get(info.thumbnail_url, timeout=10)
            if r.status_code == 200:
                thumb = r.content
        except Exception:
            pass
    return info, thumb


class GifPage(QWidget):
    """GIF Studio supporting both local video files and social media links."""

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._source_mode = "local"  # "local" or "url"
        self._local_file: Path | None = None
        self._local_media_info: MediaInfo | None = None
        self._local_pixmap: QPixmap | None = None
        self._url_info: RemoteMediaInfo | None = None
        self._url_pixmap: QPixmap | None = None
        self._crop_rect: CropRect | None = None
        self._worker: WorkerThread | None = None
        self._inspect_worker: SimpleWorkerThread | None = None
        self._last_output: Path | None = None
        self._is_narrow: bool | None = None
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(50)
        self._resize_timer.timeout.connect(self._apply_responsive_layout)
        self._setup_ui()

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(15)

        title = QLabel("GIF Studio")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Vytvořte kvalitní GIF z lokálního videa, nebo vložte odkaz (Twitter/X, Instagram, TikTok…) "
            "a stáhněte ho jako GIF, video či jiný formát."
        )
        subtitle.setWordWrap(True)
        subtitle.setObjectName("PageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # Source mode toggle buttons (responsive grid: 2 cols wide, 1 col narrow)
        self.mode_grid = QGridLayout()
        self.mode_grid.setSpacing(10)
        self.btn_mode_local = QPushButton("🎞️ Z lokálního videa")
        self.btn_mode_local.setObjectName("SegmentButton")
        self.btn_mode_local.clicked.connect(lambda: self._switch_source_mode("local"))

        self.btn_mode_url = QPushButton("🔗 Z odkazu (Twitter / IG / TikTok / YT)")
        self.btn_mode_url.setObjectName("SegmentButton")
        self.btn_mode_url.clicked.connect(lambda: self._switch_source_mode("url"))
        root.addLayout(self.mode_grid)

        # Stacked input panel (Local vs URL)
        self.input_stack = QStackedWidget()

        # --- Page 0: Local Video ---
        local_panel = QWidget()
        local_layout = QVBoxLayout(local_panel)
        local_layout.setContentsMargins(0, 0, 0, 0)
        local_layout.setSpacing(10)

        self.drop_zone = DropZone(
            title="Přetáhněte video sem nebo klikněte pro výběr",
            subtitle="MP4, MOV, MKV, WEBM, AVI, GIF…",
            file_filter="Videa a GIFy (*.mp4 *.mkv *.webm *.mov *.avi *.flv *.wmv *.m4v *.gif);;Všechny soubory (*.*)",
            allow_multiple=False,
        )
        self.drop_zone.files_selected.connect(self._on_local_file_selected)
        local_layout.addWidget(self.drop_zone)

        self.local_info_label = QLabel("Zatím není vybráno žádné video.")
        self.local_info_label.setWordWrap(True)
        self.local_info_label.setObjectName("MutedLabel")
        local_layout.addWidget(self.local_info_label)
        self.input_stack.addWidget(local_panel)

        # --- Page 1: URL Mode ---
        url_card = Card()
        url_layout = QVBoxLayout(url_card)
        url_layout.setContentsMargins(16, 14, 16, 14)
        url_layout.setSpacing(12)

        self.url_grid = QGridLayout()
        self.url_grid.setSpacing(8)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Vložte odkaz z Twitteru/X (i tweet s GIFem), Instagramu, TikToku, YouTube nebo .gif…")
        self.url_input.returnPressed.connect(self._inspect_url)

        self.btn_paste_url = QPushButton("📋 Vložit")
        self.btn_paste_url.clicked.connect(self._paste_url)
        self.btn_inspect_url = QPushButton("🔍 Zjistit obsah")
        self.btn_inspect_url.clicked.connect(self._inspect_url)

        self.url_btn_bar = QWidget()
        self.url_btn_bar.setStyleSheet("background: transparent;")
        ub_layout = QHBoxLayout(self.url_btn_bar)
        ub_layout.setContentsMargins(0, 0, 0, 0)
        ub_layout.setSpacing(8)
        ub_layout.addWidget(self.btn_paste_url)
        ub_layout.addWidget(self.btn_inspect_url)
        url_layout.addLayout(self.url_grid)

        # Detected link metadata row
        detect_row = QHBoxLayout()
        self.url_platform_badge = QLabel("")
        self.url_platform_badge.setObjectName("PlatformBadge")
        self.url_platform_badge.setVisible(False)

        self.url_gif_badge = QLabel("✨ Detekován GIF / krátký klip")
        self.url_gif_badge.setObjectName("GifHintBadge")
        self.url_gif_badge.setVisible(False)

        self.url_title_lbl = QLabel("Vložte odkaz — můžete ho stáhnout jako GIF, video (MP4/WEBM/MOV…) nebo zvuk.")
        self.url_title_lbl.setObjectName("MutedLabel")
        self.url_title_lbl.setWordWrap(True)

        detect_row.addWidget(self.url_platform_badge)
        detect_row.addWidget(self.url_gif_badge)
        detect_row.addWidget(self.url_title_lbl, 1)
        url_layout.addLayout(detect_row)

        # Output format selector for URL mode
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(12)
        fmt_lbl = QLabel("Stáhnout / převést jako:")
        fmt_lbl.setObjectName("SectionLabel")
        self.url_format_combo = QComboBox()
        for val, label in URL_GIF_OUTPUT_FORMATS:
            self.url_format_combo.addItem(label, val)
        self.url_format_combo.currentIndexChanged.connect(self._on_url_format_changed)
        fmt_row.addWidget(fmt_lbl)
        fmt_row.addWidget(self.url_format_combo, 1)
        url_layout.addLayout(fmt_row)

        self.input_stack.addWidget(url_card)
        root.addWidget(self.input_stack)

        # --- Visual Preview & Crop Bar (shown when local video or URL preview is loaded) ---
        self.crop_card = Card()
        self.crop_card.setVisible(False)
        cc_row = QHBoxLayout(self.crop_card)
        cc_row.setContentsMargins(14, 10, 14, 10)
        cc_row.setSpacing(12)

        self.crop_thumb_lbl = QLabel("🎞️")
        self.crop_thumb_lbl.setFixedSize(112, 64)
        self.crop_thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.crop_thumb_lbl.setStyleSheet("background-color: #11151E; border-radius: 8px; border: 1px solid #262E42;")

        cc_info = QVBoxLayout()
        cc_info.setSpacing(4)
        cc_title = QLabel("✂️ Ořez obrazu (volitelné)")
        cc_title.setObjectName("SectionLabel")
        self.crop_status_lbl = QLabel("Celý obraz (bez ořezu). Klikněte na Oříznout obraz pro výběr výřezu.")
        self.crop_status_lbl.setObjectName("MutedLabel")
        self.crop_status_lbl.setWordWrap(True)
        cc_info.addWidget(cc_title)
        cc_info.addWidget(self.crop_status_lbl)

        self.btn_gif_crop = QPushButton("✂️ Oříznout obraz")
        self.btn_gif_crop.setToolTip("Vizuálně vybrat část obrazu videa pomocí úchytů")
        self.btn_gif_crop.clicked.connect(self._open_crop_dialog)

        self.btn_gif_clear_crop = QPushButton("✖")
        self.btn_gif_clear_crop.setFixedWidth(32)
        self.btn_gif_clear_crop.setStyleSheet("padding: 5px 0px;")
        self.btn_gif_clear_crop.setToolTip("Zrušit ořez (vrátit celý obraz)")
        self.btn_gif_clear_crop.setVisible(False)
        self.btn_gif_clear_crop.clicked.connect(self._clear_crop)

        cc_row.addWidget(self.crop_thumb_lbl)
        cc_row.addLayout(cc_info, 1)
        cc_row.addWidget(self.btn_gif_crop)
        cc_row.addWidget(self.btn_gif_clear_crop)
        root.addWidget(self.crop_card)

        # --- GIF Settings Menu Card ---
        self.gif_menu_card = Card()
        gif_layout = QVBoxLayout(self.gif_menu_card)
        gif_layout.setContentsMargins(16, 14, 16, 14)
        gif_layout.setSpacing(12)

        menu_title = QLabel("⚙️ Nastavení GIFu")
        menu_title.setObjectName("SectionLabel")
        gif_layout.addWidget(menu_title)

        self.settings_grid = QGridLayout()
        self.settings_grid.setHorizontalSpacing(14)
        self.settings_grid.setVerticalSpacing(10)

        # Start / End trim
        self.lbl_start = QLabel("Začátek (od):")
        self.lbl_start.setObjectName("MutedLabel")
        self.start_input = QLineEdit()
        self.start_input.setPlaceholderText("00:00 (od začátku)")

        self.lbl_end = QLabel("Konec (do):")
        self.lbl_end.setObjectName("MutedLabel")
        self.end_input = QLineEdit()
        self.end_input.setPlaceholderText("prázdné = do konce (např. 00:08)")

        # FPS
        self.lbl_fps = QLabel("Snímková frekvence (FPS):")
        self.lbl_fps.setObjectName("MutedLabel")
        self.fps_combo = QComboBox()
        for fps_val, fps_label in [
            (5, "5 fps (velmi malý)"),
            (10, "10 fps (úsporný)"),
            (12, "12 fps"),
            (15, "★ 15 fps (doporučeno)"),
            (20, "20 fps (plynulý)"),
            (24, "24 fps (filmový)"),
            (30, "30 fps (velmi plynulý)"),
        ]:
            self.fps_combo.addItem(fps_label, fps_val)
        self.fps_combo.setCurrentIndex(3)  # ★ 15 fps (doporučeno)

        # Width
        self.lbl_width = QLabel("Šířka (rozlišení):")
        self.lbl_width.setObjectName("MutedLabel")
        self.width_combo = QComboBox()
        self.width_combo.addItem("Původní velikost", 0)
        self.width_combo.addItem("320 px (velmi malý)", 320)
        self.width_combo.addItem("★ 480 px (doporučeno)", 480)
        self.width_combo.addItem("640 px (střední)", 640)
        self.width_combo.addItem("720 px (HD)", 720)
        self.width_combo.addItem("1080 px (Full HD)", 1080)
        self.width_combo.setCurrentIndex(2)  # ★ 480 px (doporučeno)

        # Quality preset
        self.lbl_qual = QLabel("Kvalita barev / komprese:")
        self.lbl_qual.setObjectName("MutedLabel")
        self.quality_combo = QComboBox()
        for key, (label, _, _) in GIF_QUALITY_PRESETS.items():
            self.quality_combo.addItem(label, key)

        # Speed
        self.lbl_speed = QLabel("Rychlost přehrávání:")
        self.lbl_speed.setObjectName("MutedLabel")
        self.speed_combo = QComboBox()
        for sp, label in [
            (0.5, "0.5× (zpomalené)"),
            (0.75, "0.75×"),
            (1.0, "★ 1.0× normální (doporučeno)"),
            (1.25, "1.25×"),
            (1.5, "1.5× (rychlejší)"),
            (2.0, "2.0× (2× rychlejší)"),
        ]:
            self.speed_combo.addItem(label, sp)
        self.speed_combo.setCurrentIndex(2)

        # Loop
        self.lbl_loop = QLabel("Opakování smyčky:")
        self.lbl_loop.setObjectName("MutedLabel")
        self.loop_combo = QComboBox()
        self.loop_combo.addItem("★ Nekonečná smyčka (doporučeno)", 0)
        self.loop_combo.addItem("Přehrát pouze 1×", -1)
        self.loop_combo.addItem("Opakovat 3×", 3)

        # Effects
        self.reverse_check = QCheckBox("Přehrát pozpátku (Reverse)")
        self.boomerang_check = QCheckBox("Boomerang efekt (tam a zpět)")
        self.boomerang_check.toggled.connect(lambda checked: self.reverse_check.setEnabled(not checked))

        gif_layout.addLayout(self.settings_grid)
        root.addWidget(self.gif_menu_card)

        # --- Progress & Actions ---
        act_card = Card()
        act_layout = QVBoxLayout(act_card)
        act_layout.setContentsMargins(16, 14, 16, 14)
        act_layout.setSpacing(10)

        self.status_label = QLabel("Připraveno k vytvoření GIFu.")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("MutedLabel")

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        btn_row = QHBoxLayout()
        self.btn_run = QPushButton("✨ Vytvořit GIF")
        self.btn_run.setObjectName("PrimaryButton")
        self.btn_run.clicked.connect(self._start_process)

        self.btn_cancel = QPushButton("Zrušit")
        self.btn_cancel.setObjectName("DangerButton")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_process)

        self.btn_open_out = QPushButton("📁 Otevřít výsledný soubor")
        self.btn_open_out.setVisible(False)
        self.btn_open_out.clicked.connect(self._open_last_output)

        btn_row.addWidget(self.btn_run)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_open_out)

        act_layout.addWidget(self.status_label)
        act_layout.addWidget(self.progress_bar)
        act_layout.addLayout(btn_row)
        root.addWidget(act_card)
        root.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll)

        self._switch_source_mode("local")
        self._apply_responsive_layout()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._resize_timer.start()

    def _apply_responsive_layout(self) -> None:
        narrow = self.width() < 740
        if self._is_narrow is narrow:
            return
        self._is_narrow = narrow

        # Reflow source mode buttons
        for w in (self.btn_mode_local, self.btn_mode_url):
            self.mode_grid.removeWidget(w)
        if narrow:
            self.mode_grid.addWidget(self.btn_mode_local, 0, 0)
            self.mode_grid.addWidget(self.btn_mode_url, 1, 0)
            self.mode_grid.setColumnStretch(0, 1)
            self.mode_grid.setColumnStretch(1, 0)
        else:
            self.mode_grid.addWidget(self.btn_mode_local, 0, 0)
            self.mode_grid.addWidget(self.btn_mode_url, 0, 1)
            self.mode_grid.setColumnStretch(0, 0)
            self.mode_grid.setColumnStretch(1, 0)
            self.mode_grid.setColumnStretch(2, 1)

        # Reflow URL input + buttons
        self.url_grid.removeWidget(self.url_input)
        self.url_grid.removeWidget(self.url_btn_bar)
        if narrow:
            self.url_grid.addWidget(self.url_input, 0, 0)
            self.url_grid.addWidget(self.url_btn_bar, 1, 0)
            self.url_grid.setColumnStretch(0, 1)
            self.url_grid.setColumnStretch(1, 0)
        else:
            self.url_grid.addWidget(self.url_input, 0, 0)
            self.url_grid.addWidget(self.url_btn_bar, 0, 1)
            self.url_grid.setColumnStretch(0, 1)
            self.url_grid.setColumnStretch(1, 0)

        # Reflow GIF Settings grid (4x4 wide -> 1-column stack narrow)
        pairs = [
            (self.lbl_start, self.start_input),
            (self.lbl_end, self.end_input),
            (self.lbl_fps, self.fps_combo),
            (self.lbl_width, self.width_combo),
            (self.lbl_qual, self.quality_combo),
            (self.lbl_speed, self.speed_combo),
            (self.lbl_loop, self.loop_combo),
        ]
        for lbl, field in pairs:
            self.settings_grid.removeWidget(lbl)
            self.settings_grid.removeWidget(field)
        self.settings_grid.removeWidget(self.reverse_check)
        self.settings_grid.removeWidget(self.boomerang_check)

        if narrow:
            row = 0
            for lbl, field in pairs:
                self.settings_grid.addWidget(lbl, row, 0)
                self.settings_grid.addWidget(field, row + 1, 0)
                row += 2
            self.settings_grid.addWidget(self.reverse_check, row, 0)
            self.settings_grid.addWidget(self.boomerang_check, row + 1, 0)
            self.settings_grid.setColumnStretch(0, 1)
            for col in (1, 2, 3):
                self.settings_grid.setColumnStretch(col, 0)
        else:
            self.settings_grid.addWidget(self.lbl_start, 0, 0)
            self.settings_grid.addWidget(self.start_input, 0, 1)
            self.settings_grid.addWidget(self.lbl_end, 0, 2)
            self.settings_grid.addWidget(self.end_input, 0, 3)

            self.settings_grid.addWidget(self.lbl_fps, 1, 0)
            self.settings_grid.addWidget(self.fps_combo, 1, 1)
            self.settings_grid.addWidget(self.lbl_width, 1, 2)
            self.settings_grid.addWidget(self.width_combo, 1, 3)

            self.settings_grid.addWidget(self.lbl_qual, 2, 0)
            self.settings_grid.addWidget(self.quality_combo, 2, 1)
            self.settings_grid.addWidget(self.lbl_speed, 2, 2)
            self.settings_grid.addWidget(self.speed_combo, 2, 3)

            self.settings_grid.addWidget(self.lbl_loop, 3, 0)
            self.settings_grid.addWidget(self.loop_combo, 3, 1)
            self.settings_grid.addWidget(self.reverse_check, 3, 2)
            self.settings_grid.addWidget(self.boomerang_check, 3, 3)

            self.settings_grid.setColumnStretch(0, 0)
            self.settings_grid.setColumnStretch(1, 1)
            self.settings_grid.setColumnStretch(2, 0)
            self.settings_grid.setColumnStretch(3, 1)

    def _switch_source_mode(self, mode: str) -> None:
        self._source_mode = mode
        is_local = mode == "local"
        self.input_stack.setCurrentIndex(0 if is_local else 1)

        for btn, selected in ((self.btn_mode_local, is_local), (self.btn_mode_url, not is_local)):
            btn.setProperty("selected", "true" if selected else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self._on_url_format_changed()

    def _on_url_format_changed(self) -> None:
        if self._source_mode == "local":
            self.gif_menu_card.setVisible(True)
            self.btn_run.setText("✨ Vytvořit GIF")
        else:
            fmt = str(self.url_format_combo.currentData() or "gif")
            is_gif = fmt == "gif"
            self.gif_menu_card.setVisible(is_gif)
            self.btn_run.setText("✨ Stáhnout a vytvořit GIF" if is_gif else f"⬇️ Stáhnout jako {fmt.upper()}")
        self._refresh_crop_ui()

    def _active_preview_pixmap(self) -> QPixmap | None:
        return self._local_pixmap if self._source_mode == "local" else self._url_pixmap

    def _refresh_crop_ui(self) -> None:
        pix = self._active_preview_pixmap()
        fmt = str(self.url_format_combo.currentData() or "gif")
        is_audio_url = self._source_mode == "url" and fmt == "mp3"
        show_card = pix is not None and not pix.isNull() and not is_audio_url
        self.crop_card.setVisible(show_card)
        if not show_card:
            return

        scaled = pix.scaled(
            self.crop_thumb_lbl.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.crop_thumb_lbl.setPixmap(scaled)

        has_crop = self._crop_rect is not None and not self._crop_rect.is_full()
        self.btn_gif_clear_crop.setVisible(has_crop)
        if has_crop and self._crop_rect is not None:
            self.crop_status_lbl.setText(f"Aktivní výřez obrazu: {self._crop_rect.summary_text()}")
            self.btn_gif_crop.setText("✂️ Upravit ořez")
        else:
            self.crop_status_lbl.setText("Celý obraz (bez ořezu). Klikněte na Oříznout obraz pro výběr výřezu.")
            self.btn_gif_crop.setText("✂️ Oříznout obraz")

    def _open_crop_dialog(self) -> None:
        pix = self._active_preview_pixmap()
        if pix is None or pix.isNull():
            return
        vid_size: tuple[int, int] | None = None
        if self._source_mode == "local" and self._local_media_info and self._local_media_info.width and self._local_media_info.height:
            vid_size = (self._local_media_info.width, self._local_media_info.height)
        elif self._source_mode == "url" and self._url_info and self._url_info.available_heights and pix.height() > 0:
            max_h = max(self._url_info.available_heights)
            vid_size = (int(round(max_h * pix.width() / float(pix.height()))), max_h)

        dlg = VideoCropDialog(pix, initial_crop=self._crop_rect, video_size=vid_size, parent=self)
        if dlg.exec() == VideoCropDialog.DialogCode.Accepted:
            self._crop_rect = dlg.get_crop()
            self._refresh_crop_ui()

    def _clear_crop(self) -> None:
        self._crop_rect = None
        self._refresh_crop_ui()

    def _on_local_file_selected(self, paths: list[str]) -> None:
        if not paths:
            return
        p = Path(paths[0])
        self._local_file = p
        self._local_pixmap = None
        self._crop_rect = None
        self._refresh_crop_ui()
        self.drop_zone.set_labels(f"Vybráno: {p.name}", f"Velikost: {format_size(p.stat().st_size)} — klikněte pro změnu")
        self.local_info_label.setText("Analyzuji parametry videa a načítám náhled…")

        worker = SimpleWorkerThread(_probe_local_with_frame, p, self.config.custom_ffmpeg_path, parent=self)
        worker.finished_ok.connect(self._on_local_probed)
        worker.start()
        self._inspect_worker = worker

    def _on_local_probed(self, payload: tuple[MediaInfo, bytes | None]) -> None:
        info, frame_bytes = payload
        self._local_media_info = info
        parts: list[str] = []
        if info.duration is not None:
            parts.append(f"Délka: {format_duration(info.duration)}")
        if info.width and info.height:
            parts.append(f"Rozlišení: {info.width}×{info.height}")
        if info.fps:
            parts.append(f"{info.fps:.1f} fps")
        self.local_info_label.setText(" • ".join(parts) if parts else "Video připraveno k převodu.")

        if frame_bytes:
            pix = QPixmap()
            if pix.loadFromData(frame_bytes):
                self._local_pixmap = pix
        self._refresh_crop_ui()

    def _paste_url(self) -> None:
        clip = QGuiApplication.clipboard()
        if clip:
            txt = clip.text().strip()
            if txt:
                self.url_input.setText(txt)

    def _inspect_url(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.information(self, "Chybí odkaz", "Vložte prosím odkaz z Twitteru/X, Instagramu, TikToku nebo YouTube.")
            return

        self.btn_inspect_url.setEnabled(False)
        self.url_title_lbl.setText(f"Zjišťuji obsah z {detect_platform(url)}…")

        self._inspect_worker = SimpleWorkerThread(
            _fetch_url_info_and_thumb,
            url,
            self.config.cookies_browser,
            parent=self,
        )
        self._inspect_worker.finished_ok.connect(self._on_url_inspected)
        self._inspect_worker.failed.connect(self._on_url_inspect_failed)
        self._inspect_worker.start()

    def _on_url_inspected(self, payload: tuple[RemoteMediaInfo, bytes | None]) -> None:
        info, thumb_bytes = payload
        self._url_info = info
        self._url_pixmap = None
        self._crop_rect = None
        self.btn_inspect_url.setEnabled(True)
        self.url_platform_badge.setText(info.platform)
        self.url_platform_badge.setVisible(True)
        self.url_gif_badge.setVisible(info.is_gif_like)

        dur = f" ({format_duration(info.duration)})" if info.duration else ""
        self.url_title_lbl.setText(f"{info.title}{dur}")

        if thumb_bytes:
            pix = QPixmap()
            if pix.loadFromData(thumb_bytes):
                self._url_pixmap = pix

        # Auto-select GIF if link looks like a GIF, while keeping full user choice
        if info.is_gif_like:
            self.url_format_combo.setCurrentIndex(0)
        self._refresh_crop_ui()

    def _on_url_inspect_failed(self, err: str) -> None:
        self.btn_inspect_url.setEnabled(True)
        self.url_title_lbl.setText("❌ Nepodařilo se načíst info z odkazu.")
        QMessageBox.warning(self, "Chyba kontroly odkazu", err)

    def _build_gif_settings(self) -> GifSettings:
        start_sec = parse_time_to_seconds(self.start_input.text())
        end_sec = parse_time_to_seconds(self.end_input.text())
        if start_sec is not None and end_sec is not None and end_sec <= start_sec:
            raise ValueError("Koncový čas musí být větší než počáteční čas.")

        width_val = int(self.width_combo.currentData() or 0)
        return GifSettings(
            start_time=start_sec,
            end_time=end_sec,
            fps=int(self.fps_combo.currentData() or 15),
            width=width_val if width_val > 0 else None,
            speed=float(self.speed_combo.currentData() or 1.0),
            quality=str(self.quality_combo.currentData() or "high"),
            loop=int(self.loop_combo.currentData() or 0),
            reverse=self.reverse_check.isChecked(),
            boomerang=self.boomerang_check.isChecked(),
            crop=self._crop_rect,
        )

    def _start_process(self) -> None:
        try:
            gif_settings = self._build_gif_settings()
        except ValueError as exc:
            QMessageBox.warning(self, "Neplatné nastavení", str(exc))
            return

        if self._source_mode == "local":
            if not self._local_file or not self._local_file.is_file():
                QMessageBox.information(self, "Vyberte video", "Nejprve přetáhněte nebo vyberte video soubor.")
                return
            self._launch_worker(
                video_to_gif,
                self._local_file,
                self.config.output_path,
                gif_settings,
                self.config.custom_ffmpeg_path,
            )
        else:
            url = self.url_input.text().strip()
            if not url:
                QMessageBox.information(self, "Chybí odkaz", "Vložte prosím odkaz (URL).")
                return
            fmt = str(self.url_format_combo.currentData() or "gif")
            self._launch_worker(
                process_url_to_gif_or_format,
                url,
                fmt,
                self.config.output_path,
                gif_settings,
                self.config.cookies_browser,
                self.config.custom_ffmpeg_path,
            )

    def _launch_worker(self, fn, *args) -> None:
        self.btn_run.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.btn_open_out.setVisible(False)
        self.progress_bar.setValue(0)
        self.status_label.setText("Spouštím zpracování…")

        self._worker = WorkerThread(fn, *args, parent=self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _cancel_process(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.status_label.setText("Ruším operaci…")

    def _on_progress(self, pct: float, msg: str) -> None:
        self.progress_bar.setValue(int(max(0, min(100, pct))))
        self.status_label.setText(msg)

    def _on_finished(self, output_path: Path) -> None:
        self.btn_run.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.progress_bar.setValue(100)
        self._last_output = output_path
        self.btn_open_out.setVisible(True)

        size_str = format_size(output_path.stat().st_size if output_path.exists() else 0)
        self.status_label.setText(f"✅ Hotovo! Uloženo: {output_path.name} ({size_str})")

        if self.config.open_folder_after_done:
            open_in_file_explorer(output_path)

    def _on_failed(self, err: str) -> None:
        self.btn_run.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.status_label.setText(f"❌ Chyba: {err.splitlines()[0]}")
        QMessageBox.critical(self, "Chyba při zpracování", err)

    def _open_last_output(self) -> None:
        open_in_file_explorer(self._last_output or self.config.output_path, fallback_dir=self.config.output_path)
