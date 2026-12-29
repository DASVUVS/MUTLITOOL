"""Multiconverter page: smart format-aware batch & single file conversion."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from multitool.config import AppConfig
from multitool.core.converter import (
    CATEGORY_LABELS,
    FORMAT_DESCRIPTIONS,
    RECOMMENDED_TARGET_BY_CATEGORY,
    ConversionOptions,
    FileCategory,
    convert_file,
    detect_category,
    get_supported_targets,
)
from multitool.ui.widgets import Card, DropZone, WorkerThread
from multitool.utils.ffmpeg_helper import ProgressCallback
from multitool.utils.file_utils import format_size, open_in_file_explorer


def _batch_convert(
    files: list[Path],
    target_format: str,
    output_dir: Path,
    options: ConversionOptions,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    results: list[Path] = []
    total = len(files)
    for idx, file_path in enumerate(files):
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("Konverze byla zrušena uživatelem.")

        def _item_cb(pct: float, msg: str, i: int = idx, name: str = file_path.name) -> None:
            if progress_cb:
                overall = ((i + pct / 100.0) / total) * 100.0
                progress_cb(overall, f"[{i + 1}/{total}] {name}: {msg}")

        out = convert_file(
            input_path=file_path,
            target_format=target_format,
            output_dir=output_dir,
            options=options,
            progress_cb=_item_cb,
            cancel_event=cancel_event,
        )
        results.append(out)
    return results


class ConverterPage(QWidget):
    """Smart multi-format file converter page."""

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._files: list[Path] = []
        self._worker: WorkerThread | None = None
        self._last_output: Path | None = None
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

        # Header
        title = QLabel("Multikonvertor")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Převeďte obrázky, videa, audio, PDF nebo Office dokumenty do podporovaných formátů.")
        subtitle.setWordWrap(True)
        subtitle.setObjectName("PageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # Drop zone
        self.drop_zone = DropZone(
            title="Přetáhněte soubory sem nebo klikněte pro výběr",
            subtitle="Obrázky • Videa • Audio • PDF • Office (PowerPoint, Word, Excel → PDF)",
            file_filter=(
                "Podporované soubory (*.png *.jpg *.jpeg *.webp *.bmp *.ico *.tiff *.tif *.gif "
                "*.mp4 *.mkv *.webm *.mov *.avi *.flv *.wmv *.m4v "
                "*.mp3 *.wav *.flac *.ogg *.m4a *.aac *.opus *.wma "
                "*.pdf *.pptx *.ppt *.docx *.doc *.xlsx *.xls);;Všechny soubory (*.*)"
            ),
            allow_multiple=True,
        )
        self.drop_zone.files_selected.connect(self.add_files)
        root.addWidget(self.drop_zone)

        # File list card
        list_card = Card()
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(16, 14, 16, 14)
        list_layout.setSpacing(10)

        list_header = QHBoxLayout()
        self.files_header_lbl = QLabel("Vybrané soubory (0)")
        self.files_header_lbl.setObjectName("SectionLabel")
        self.category_badge = QLabel("")
        self.category_badge.setObjectName("PlatformBadge")
        self.category_badge.setVisible(False)

        self.btn_remove = QPushButton("Odebrat")
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_clear = QPushButton("Vymazat vše")
        self.btn_clear.clicked.connect(self.clear_files)

        list_header.addWidget(self.files_header_lbl)
        list_header.addWidget(self.category_badge)
        list_header.addStretch()
        list_header.addWidget(self.btn_remove)
        list_header.addWidget(self.btn_clear)
        list_layout.addLayout(list_header)

        self.file_list = QListWidget()
        self.file_list.setMinimumHeight(110)
        self.file_list.setMaximumHeight(175)
        list_layout.addWidget(self.file_list)
        root.addWidget(list_card)

        # Conversion settings card
        opts_card = Card()
        opts_layout = QVBoxLayout(opts_card)
        opts_layout.setContentsMargins(16, 14, 16, 14)
        opts_layout.setSpacing(12)

        row1 = QHBoxLayout()
        row1.setSpacing(12)
        fmt_lbl = QLabel("Cílový formát:")
        fmt_lbl.setObjectName("SectionLabel")

        self.format_combo = QComboBox()
        self.format_combo.setEnabled(False)
        self.format_combo.addItem("Nejprve přidejte soubor…", "")
        self.format_combo.currentIndexChanged.connect(self._refresh_context_options)

        row1.addWidget(fmt_lbl)
        row1.addWidget(self.format_combo, 1)
        opts_layout.addLayout(row1)

        # Contextual options container
        self.ctx_row = QHBoxLayout()
        self.ctx_row.setSpacing(12)

        # Image quality
        self.img_q_lbl = QLabel("Kvalita obrázku (%):")
        self.img_q_lbl.setObjectName("MutedLabel")
        self.img_q_spin = QSpinBox()
        self.img_q_spin.setRange(10, 100)
        self.img_q_spin.setValue(90)
        self.img_q_spin.setSuffix(" %")

        # Video resolution
        self.vid_res_lbl = QLabel("Rozlišení videa:")
        self.vid_res_lbl.setObjectName("MutedLabel")
        self.vid_res_combo = QComboBox()
        self.vid_res_combo.addItem("★ Původní (doporučeno)", "")
        self.vid_res_combo.addItem("4K (2160p)", "2160")
        self.vid_res_combo.addItem("1440p", "1440")
        self.vid_res_combo.addItem("Full HD (1080p)", "1080")
        self.vid_res_combo.addItem("HD (720p)", "720")
        self.vid_res_combo.addItem("480p", "480")

        # Video quality CRF
        self.vid_crf_lbl = QLabel("Kvalita videa:")
        self.vid_crf_lbl.setObjectName("MutedLabel")
        self.vid_crf_combo = QComboBox()
        self.vid_crf_combo.addItem("Vysoká (CRF 18)", 18)
        self.vid_crf_combo.addItem("★ Vyvážená — CRF 23 (doporučeno)", 23)
        self.vid_crf_combo.addItem("Kompaktní (CRF 28)", 28)
        self.vid_crf_combo.setCurrentIndex(1)

        # Audio bitrate
        self.aud_br_lbl = QLabel("Audio bitrate:")
        self.aud_br_lbl.setObjectName("MutedLabel")
        self.aud_br_combo = QComboBox()
        for br in ("320k", "256k", "192k", "128k"):
            label = "★ 192 kbps (doporučeno)" if br == "192k" else f"{br.replace('k', ' kbps')}"
            self.aud_br_combo.addItem(label, br)
        self.aud_br_combo.setCurrentIndex(2)

        # PDF DPI
        self.pdf_dpi_lbl = QLabel("Rozlišení PDF (DPI):")
        self.pdf_dpi_lbl.setObjectName("MutedLabel")
        self.pdf_dpi_combo = QComboBox()
        self.pdf_dpi_combo.addItem("150 DPI (rychlé)", 150)
        self.pdf_dpi_combo.addItem("★ 200 DPI (doporučeno)", 200)
        self.pdf_dpi_combo.addItem("300 DPI (tisková kvalita)", 300)
        self.pdf_dpi_combo.setCurrentIndex(1)

        for w in (
            self.img_q_lbl, self.img_q_spin,
            self.vid_res_lbl, self.vid_res_combo,
            self.vid_crf_lbl, self.vid_crf_combo,
            self.aud_br_lbl, self.aud_br_combo,
            self.pdf_dpi_lbl, self.pdf_dpi_combo,
        ):
            self.ctx_row.addWidget(w)
            w.setVisible(False)
        self.ctx_row.addStretch()
        opts_layout.addLayout(self.ctx_row)
        root.addWidget(opts_card)

        # Progress & Actions
        action_card = Card()
        action_layout = QVBoxLayout(action_card)
        action_layout.setContentsMargins(16, 14, 16, 14)
        action_layout.setSpacing(10)

        self.status_label = QLabel("Připraveno ke konverzi.")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("MutedLabel")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        btn_row = QHBoxLayout()
        self.btn_convert = QPushButton("⚡ Spustit konverzi")
        self.btn_convert.setObjectName("PrimaryButton")
        self.btn_convert.setEnabled(False)
        self.btn_convert.clicked.connect(self._start_conversion)

        self.btn_cancel = QPushButton("Zrušit")
        self.btn_cancel.setObjectName("DangerButton")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_conversion)

        self.btn_open_out = QPushButton("📁 Otevřít výstup")
        self.btn_open_out.setVisible(False)
        self.btn_open_out.clicked.connect(self._open_last_output)

        btn_row.addWidget(self.btn_convert)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_open_out)

        action_layout.addWidget(self.status_label)
        action_layout.addWidget(self.progress_bar)
        action_layout.addLayout(btn_row)
        root.addWidget(action_card)
        root.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll)

    def add_files(self, paths: list[str]) -> None:
        skipped: list[str] = []
        for raw in paths:
            p = Path(raw)
            if not p.is_file():
                continue
            cat = detect_category(p)
            if cat == FileCategory.UNSUPPORTED:
                skipped.append(p.name)
                continue
            if p not in self._files:
                self._files.append(p)

        self._refresh_file_list()
        if skipped:
            QMessageBox.warning(
                self,
                "Nepodporovaný soubor",
                "Některé soubory mají nepodporovanou příponu a byly přeskočeny:\n• " + "\n• ".join(skipped[:10]),
            )

    def clear_files(self) -> None:
        self._files.clear()
        self._refresh_file_list()

    def _remove_selected(self) -> None:
        row = self.file_list.currentRow()
        if 0 <= row < len(self._files):
            self._files.pop(row)
            self._refresh_file_list()

    def _refresh_file_list(self) -> None:
        self.file_list.clear()
        for p in self._files:
            cat = detect_category(p)
            size_str = format_size(p.stat().st_size if p.exists() else 0)
            item = QListWidgetItem(f"[{CATEGORY_LABELS[cat]}]  {p.name}  ({size_str})")
            item.setToolTip(str(p))
            self.file_list.addItem(item)

        count = len(self._files)
        self.files_header_lbl.setText(f"Vybrané soubory ({count})")

        # Compute intersection of supported target formats across all added files
        self.format_combo.blockSignals(True)
        self.format_combo.clear()
        if not self._files:
            self.category_badge.setVisible(False)
            self.format_combo.addItem("Nejprve přidejte soubor…", "")
            self.format_combo.setEnabled(False)
            self.btn_convert.setEnabled(False)
        else:
            categories = {detect_category(p) for p in self._files}
            if len(categories) == 1:
                cat = next(iter(categories))
                self.category_badge.setText(CATEGORY_LABELS[cat])
            else:
                self.category_badge.setText("Smíšené typy")
            self.category_badge.setVisible(True)

            common_targets = get_supported_targets(self._files[0])
            for f in self._files[1:]:
                f_targets = set(get_supported_targets(f))
                common_targets = [t for t in common_targets if t in f_targets]

            # If single file, filter out exact same format unless user wants re-encode? Keep all but put different first
            if len(self._files) == 1:
                src_ext = self._files[0].suffix.lstrip(".").lower()
                if src_ext == "jpeg":
                    src_ext = "jpg"
                common_targets = [t for t in common_targets if t != src_ext] + ([src_ext] if src_ext in common_targets else [])

            if not common_targets:
                self.format_combo.addItem("Smíšené typy bez společného formátu — vyberte soubory stejného typu", "")
                self.format_combo.setEnabled(False)
                self.btn_convert.setEnabled(False)
            else:
                recommended_fmt = ""
                if len(categories) == 1:
                    only_cat = next(iter(categories))
                    rec = RECOMMENDED_TARGET_BY_CATEGORY.get(only_cat, "")
                    if len(self._files) == 1:
                        src_ext = self._files[0].suffix.lstrip(".").lower()
                        if src_ext == "jpeg":
                            src_ext = "jpg"
                        if rec == src_ext:
                            # If user dropped PNG, recommend WEBP/JPG; if MP4, recommend MP3 or MKV, etc.
                            rec = common_targets[0]
                    if rec in common_targets:
                        recommended_fmt = rec
                        common_targets = [rec] + [t for t in common_targets if t != rec]

                for fmt in common_targets:
                    desc = FORMAT_DESCRIPTIONS.get(fmt, fmt.upper())
                    label = f"★ {desc} (doporučeno)" if fmt == recommended_fmt else desc
                    self.format_combo.addItem(label, fmt)
                self.format_combo.setEnabled(True)
                self.btn_convert.setEnabled(True)

        self.format_combo.blockSignals(False)
        self._refresh_context_options()

    def _refresh_context_options(self) -> None:
        target = str(self.format_combo.currentData() or "")
        cats = {detect_category(p) for p in self._files} if self._files else set()

        show_img_q = target in ("jpg", "webp")
        show_vid = target in ("mp4", "mkv", "mov", "webm", "avi")
        show_aud = target in ("mp3", "m4a", "ogg", "aac", "opus")
        show_pdf_dpi = FileCategory.PDF in cats and target in ("png", "jpg", "webp")

        for w in (self.img_q_lbl, self.img_q_spin):
            w.setVisible(show_img_q)
        for w in (self.vid_res_lbl, self.vid_res_combo, self.vid_crf_lbl, self.vid_crf_combo):
            w.setVisible(show_vid)
        for w in (self.aud_br_lbl, self.aud_br_combo):
            w.setVisible(show_aud)
        for w in (self.pdf_dpi_lbl, self.pdf_dpi_combo):
            w.setVisible(show_pdf_dpi)

    def _start_conversion(self) -> None:
        target = str(self.format_combo.currentData() or "")
        if not self._files or not target:
            return

        options = ConversionOptions(
            image_quality=self.img_q_spin.value(),
            video_resolution=str(self.vid_res_combo.currentData() or ""),
            video_crf=int(self.vid_crf_combo.currentData() or 23),
            audio_bitrate=str(self.aud_br_combo.currentData() or "192k"),
            pdf_dpi=int(self.pdf_dpi_combo.currentData() or 200),
            custom_ffmpeg_path=self.config.custom_ffmpeg_path,
        )

        self.btn_convert.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.btn_open_out.setVisible(False)
        self.progress_bar.setValue(0)
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setText("Spouštím konverzi…")

        self._worker = WorkerThread(
            _batch_convert,
            list(self._files),
            target,
            self.config.output_path,
            options,
            parent=self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _cancel_conversion(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.status_label.setText("Ruším operaci…")

    def _on_progress(self, pct: float, msg: str) -> None:
        self.progress_bar.setValue(int(max(0, min(100, pct))))
        self.status_label.setText(msg)

    def _on_finished(self, outputs: list[Path]) -> None:
        self.btn_convert.setEnabled(bool(self._files))
        self.btn_cancel.setVisible(False)
        self.progress_bar.setValue(100)
        self._last_output = outputs[0] if outputs else self.config.output_path
        self.btn_open_out.setVisible(True)

        if len(outputs) == 1:
            self.status_label.setText(f"✅ Hotovo! Uloženo: {outputs[0].name}")
        else:
            self.status_label.setText(f"✅ Hotovo! Převedeno {len(outputs)} souborů do složky výstupu.")

        if self.config.open_folder_after_done and self._last_output:
            open_in_file_explorer(self._last_output)

    def _on_failed(self, err: str) -> None:
        self.btn_convert.setEnabled(bool(self._files))
        self.btn_cancel.setVisible(False)
        self.status_label.setText(f"❌ Chyba: {err.splitlines()[0]}")
        QMessageBox.critical(self, "Chyba konverze", err)

    def _open_last_output(self) -> None:
        target = self._last_output or self.config.output_path
        open_in_file_explorer(target, fallback_dir=self.config.output_path)
