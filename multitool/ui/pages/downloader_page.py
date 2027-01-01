"""Video & Audio downloader page for YouTube, Twitter/X, Instagram, and TikTok."""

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
    QVBoxLayout,
    QWidget,
)

from multitool.config import AppConfig
from multitool.core.downloader import (
    AUDIO_BITRATES,
    AUDIO_FORMAT_CHOICES,
    VIDEO_FORMAT_CHOICES,
    VIDEO_QUALITIES,
    DownloadRequest,
    RemoteMediaInfo,
    detect_platform,
    download_media,
    fetch_media_info,
    normalize_format,
)
from multitool.ui.crop_dialog import VideoCropDialog
from multitool.ui.widgets import Card, SimpleWorkerThread, WorkerThread
from multitool.utils.crop_utils import CropRect
from multitool.utils.file_utils import format_duration, open_in_file_explorer, parse_time_to_seconds


def _fetch_info_and_thumb(url: str, cookies_browser: str) -> tuple[RemoteMediaInfo, bytes | None]:
    info = fetch_media_info(url, cookies_browser=cookies_browser)
    thumb_bytes: bytes | None = None
    if info.thumbnail_url:
        try:
            r = requests.get(info.thumbnail_url, timeout=10)
            if r.status_code == 200:
                thumb_bytes = r.content
        except Exception:
            pass
    return info, thumb_bytes


