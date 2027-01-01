"""IG Clips page: 9:16 vertical Reels/Shorts/TikTok split-screen creator with auto-webcam & AI subtitles."""

from __future__ import annotations

from pathlib import Path

import requests
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from multitool.config import AppConfig
from multitool.core.downloader import RemoteMediaInfo, detect_platform, fetch_media_info
from multitool.core.ig_clips import (
    RESOLUTION_CHOICES,
    SUBTITLE_LANG_CHOICES,
    SUBTITLE_MODEL_CHOICES,
    SUBTITLE_POS_CHOICES,
    SUBTITLE_STYLE_CHOICES,
    WEBCAM_RATIO_CHOICES,
    IgClipSettings,
    SubtitleCue,
    auto_detect_webcam_and_content,
    process_url_to_ig_clip,
    render_ig_clip,
    transcribe_subtitles,
)
from multitool.ui.dual_crop_widget import DualCropWidget, VerticalPreviewWidget
from multitool.ui.widgets import Card, DropZone, SimpleWorkerThread, WorkerThread
from multitool.utils.crop_utils import CropRect, extract_video_frame_bytes
from multitool.utils.ffmpeg_helper import MediaInfo, probe_media
from multitool.utils.file_utils import (
    format_duration,
    format_size,
    open_in_file_explorer,
    parse_time_to_seconds,
)


def _probe_local_for_ig(path: Path, custom_ffmpeg_path: str) -> tuple[MediaInfo, bytes | None]:
    info = probe_media(path, custom_ffmpeg_path)
    at_sec = min(2.0, (info.duration or 0.0) * 0.25) if info.duration else 0.0
    frame = extract_video_frame_bytes(path, at_sec=at_sec, custom_ffmpeg_path=custom_ffmpeg_path)
    return info, frame


def _fetch_url_for_ig(url: str, cookies_browser: str) -> tuple[RemoteMediaInfo, bytes | None]:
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