class DownloaderPage(QWidget):
    """Social media video and audio downloader page."""

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._info_worker: SimpleWorkerThread | None = None
        self._dl_worker: WorkerThread | None = None
        self._current_info: RemoteMediaInfo | None = None
        self._thumb_pixmap: QPixmap | None = None
        self._crop_rect: CropRect | None = None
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
        root.setSpacing(16)

        title = QLabel("Stahování videí a audia")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Stahujte z YouTube, Twitteru (X), Instagramu i TikToku do libovolného formátu a kvality.")
        subtitle.setWordWrap(True)
        subtitle.setObjectName("PageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # URL input card
        url_card = Card()
        url_layout = QVBoxLayout(url_card)
        url_layout.setContentsMargins(16, 14, 16, 14)
        url_layout.setSpacing(10)

        self.url_grid = QGridLayout()
        self.url_grid.setSpacing(8)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Vložte odkaz z YouTube, Twitter/X, Instagramu nebo TikToku…")
        self.url_input.textChanged.connect(self._on_url_changed)
        self.url_input.returnPressed.connect(self._fetch_preview)

        self.btn_paste = QPushButton("📋 Vložit")
        self.btn_paste.clicked.connect(self._paste_clipboard)

        self.btn_inspect = QPushButton("🔍 Načíst náhled")
        self.btn_inspect.clicked.connect(self._fetch_preview)

        self.url_btn_bar = QWidget()
        self.url_btn_bar.setStyleSheet("background: transparent;")
        ub_layout = QHBoxLayout(self.url_btn_bar)
        ub_layout.setContentsMargins(0, 0, 0, 0)
        ub_layout.setSpacing(8)
        ub_layout.addWidget(self.btn_paste)
        ub_layout.addWidget(self.btn_inspect)
        url_layout.addLayout(self.url_grid)

        # Preview strip (hidden until inspected)
        self.preview_frame = QWidget()
        self.preview_frame.setVisible(False)
        prev_layout = QHBoxLayout(self.preview_frame)
        prev_layout.setContentsMargins(0, 6, 0, 0)
        prev_layout.setSpacing(14)

        self.thumb_label = QLabel()
        self.thumb_label.setFixedSize(148, 84)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setStyleSheet("background-color: #11151E; border-radius: 8px; border: 1px solid #262E42;")

        meta_col = QVBoxLayout()
        meta_col.setSpacing(4)
        badge_row = QHBoxLayout()
        self.platform_badge = QLabel("YouTube")
        self.platform_badge.setObjectName("PlatformBadge")
        self.duration_label = QLabel("")
        self.duration_label.setObjectName("MutedLabel")
        badge_row.addWidget(self.platform_badge)
        badge_row.addWidget(self.duration_label)
        badge_row.addStretch()

        self.video_title_lbl = QLabel("")
        self.video_title_lbl.setWordWrap(True)
        self.video_title_lbl.setStyleSheet("font-size: 14px; font-weight: 600; color: #F8FAFC; background: transparent;")

        self.uploader_lbl = QLabel("")
        self.uploader_lbl.setObjectName("MutedLabel")

        self.crop_bar = QWidget()
        self.crop_bar.setStyleSheet("background: transparent;")
        crop_row = QHBoxLayout(self.crop_bar)
        crop_row.setContentsMargins(0, 4, 0, 0)
        crop_row.setSpacing(8)

        self.btn_crop = QPushButton("✂️ Oříznout obraz")
        self.btn_crop.setToolTip("Vizuálně vybrat část obrazu videa pomocí úchytů")
        self.btn_crop.setStyleSheet("padding: 5px 12px;")
        self.btn_crop.clicked.connect(self._open_crop_dialog)

        self.crop_badge = QLabel("")
        self.crop_badge.setObjectName("GifHintBadge")
        self.crop_badge.setVisible(False)

        self.btn_clear_crop = QPushButton("✖")
        self.btn_clear_crop.setFixedWidth(30)
        self.btn_clear_crop.setStyleSheet("padding: 4px 0px;")
        self.btn_clear_crop.setToolTip("Zrušit ořez obrazu (vrátit celý obraz)")
        self.btn_clear_crop.setVisible(False)
        self.btn_clear_crop.clicked.connect(self._clear_crop)

        crop_row.addWidget(self.btn_crop)
        crop_row.addWidget(self.crop_badge)
        crop_row.addWidget(self.btn_clear_crop)
        crop_row.addStretch()

        meta_col.addLayout(badge_row)
        meta_col.addWidget(self.video_title_lbl)
        meta_col.addWidget(self.uploader_lbl)
        meta_col.addWidget(self.crop_bar)
        meta_col.addStretch()

        prev_layout.addWidget(self.thumb_label)
        prev_layout.addLayout(meta_col, 1)
        url_layout.addWidget(self.preview_frame)
        root.addWidget(url_card)

        # Download options card
        opts_card = Card()
        self.opts_grid = QGridLayout(opts_card)
        self.opts_grid.setContentsMargins(16, 16, 16, 16)
        self.opts_grid.setHorizontalSpacing(14)
        self.opts_grid.setVerticalSpacing(10)

        # Mode
        self.lbl_mode = QLabel("Režim stažení:")
        self.lbl_mode.setObjectName("SectionLabel")
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("🎬 Video + Zvuk", "video")
        self.mode_combo.addItem("🎵 Pouze Audio (hudba / zvuk)", "audio")
        self.mode_combo.addItem("🔇 Pouze Video (bez zvuku)", "video_only")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)

        # Target format
        self.lbl_fmt = QLabel("Výstupní formát:")
        self.lbl_fmt.setObjectName("SectionLabel")
        self.format_combo = QComboBox()

        # Quality
        self.lbl_quality = QLabel("Kvalita videa:")
        self.lbl_quality.setObjectName("SectionLabel")
        self.quality_combo = QComboBox()

        # Custom filename (optional)
        self.lbl_name = QLabel("Vlastní název (volitelné):")
        self.lbl_name.setObjectName("MutedLabel")
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Ponechte prázdné pro původní název videa")

        # Optional time-range trim (Start / End)
        self.lbl_start = QLabel("Začátek (od):")
        self.lbl_start.setObjectName("MutedLabel")
        self.start_input = QLineEdit()
        self.start_input.setPlaceholderText("např. 0:05 nebo 5 (volitelné)")
        self.start_input.setClearButtonEnabled(True)

        self.lbl_end = QLabel("Konec (do):")
        self.lbl_end.setObjectName("MutedLabel")
        self.end_input = QLineEdit()
        self.end_input.setPlaceholderText("např. 0:15 nebo 15 (volitelné)")
        self.end_input.setClearButtonEnabled(True)

        self.playlist_check = QCheckBox("Stáhnout celý playlist / více médií v příspěvku (pokud odkaz obsahuje více položek)")
        root.addWidget(opts_card)

        # Action & progress card
        act_card = Card()
        act_layout = QVBoxLayout(act_card)
        act_layout.setContentsMargins(16, 14, 16, 14)
        act_layout.setSpacing(10)

        self.status_label = QLabel("Vložte odkaz a vyberte požadovaný formát a kvalitu.")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("MutedLabel")

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        btn_row = QHBoxLayout()
        self.btn_download = QPushButton("⬇️ Stáhnout")
        self.btn_download.setObjectName("PrimaryButton")
        self.btn_download.clicked.connect(self._start_download)

        self.btn_cancel = QPushButton("Zrušit")
        self.btn_cancel.setObjectName("DangerButton")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_download)

        self.btn_open_out = QPushButton("📁 Otevřít soubor")
        self.btn_open_out.setVisible(False)
        self.btn_open_out.clicked.connect(self._open_last_output)

        btn_row.addWidget(self.btn_download)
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

        self._on_mode_changed()
        self._apply_responsive_layout()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._resize_timer.start()

    def _apply_responsive_layout(self) -> None:
        narrow = self.width() < 740
        if self._is_narrow is narrow:
            return
        self._is_narrow = narrow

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

        pairs = [
            (self.lbl_mode, self.mode_combo),
            (self.lbl_fmt, self.format_combo),
            (self.lbl_quality, self.quality_combo),
            (self.lbl_name, self.name_input),
            (self.lbl_start, self.start_input),
            (self.lbl_end, self.end_input),
        ]
        for lbl, field in pairs:
            self.opts_grid.removeWidget(lbl)
            self.opts_grid.removeWidget(field)
        self.opts_grid.removeWidget(self.playlist_check)

        if narrow:
            row = 0
            for lbl, field in pairs:
                self.opts_grid.addWidget(lbl, row, 0)
                self.opts_grid.addWidget(field, row + 1, 0)
                row += 2
            self.opts_grid.addWidget(self.playlist_check, row, 0)
            self.opts_grid.setColumnStretch(0, 1)
            for col in (1, 2, 3):
                self.opts_grid.setColumnStretch(col, 0)
        else:
            self.opts_grid.addWidget(self.lbl_mode, 0, 0)
            self.opts_grid.addWidget(self.mode_combo, 0, 1)
            self.opts_grid.addWidget(self.lbl_fmt, 0, 2)
            self.opts_grid.addWidget(self.format_combo, 0, 3)
            self.opts_grid.addWidget(self.lbl_quality, 1, 0)
            self.opts_grid.addWidget(self.quality_combo, 1, 1)
            self.opts_grid.addWidget(self.lbl_name, 1, 2)
            self.opts_grid.addWidget(self.name_input, 1, 3)
            self.opts_grid.addWidget(self.lbl_start, 2, 0)
            self.opts_grid.addWidget(self.start_input, 2, 1)
            self.opts_grid.addWidget(self.lbl_end, 2, 2)
            self.opts_grid.addWidget(self.end_input, 2, 3)
            self.opts_grid.addWidget(self.playlist_check, 3, 0, 1, 4)
            self.opts_grid.setColumnStretch(0, 0)
            self.opts_grid.setColumnStretch(1, 1)
            self.opts_grid.setColumnStretch(2, 0)
            self.opts_grid.setColumnStretch(3, 1)

    def _paste_clipboard(self) -> None:
        clip = QGuiApplication.clipboard()
        if clip:
            text = clip.text().strip()
            if text:
                self.url_input.setText(text)

    def _on_url_changed(self, text: str) -> None:
        cleaned = text.strip()
        if cleaned.startswith(("http://", "https://")):
            self.platform_badge.setText(detect_platform(cleaned))

    def _on_mode_changed(self) -> None:
        mode = str(self.mode_combo.currentData() or "video")
        self.format_combo.clear()
        self.quality_combo.clear()
        self.crop_bar.setVisible(mode != "audio")

        if mode == "audio":
            for fmt, label in AUDIO_FORMAT_CHOICES:
                self.format_combo.addItem(label, fmt)
            self.lbl_quality.setText("Audio kvalita:")
            for val, label in AUDIO_BITRATES:
                self.quality_combo.addItem(label, val)
            self.quality_combo.setCurrentIndex(2)  # ★ 192 kbps (doporučeno)
        else:
            for fmt, label in VIDEO_FORMAT_CHOICES:
                self.format_combo.addItem(label, fmt)
            self.lbl_quality.setText("Kvalita videa:")
            self._populate_video_qualities()

    def _populate_video_qualities(self) -> None:
        self.quality_combo.clear()
        if self._current_info and self._current_info.available_heights:
            self.quality_combo.addItem("★ Nejlepší dostupná (doporučeno)", "best")
            for h in self._current_info.available_heights:
                tag = " (4K)" if h >= 2160 else " (2K)" if h >= 1440 else " (Full HD)" if h == 1080 else " (HD)" if h == 720 else ""
                self.quality_combo.addItem(f"{h}p{tag}", str(h))
        else:
            for val, label in VIDEO_QUALITIES:
                self.quality_combo.addItem(label, val)

    def _open_crop_dialog(self) -> None:
        if self._thumb_pixmap is None or self._thumb_pixmap.isNull():
            QMessageBox.information(
                self,
                "Nejprve načtěte náhled",
                "Klikněte prosím na „🔍 Načíst náhled“, aby se zobrazil obraz videa pro ořez.",
            )
            return
        vid_size: tuple[int, int] | None = None
        if self._current_info and self._current_info.available_heights and self._thumb_pixmap.height() > 0:
            max_h = max(self._current_info.available_heights)
            aspect = self._thumb_pixmap.width() / float(self._thumb_pixmap.height())
            vid_size = (int(round(max_h * aspect)), max_h)

        dlg = VideoCropDialog(self._thumb_pixmap, initial_crop=self._crop_rect, video_size=vid_size, parent=self)
        if dlg.exec() == VideoCropDialog.DialogCode.Accepted:
            self._crop_rect = dlg.get_crop()
            self._refresh_crop_ui()

    def _clear_crop(self) -> None:
        self._crop_rect = None
        self._refresh_crop_ui()

    def _refresh_crop_ui(self) -> None:
        has_crop = self._crop_rect is not None and not self._crop_rect.is_full()
        self.crop_badge.setVisible(has_crop)
        self.btn_clear_crop.setVisible(has_crop)
        if has_crop and self._crop_rect is not None:
            self.crop_badge.setText(f"✂️ Ořez: {self._crop_rect.summary_text()}")
            self.btn_crop.setText("✂️ Upravit ořez")
        else:
            self.btn_crop.setText("✂️ Oříznout obraz")

    def _fetch_preview(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.information(self, "Chybí odkaz", "Vložte prosím nejprve odkaz na video.")
            return

        self.btn_inspect.setEnabled(False)
        self.status_label.setText(f"Načítám informace z {detect_platform(url)}…")

        self._info_worker = SimpleWorkerThread(
            _fetch_info_and_thumb,
            url,
            self.config.cookies_browser,
            parent=self,
        )
        self._info_worker.finished_ok.connect(self._on_info_loaded)
        self._info_worker.failed.connect(self._on_info_failed)
        self._info_worker.start()

    def _on_info_loaded(self, payload: tuple[RemoteMediaInfo, bytes | None]) -> None:
        info, thumb_bytes = payload
        self._current_info = info
        self._crop_rect = None
        self._thumb_pixmap = None
        self._refresh_crop_ui()
        self.btn_inspect.setEnabled(True)
        self.preview_frame.setVisible(True)

        self.platform_badge.setText(info.platform)
        dur = format_duration(info.duration)
        extras = [f"Délka: {dur}"] if info.duration else []
        if info.available_heights:
            extras.append(f"Max {max(info.available_heights)}p")
        if info.is_playlist and info.entry_count > 1:
            extras.append(f"{info.entry_count} položek")
        self.duration_label.setText(" • ".join(extras))
        self.video_title_lbl.setText(info.title)
        self.uploader_lbl.setText(f"Autor: {info.uploader}" if info.uploader else "")
        if info.duration:
            self.end_input.setPlaceholderText(f"konec videa ({dur}) — volitelné")
        else:
            self.end_input.setPlaceholderText("např. 0:15 nebo 15 (volitelné)")

        if thumb_bytes:
            pix = QPixmap()
            if pix.loadFromData(thumb_bytes):
                self._thumb_pixmap = pix
                scaled = pix.scaled(
                    self.thumb_label.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.thumb_label.setPixmap(scaled)
        else:
            self.thumb_label.setText("🎬")

        self.btn_crop.setEnabled(self._thumb_pixmap is not None)
        if str(self.mode_combo.currentData()) != "audio":
            self._populate_video_qualities()
        self.status_label.setText("Náhled načten. Vyberte formát (případně ořez obrazu) a klikněte na Stáhnout.")

    def _on_info_failed(self, err: str) -> None:
        self.btn_inspect.setEnabled(True)
        self.status_label.setText("❌ Nepodařilo se načíst náhled.")
        QMessageBox.warning(
            self,
            "Chyba při načítání odkazu",
            f"Nepodařilo se načíst informace:\n{err}\n\n"
            "Tip: Pro soukromý nebo věkově omezený obsah (např. Instagram / X) "
            "můžete v Nastavení zapnout použití cookies z prohlížeče.",
        )

    def _start_download(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.information(self, "Chybí odkaz", "Vložte prosím odkaz ke stažení.")
            return

        try:
            start_time = parse_time_to_seconds(self.start_input.text())
            end_time = parse_time_to_seconds(self.end_input.text())
            if start_time is not None and end_time is not None and end_time <= start_time:
                raise ValueError("Čas konce musí být větší než čas začátku.")
        except ValueError as exc:
            QMessageBox.warning(self, "Neplatný časový rozsah", str(exc))
            return

        mode = str(self.mode_combo.currentData() or "video")
        fmt = normalize_format(str(self.format_combo.currentData() or ("mp3" if mode == "audio" else "mp4")))
        qual = str(self.quality_combo.currentData() or ("192" if mode == "audio" else "best"))

        req = DownloadRequest(
            url=url,
            output_dir=self.config.output_path,
            mode=mode,
            target_format=fmt,
            quality="best" if mode == "audio" else qual,
            audio_bitrate=qual if mode == "audio" else "192",
            cookies_browser=self.config.cookies_browser,
            custom_ffmpeg_path=self.config.custom_ffmpeg_path,
            filename_override=self.name_input.text().strip(),
            allow_playlist=self.playlist_check.isChecked(),
            start_time=start_time,
            end_time=end_time,
            crop=(self._crop_rect if mode != "audio" else None),
        )

        self.btn_download.setEnabled(False)
        self.btn_inspect.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.btn_open_out.setVisible(False)
        self.progress_bar.setValue(0)
        self.status_label.setText("Připravuji stahování…")

        self._dl_worker = WorkerThread(download_media, req, parent=self)
        self._dl_worker.progress.connect(self._on_progress)
        self._dl_worker.finished_ok.connect(self._on_finished)
        self._dl_worker.failed.connect(self._on_failed)
        self._dl_worker.start()

    def _cancel_download(self) -> None:
        if self._dl_worker and self._dl_worker.isRunning():
            self._dl_worker.cancel()
            self.status_label.setText("Ruším stahování…")

    def _on_progress(self, pct: float, msg: str) -> None:
        self.progress_bar.setValue(int(max(0, min(100, pct))))
        self.status_label.setText(msg)

    def _on_finished(self, files: list[Path]) -> None:
        self.btn_download.setEnabled(True)
        self.btn_inspect.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.progress_bar.setValue(100)
        self._last_output = files[0] if files else self.config.output_path
        self.btn_open_out.setVisible(True)

        if len(files) == 1:
            self.status_label.setText(f"✅ Staženo: {files[0].name}")
        elif files:
            self.status_label.setText(f"✅ Staženo {len(files)} souborů!")
        else:
            self.status_label.setText("✅ Stažení dokončeno! Soubor najdete ve výstupní složce.")

        if self.config.open_folder_after_done and self._last_output:
            open_in_file_explorer(self._last_output)

    def _on_failed(self, err: str) -> None:
        self.btn_download.setEnabled(True)
        self.btn_inspect.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.status_label.setText(f"❌ Chyba: {err.splitlines()[0]}")
        QMessageBox.critical(self, "Chyba stahování", err)

    def _open_last_output(self) -> None:
        open_in_file_explorer(self._last_output or self.config.output_path, fallback_dir=self.config.output_path)