class SubtitleEditorDialog(QDialog):
    """Simple table editor for reviewing and fixing AI-generated subtitles before rendering."""

    def __init__(self, cues: list[SubtitleCue], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("📝 Upravit vygenerované titulky")
        self.resize(620, 460)
        self._cues = [SubtitleCue(c.start, c.end, c.text, list(c.words)) for c in cues]
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        hint = QLabel(
            "Dvojklikem na text můžete opravit libovolný překlep, přezdívku nebo slang. "
            "Prázdný řádek se ve videu nezobrazí."
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.table = QTableWidget(len(self._cues), 2)
        self.table.setObjectName("LibraryTable")
        self.table.setHorizontalHeaderLabels(["Čas", "Text titulků (klikněte pro úpravu)"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        for row, cue in enumerate(self._cues):
            t_item = QTableWidgetItem(f"{cue.start:.1f}s – {cue.end:.1f}s")
            t_item.setFlags(t_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            txt_item = QTableWidgetItem(cue.text)
            self.table.setItem(row, 0, t_item)
            self.table.setItem(row, 1, txt_item)
            self.table.setRowHeight(row, 32)
        layout.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("Zrušit")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("💾 Použít tyto titulky")
        btn_save.setObjectName("PrimaryButton")
        btn_save.clicked.connect(self.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        layout.addLayout(btn_row)

    def get_edited_cues(self) -> list[SubtitleCue]:
        out: list[SubtitleCue] = []
        for row, cue in enumerate(self._cues):
            item = self.table.item(row, 1)
            new_txt = item.text().strip() if item else ""
            if not new_txt:
                continue
            # If user changed the text, clear word-level timings so the edited phrase renders cleanly as a whole
            words = cue.words if new_txt == cue.text else []
            out.append(SubtitleCue(start=cue.start, end=cue.end, text=new_txt, words=words))
        return out


class IgClipsPage(QWidget):
    """IG Clips tab: 9:16 vertical split-screen (Webcam + Content) with auto-detect and AI subtitles."""

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._source_mode = "local"  # "local" or "url"
        self._local_file: Path | None = None
        self._local_frame_bytes: bytes | None = None
        self._url_frame_bytes: bytes | None = None
        self._edited_cues: list[SubtitleCue] | None = None
        self._inspect_worker: SimpleWorkerThread | None = None
        self._render_worker: WorkerThread | None = None
        self._sub_worker: WorkerThread | None = None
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
        root.setSpacing(14)

        title = QLabel("IG Clips")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Vytvořte vertikální 9:16 klip (Reels / TikTok / Shorts) s automatickou detekcí webkamery, "
            "rozdělením obrazovky a automatickými AI titulky."
        )
        subtitle.setWordWrap(True)
        subtitle.setObjectName("PageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # Source mode toggle
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self.btn_mode_local = QPushButton("🎞️ Z lokálního videa")
        self.btn_mode_local.setObjectName("SegmentButton")
        self.btn_mode_local.clicked.connect(lambda: self._switch_source_mode("local"))

        self.btn_mode_url = QPushButton("🔗 Z odkazu (YouTube / Twitch / X / IG / TikTok)")
        self.btn_mode_url.setObjectName("SegmentButton")
        self.btn_mode_url.clicked.connect(lambda: self._switch_source_mode("url"))

        mode_row.addWidget(self.btn_mode_local)
        mode_row.addWidget(self.btn_mode_url)
        mode_row.addStretch()
        root.addLayout(mode_row)

        # Stacked input panel
        self.input_stack = QStackedWidget()

        # --- Page 0: Local Video ---
        local_panel = QWidget()
        local_layout = QVBoxLayout(local_panel)
        local_layout.setContentsMargins(0, 0, 0, 0)
        local_layout.setSpacing(8)
        self.drop_zone = DropZone(
            title="Přetáhněte video sem nebo klikněte pro výběr",
            subtitle="MP4, MKV, MOV, WEBM, AVI… (např. záznam ze streamu nebo reakční video)",
            file_filter="Videa (*.mp4 *.mkv *.webm *.mov *.avi *.m4v);;Všechny soubory (*.*)",
            allow_multiple=False,
        )
        self.drop_zone.files_selected.connect(self._on_local_file_selected)
        local_layout.addWidget(self.drop_zone)
        self.local_info_lbl = QLabel("Zatím není vybráno žádné video.")
        self.local_info_lbl.setObjectName("MutedLabel")
        self.local_info_lbl.setWordWrap(True)
        local_layout.addWidget(self.local_info_lbl)
        self.input_stack.addWidget(local_panel)

        # --- Page 1: URL ---
        url_card = Card()
        url_layout = QVBoxLayout(url_card)
        url_layout.setContentsMargins(14, 12, 14, 12)
        url_layout.setSpacing(8)
        u_row = QHBoxLayout()
        u_row.setSpacing(8)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Vložte odkaz z YouTube, Twitche, X, Instagramu nebo TikToku…")
        self.url_input.returnPressed.connect(self._inspect_url)
        btn_paste = QPushButton("📋 Vložit")
        btn_paste.clicked.connect(self._paste_url)
        self.btn_inspect_url = QPushButton("🔍 Načíst náhled")
        self.btn_inspect_url.clicked.connect(self._inspect_url)
        u_row.addWidget(self.url_input, 1)
        u_row.addWidget(btn_paste)
        u_row.addWidget(self.btn_inspect_url)
        url_layout.addLayout(u_row)
        self.url_info_lbl = QLabel("Načtěte náhled pro automatickou detekci webkamery a nastavení výřezů.")
        self.url_info_lbl.setObjectName("MutedLabel")
        self.url_info_lbl.setWordWrap(True)
        url_layout.addWidget(self.url_info_lbl)
        self.input_stack.addWidget(url_card)
        root.addWidget(self.input_stack)

        # --- Visual Dual-Region Editor + Live 9:16 Preview Card ---
        editor_card = Card()
        ed_vbox = QVBoxLayout(editor_card)
        ed_vbox.setContentsMargins(14, 12, 14, 12)
        ed_vbox.setSpacing(10)

        ed_top = QHBoxLayout()
        ed_top.setSpacing(8)
        ed_lbl = QLabel("🎯 Výběr oblastí (modrá = 📷 Webka, zelená = 🎮 Hlavní obsah)")
        ed_lbl.setObjectName("SectionLabel")
        ed_lbl.setWordWrap(True)

        self.btn_auto_detect = QPushButton("🤖 Auto-detekce webky")
        self.btn_auto_detect.setToolTip("Automaticky najde obličej / webkameru a nastaví oba výřezy")
        self.btn_auto_detect.clicked.connect(self._run_auto_detect)

        self.btn_swap_pos = QPushButton("🔄 Prohodit nahoru / dolů")
        self.btn_swap_pos.clicked.connect(self._swap_webcam_position)

        btn_reset_boxes = QPushButton("↩️ Výchozí")
        btn_reset_boxes.clicked.connect(self._reset_boxes)

        ed_top.addWidget(ed_lbl, 1)
        ed_top.addWidget(self.btn_auto_detect)
        ed_top.addWidget(self.btn_swap_pos)
        ed_top.addWidget(btn_reset_boxes)
        ed_vbox.addLayout(ed_top)

        self.editor_row = QHBoxLayout()
        self.editor_row.setSpacing(14)
        self.dual_crop = DualCropWidget()
        self.dual_crop.setMinimumHeight(250)
        self.dual_crop.regions_changed.connect(self._on_regions_changed)

        self.v_preview = VerticalPreviewWidget()

        self.editor_row.addWidget(self.dual_crop, 1)
        self.editor_row.addWidget(self.v_preview, 0)
        ed_vbox.addLayout(self.editor_row)

        self.detect_status_lbl = QLabel("Tip: Chyťte úchyty modrého (Webka) nebo zeleného (Obsah) rámečku a vpravo hned vidíte výsledek 9:16.")
        self.detect_status_lbl.setObjectName("MutedLabel")
        self.detect_status_lbl.setWordWrap(True)
        ed_vbox.addWidget(self.detect_status_lbl)
        root.addWidget(editor_card)

        # --- Layout & Timing Settings Card ---
        layout_card = Card()
        lc_vbox = QVBoxLayout(layout_card)
        lc_vbox.setContentsMargins(16, 14, 16, 14)
        lc_vbox.setSpacing(10)
        lc_title = QLabel("⚙️ Rozložení a časování klipu")
        lc_title.setObjectName("SectionLabel")
        lc_vbox.addWidget(lc_title)

        self.layout_grid = QGridLayout()
        self.layout_grid.setHorizontalSpacing(14)
        self.layout_grid.setVerticalSpacing(10)

        self.lbl_pos = QLabel("Pozice webkamery:")
        self.lbl_pos.setObjectName("MutedLabel")
        self.pos_combo = QComboBox()
        self.pos_combo.addItem("★ Webka nahoře / Obsah dole (doporučeno)", "top")
        self.pos_combo.addItem("Obsah nahoře / Webka dole", "bottom")
        self.pos_combo.currentIndexChanged.connect(self._sync_preview)

        self.lbl_ratio = QLabel("Poměr rozdělení:")
        self.lbl_ratio.setObjectName("MutedLabel")
        self.ratio_combo = QComboBox()
        for val, label in WEBCAM_RATIO_CHOICES:
            self.ratio_combo.addItem(label, val)
        self.ratio_combo.setCurrentIndex(2)  # ★ 40/60
        self.ratio_combo.currentIndexChanged.connect(self._sync_preview)

        self.lbl_res = QLabel("Rozlišení výstupu:")
        self.lbl_res.setObjectName("MutedLabel")
        self.res_combo = QComboBox()
        for val, label in RESOLUTION_CHOICES:
            self.res_combo.addItem(label, val)

        self.lbl_name = QLabel("Vlastní název (volitelné):")
        self.lbl_name.setObjectName("MutedLabel")
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Ponechte prázdné pro automatický název")

        self.lbl_start = QLabel("Začátek (od):")
        self.lbl_start.setObjectName("MutedLabel")
        self.start_input = QLineEdit()
        self.start_input.setPlaceholderText("např. 0:05 nebo 5 (volitelné)")
        self.start_input.setClearButtonEnabled(True)

        self.lbl_end = QLabel("Konec (do):")
        self.lbl_end.setObjectName("MutedLabel")
        self.end_input = QLineEdit()
        self.end_input.setPlaceholderText("např. 0:35 nebo 35 (volitelné)")
        self.end_input.setClearButtonEnabled(True)

        lc_vbox.addLayout(self.layout_grid)
        root.addWidget(layout_card)

        # --- Automatic AI Subtitles Card ---
        sub_card = Card()
        sc_vbox = QVBoxLayout(sub_card)
        sc_vbox.setContentsMargins(16, 14, 16, 14)
        sc_vbox.setSpacing(10)

        sub_hdr = QHBoxLayout()
        self.chk_subtitles = QCheckBox("💬 Přidat automatické AI titulky (co kdo říká)")
        self.chk_subtitles.setChecked(True)
        self.chk_subtitles.setStyleSheet("font-weight: 600; color: #F8FAFC;")
        self.chk_subtitles.stateChanged.connect(self._on_subtitles_toggled)

        self.btn_edit_subs = QPushButton("📝 Vygenerovat a upravit titulky")
        self.btn_edit_subs.setToolTip("Přepíše řeč z lokálního videa a umožní ručně opravit případné překlepy před renderem")
        self.btn_edit_subs.clicked.connect(self._pregenerate_subtitles)

        sub_hdr.addWidget(self.chk_subtitles, 1)
        sub_hdr.addWidget(self.btn_edit_subs)
        sc_vbox.addLayout(sub_hdr)

        self.sub_opts_container = QWidget()
        self.sub_opts_container.setStyleSheet("background: transparent;")
        self.sub_grid = QGridLayout(self.sub_opts_container)
        self.sub_grid.setContentsMargins(0, 2, 0, 0)
        self.sub_grid.setHorizontalSpacing(14)
        self.sub_grid.setVerticalSpacing(10)

        self.lbl_sub_lang = QLabel("Jazyk řeči:")
        self.lbl_sub_lang.setObjectName("MutedLabel")
        self.sub_lang_combo = QComboBox()
        for val, label in SUBTITLE_LANG_CHOICES:
            self.sub_lang_combo.addItem(label, val)

        self.lbl_sub_model = QLabel("AI model (offline):")
        self.lbl_sub_model.setObjectName("MutedLabel")
        self.sub_model_combo = QComboBox()
        for val, label in SUBTITLE_MODEL_CHOICES:
            self.sub_model_combo.addItem(label, val)
        self.sub_model_combo.setCurrentIndex(2)  # ★ Small

        self.lbl_sub_style = QLabel("Styl titulků:")
        self.lbl_sub_style.setObjectName("MutedLabel")
        self.sub_style_combo = QComboBox()
        for val, label in SUBTITLE_STYLE_CHOICES:
            self.sub_style_combo.addItem(label, val)
        self.sub_style_combo.currentIndexChanged.connect(self._sync_preview)

        self.lbl_sub_pos = QLabel("Umístění titulků:")
        self.lbl_sub_pos.setObjectName("MutedLabel")
        self.sub_pos_combo = QComboBox()
        for val, label in SUBTITLE_POS_CHOICES:
            self.sub_pos_combo.addItem(label, val)
        self.sub_pos_combo.currentIndexChanged.connect(self._sync_preview)

        self.lbl_sub_size = QLabel("Velikost písma:")
        self.lbl_sub_size.setObjectName("MutedLabel")
        self.sub_size_combo = QComboBox()
        self.sub_size_combo.addItem("Malé (48 px)", 48)
        self.sub_size_combo.addItem("★ Střední (62 px — doporučeno)", 62)
        self.sub_size_combo.addItem("Velké (76 px)", 76)
        self.sub_size_combo.setCurrentIndex(1)

        self.sub_edited_badge = QLabel("")
        self.sub_edited_badge.setObjectName("GifHintBadge")
        self.sub_edited_badge.setVisible(False)

        sc_vbox.addWidget(self.sub_opts_container)
        sc_vbox.addWidget(self.sub_edited_badge)
        root.addWidget(sub_card)

        # --- Action & Progress Card ---
        act_card = Card()
        act_layout = QVBoxLayout(act_card)
        act_layout.setContentsMargins(16, 14, 16, 14)
        act_layout.setSpacing(10)

        self.status_label = QLabel("Vyberte video nebo vložte odkaz a nastavte rozložení IG Clipu.")
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setWordWrap(True)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        btn_row = QHBoxLayout()
        self.btn_render = QPushButton("🎬 Vytvořit IG Clip (9:16)")
        self.btn_render.setObjectName("PrimaryButton")
        self.btn_render.clicked.connect(self._start_render)

        self.btn_cancel = QPushButton("Zrušit")
        self.btn_cancel.setObjectName("DangerButton")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_active)

        self.btn_open_out = QPushButton("📁 Otevřít soubor")
        self.btn_open_out.setVisible(False)
        self.btn_open_out.clicked.connect(self._open_last_output)

        btn_row.addWidget(self.btn_render)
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
        self._sync_preview()

    # ------------------------------------------------------------------
    # Responsive layout
    # ------------------------------------------------------------------
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._resize_timer.start()

    def _apply_responsive_layout(self) -> None:
        narrow = self.width() < 760
        if self._is_narrow is narrow:
            return
        self._is_narrow = narrow

        layout_pairs = [
            (self.lbl_pos, self.pos_combo),
            (self.lbl_ratio, self.ratio_combo),
            (self.lbl_res, self.res_combo),
            (self.lbl_name, self.name_input),
            (self.lbl_start, self.start_input),
            (self.lbl_end, self.end_input),
        ]
        sub_pairs = [
            (self.lbl_sub_lang, self.sub_lang_combo),
            (self.lbl_sub_model, self.sub_model_combo),
            (self.lbl_sub_style, self.sub_style_combo),
            (self.lbl_sub_pos, self.sub_pos_combo),
            (self.lbl_sub_size, self.sub_size_combo),
        ]

        for grid, pairs in ((self.layout_grid, layout_pairs), (self.sub_grid, sub_pairs)):
            for lbl, field in pairs:
                grid.removeWidget(lbl)
                grid.removeWidget(field)
            if narrow:
                r = 0
                for lbl, field in pairs:
                    grid.addWidget(lbl, r, 0)
                    grid.addWidget(field, r + 1, 0)
                    r += 2
                grid.setColumnStretch(0, 1)
                for col in (1, 2, 3):
                    grid.setColumnStretch(col, 0)
            else:
                for idx, (lbl, field) in enumerate(pairs):
                    row = idx // 2
                    col_pair = (idx % 2) * 2
                    grid.addWidget(lbl, row, col_pair)
                    grid.addWidget(field, row, col_pair + 1)
                grid.setColumnStretch(0, 0)
                grid.setColumnStretch(1, 1)
                grid.setColumnStretch(2, 0)
                grid.setColumnStretch(3, 1)

    # ------------------------------------------------------------------
    # Source mode & Preview
    # ------------------------------------------------------------------
    def _switch_source_mode(self, mode: str) -> None:
        self._source_mode = mode
        self.input_stack.setCurrentIndex(0 if mode == "local" else 1)
        for btn, sel in ((self.btn_mode_local, mode == "local"), (self.btn_mode_url, mode == "url")):
            btn.setProperty("selected", "true" if sel else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.btn_edit_subs.setVisible(mode == "local" and self.chk_subtitles.isChecked())
        self._apply_active_frame()

    def _active_frame_bytes(self) -> bytes | None:
        return self._local_frame_bytes if self._source_mode == "local" else self._url_frame_bytes

    def _apply_active_frame(self) -> None:
        raw = self._active_frame_bytes()
        if raw:
            pix = QPixmap()
            if pix.loadFromData(raw):
                self.dual_crop.set_pixmap(pix)
                self.v_preview.set_state(pixmap=pix)
                return
        self.dual_crop.set_pixmap(None)
        self.v_preview.clear_pixmap()

    def _on_local_file_selected(self, paths: list[str]) -> None:
        if not paths:
            return
        p = Path(paths[0])
        self._local_file = p
        self._edited_cues = None
        self.sub_edited_badge.setVisible(False)
        self.drop_zone.set_labels(f"Vybráno: {p.name}", f"Velikost: {format_size(p.stat().st_size)} — klikněte pro změnu")
        self.local_info_lbl.setText("Analyzuji video a hledám webkameru…")

        worker = SimpleWorkerThread(_probe_local_for_ig, p, self.config.custom_ffmpeg_path, parent=self)
        worker.finished_ok.connect(self._on_local_probed)
        worker.start()
        self._inspect_worker = worker

    def _on_local_probed(self, payload: tuple[MediaInfo, bytes | None]) -> None:
        info, frame = payload
        self._local_frame_bytes = frame
        parts: list[str] = []
        if info.duration is not None:
            parts.append(f"Délka: {format_duration(info.duration)}")
            self.end_input.setPlaceholderText(f"konec videa ({format_duration(info.duration)}) — volitelné")
        if info.width and info.height:
            parts.append(f"Rozlišení: {info.width}×{info.height}")
        self.local_info_lbl.setText(" • ".join(parts) if parts else "Video připraveno.")
        self._apply_active_frame()
        if frame:
            self._run_auto_detect()

    def _paste_url(self) -> None:
        clip = QGuiApplication.clipboard()
        if clip and clip.text().strip():
            self.url_input.setText(clip.text().strip())

    def _inspect_url(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.information(self, "Chybí odkaz", "Vložte prosím odkaz na video.")
            return
        self.btn_inspect_url.setEnabled(False)
        self.url_info_lbl.setText(f"Načítám náhled z {detect_platform(url)}…")
        worker = SimpleWorkerThread(_fetch_url_for_ig, url, self.config.cookies_browser, parent=self)
        worker.finished_ok.connect(self._on_url_inspected)
        worker.failed.connect(self._on_url_failed)
        worker.start()
        self._inspect_worker = worker

    def _on_url_inspected(self, payload: tuple[RemoteMediaInfo, bytes | None]) -> None:
        info, thumb = payload
        self.btn_inspect_url.setEnabled(True)
        self._url_frame_bytes = thumb
        dur = f" ({format_duration(info.duration)})" if info.duration else ""
        self.url_info_lbl.setText(f"{info.platform}: {info.title}{dur}")
        if info.duration:
            self.end_input.setPlaceholderText(f"konec videa ({format_duration(info.duration)}) — volitelné")
        self._apply_active_frame()
        if thumb:
            self._run_auto_detect()

    def _on_url_failed(self, err: str) -> None:
        self.btn_inspect_url.setEnabled(True)
        self.url_info_lbl.setText("❌ Nepodařilo se načíst náhled.")
        QMessageBox.warning(self, "Chyba načítání odkazu", err)

    # ------------------------------------------------------------------
    # Dual-crop controls & live 9:16 preview sync
    # ------------------------------------------------------------------
    def _run_auto_detect(self) -> None:
        cam, content, msg = auto_detect_webcam_and_content(self._active_frame_bytes())
        self.dual_crop.set_regions(cam, content)
        self.detect_status_lbl.setText(msg)

    def _swap_webcam_position(self) -> None:
        new_idx = 1 if self.pos_combo.currentIndex() == 0 else 0
        self.pos_combo.setCurrentIndex(new_idx)

    def _reset_boxes(self) -> None:
        self.dual_crop.set_regions(CropRect(0.70, 0.03, 0.28, 0.34), CropRect(0.10, 0.04, 0.60, 0.92))
        self.detect_status_lbl.setText("Obnoveno výchozí rozložení rámečků.")

    def _on_regions_changed(self, cam: CropRect, content: CropRect) -> None:
        self.v_preview.set_state(webcam=cam, content=content)

    def _on_subtitles_toggled(self) -> None:
        enabled = self.chk_subtitles.isChecked()
        self.sub_opts_container.setVisible(enabled)
        self.btn_edit_subs.setVisible(enabled and self._source_mode == "local")
        self._sync_preview()

    def _sync_preview(self) -> None:
        cam, content = self.dual_crop.regions()
        self.v_preview.set_state(
            webcam=cam,
            content=content,
            webcam_position=str(self.pos_combo.currentData() or "top"),
            webcam_ratio=float(self.ratio_combo.currentData() or 0.40),
            subtitles_enabled=self.chk_subtitles.isChecked(),
            subtitle_position=str(self.sub_pos_combo.currentData() or "seam"),
            subtitle_style=str(self.sub_style_combo.currentData() or "reels"),
        )

    # ------------------------------------------------------------------
    # Pre-generate & edit subtitles
    # ------------------------------------------------------------------
    def _pregenerate_subtitles(self) -> None:
        if not self._local_file or not self._local_file.is_file():
            QMessageBox.information(self, "Vyberte video", "Nejprve vyberte lokální video soubor.")
            return
        try:
            start_s = parse_time_to_seconds(self.start_input.text())
            end_s = parse_time_to_seconds(self.end_input.text())
            if start_s is not None and end_s is not None and end_s <= start_s:
                raise ValueError("Koncový čas musí být větší než počáteční čas.")
        except ValueError as exc:
            QMessageBox.warning(self, "Neplatný čas", str(exc))
            return

        self.btn_edit_subs.setEnabled(False)
        self.btn_render.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText("Generuji titulky pomocí AI (Whisper)…")

        self._sub_worker = WorkerThread(
            transcribe_subtitles,
            self._local_file,
            str(self.sub_lang_combo.currentData() or "cs"),
            str(self.sub_model_combo.currentData() or "small"),
            start_s,
            end_s,
            self.config.custom_ffmpeg_path,
            parent=self,
        )
        self._sub_worker.progress.connect(self._on_progress)
        self._sub_worker.finished_ok.connect(self._on_subs_ready)
        self._sub_worker.failed.connect(self._on_worker_failed)
        self._sub_worker.start()

    def _on_subs_ready(self, cues: list[SubtitleCue]) -> None:
        self.btn_edit_subs.setEnabled(True)
        self.btn_render.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.progress_bar.setValue(100)
        if not cues:
            self.status_label.setText("Ve zvoleném úseku nebyla rozpoznána žádná řeč.")
            QMessageBox.information(self, "Žádná řeč", "Ve videu nebyla rozpoznána žádná mluvená řeč.")
            return

        dlg = SubtitleEditorDialog(cues, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._edited_cues = dlg.get_edited_cues()
            self.sub_edited_badge.setText(f"✅ Připraveny upravené titulky ({len(self._edited_cues)} úseků)")
            self.sub_edited_badge.setVisible(True)
            self.status_label.setText("Titulky uloženy! Teď můžete kliknout na Vytvořit IG Clip.")
        else:
            self.status_label.setText("Úprava titulků zrušena.")

    # ------------------------------------------------------------------
    # Render 9:16 IG Clip
    # ------------------------------------------------------------------
    def _build_settings(self) -> IgClipSettings:
        start_s = parse_time_to_seconds(self.start_input.text())
        end_s = parse_time_to_seconds(self.end_input.text())
        if start_s is not None and end_s is not None and end_s <= start_s:
            raise ValueError("Koncový čas musí být větší než počáteční čas.")
        cam, content = self.dual_crop.regions()
        out_size = self.res_combo.currentData() or (1080, 1920)
        return IgClipSettings(
            webcam_crop=cam,
            content_crop=content,
            webcam_position=str(self.pos_combo.currentData() or "top"),
            webcam_ratio=float(self.ratio_combo.currentData() or 0.40),
            output_size=(int(out_size[0]), int(out_size[1])),
            start_time=start_s,
            end_time=end_s,
            subtitles_enabled=self.chk_subtitles.isChecked(),
            subtitle_language=str(self.sub_lang_combo.currentData() or "cs"),
            subtitle_model=str(self.sub_model_combo.currentData() or "small"),
            subtitle_style=str(self.sub_style_combo.currentData() or "reels"),
            subtitle_position=str(self.sub_pos_combo.currentData() or "seam"),
            subtitle_font_size=int(self.sub_size_combo.currentData() or 62),
            precomputed_cues=self._edited_cues if self._source_mode == "local" else None,
        )

    def _start_render(self) -> None:
        try:
            settings = self._build_settings()
        except ValueError as exc:
            QMessageBox.warning(self, "Neplatné nastavení", str(exc))
            return

        custom_name = self.name_input.text().strip() or None

        if self._source_mode == "local":
            if not self._local_file or not self._local_file.is_file():
                QMessageBox.information(self, "Vyberte video", "Nejprve vyberte lokální video soubor.")
                return
            self._launch_render(
                render_ig_clip,
                self._local_file,
                self.config.output_path,
                settings,
                self.config.custom_ffmpeg_path,
                custom_name,
            )
        else:
            url = self.url_input.text().strip()
            if not url:
                QMessageBox.information(self, "Chybí odkaz", "Vložte prosím odkaz (URL).")
                return
            self._launch_render(
                process_url_to_ig_clip,
                url,
                self.config.output_path,
                settings,
                self.config.cookies_browser,
                self.config.custom_ffmpeg_path,
            )

    def _launch_render(self, fn, *args) -> None:
        self.btn_render.setEnabled(False)
        self.btn_edit_subs.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.btn_open_out.setVisible(False)
        self.progress_bar.setValue(0)
        self.status_label.setText("Spouštím tvorbu IG Clipu (9:16)…")

        self._render_worker = WorkerThread(fn, *args, parent=self)
        self._render_worker.progress.connect(self._on_progress)
        self._render_worker.finished_ok.connect(self._on_render_done)
        self._render_worker.failed.connect(self._on_worker_failed)
        self._render_worker.start()

    def _cancel_active(self) -> None:
        for w in (self._render_worker, self._sub_worker):
            if w and w.isRunning():
                w.cancel()
        self.status_label.setText("Ruším operaci…")

    def _on_progress(self, pct: float, msg: str) -> None:
        self.progress_bar.setValue(int(max(0, min(100, pct))))
        self.status_label.setText(msg)

    def _on_render_done(self, out_path: Path) -> None:
        self.btn_render.setEnabled(True)
        self.btn_edit_subs.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.progress_bar.setValue(100)
        self._last_output = out_path
        self.btn_open_out.setVisible(True)
        size_str = format_size(out_path.stat().st_size if out_path.exists() else 0)
        self.status_label.setText(f"✅ IG Clip vytvořen: {out_path.name} ({size_str})")
        if self.config.open_folder_after_done:
            open_in_file_explorer(out_path)

    def _on_worker_failed(self, err: str) -> None:
        self.btn_render.setEnabled(True)
        self.btn_edit_subs.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.status_label.setText(f"❌ Chyba: {err.splitlines()[0]}")
        QMessageBox.critical(self, "Chyba IG Clips", err)

    def _open_last_output(self) -> None:
        open_in_file_explorer(self._last_output or self.config.output_path, fallback_dir=self.config.output_path)
