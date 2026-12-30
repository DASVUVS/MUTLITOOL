"""Settings & Update management page."""

from __future__ import annotations

import sys

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from multitool.config import AppConfig
from multitool.core.updater import is_git_installation, update_yt_dlp_package
from multitool.ui.widgets import Card, SimpleWorkerThread
from multitool.utils.ffmpeg_helper import get_ffmpeg_path
from multitool.utils.file_utils import open_folder
from version import APP_VERSION, GITHUB_REPO_URL


class SettingsPage(QWidget):
    """Application settings, FFmpeg diagnostics, and update controls."""

    request_update_check = Signal()
    output_dir_changed = Signal(str)

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._ytdlp_worker: SimpleWorkerThread | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)

        title = QLabel("Nastavení")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Konfigurace výstupní složky, stahování, FFmpeg a automatických aktualizací.")
        subtitle.setObjectName("PageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # --- Output folder card ---
        out_card = Card()
        out_layout = QVBoxLayout(out_card)
        out_layout.setContentsMargins(16, 14, 16, 14)
        out_layout.setSpacing(10)

        lbl_out = QLabel("📁 Výstupní složka pro převedené a stažené soubory")
        lbl_out.setObjectName("SectionLabel")
        out_layout.addWidget(lbl_out)

        out_row = QHBoxLayout()
        self.output_dir_input = QLineEdit(self.config.output_dir)
        btn_browse_out = QPushButton("Změnit složku…")
        btn_browse_out.clicked.connect(self._browse_output_dir)
        btn_open_out = QPushButton("Otevřít")
        btn_open_out.clicked.connect(lambda: open_folder(self.config.output_path))
        out_row.addWidget(self.output_dir_input, 1)
        out_row.addWidget(btn_browse_out)
        out_row.addWidget(btn_open_out)
        out_layout.addLayout(out_row)

        self.auto_open_check = QCheckBox("Po dokončení automaticky otevřít složku se souborem")
        self.auto_open_check.setChecked(self.config.open_folder_after_done)
        out_layout.addWidget(self.auto_open_check)
        root.addWidget(out_card)

        # --- Downloader cookies card ---
        dl_card = Card()
        dl_layout = QVBoxLayout(dl_card)
        dl_layout.setContentsMargins(16, 14, 16, 14)
        dl_layout.setSpacing(10)

        lbl_dl = QLabel("🌐 Stahování ze sociálních sítí (Cookies z prohlížeče)")
        lbl_dl.setObjectName("SectionLabel")
        dl_hint = QLabel(
            "Volitelné: Pokud chcete stahovat obsah vyžadující přihlášení (např. některé příspěvky z Instagramu "
            "nebo věkově omezená videa na YouTube / X), vyberte prohlížeč, ve kterém jste přihlášeni."
        )
        dl_hint.setWordWrap(True)
        dl_hint.setObjectName("MutedLabel")

        self.cookies_combo = QComboBox()
        browsers = [
            ("", "Nepoužívat cookies (výchozí)"),
            ("chrome", "Google Chrome"),
            ("edge", "Microsoft Edge"),
            ("firefox", "Mozilla Firefox"),
            ("brave", "Brave"),
            ("opera", "Opera"),
        ]
        for val, label in browsers:
            self.cookies_combo.addItem(label, val)
        idx = self.cookies_combo.findData(self.config.cookies_browser)
        if idx >= 0:
            self.cookies_combo.setCurrentIndex(idx)

        dl_layout.addWidget(lbl_dl)
        dl_layout.addWidget(dl_hint)
        dl_layout.addWidget(self.cookies_combo)
        root.addWidget(dl_card)

        # --- FFmpeg card ---
        ff_card = Card()
        ff_layout = QVBoxLayout(ff_card)
        ff_layout.setContentsMargins(16, 14, 16, 14)
        ff_layout.setSpacing(10)

        lbl_ff = QLabel("🎬 FFmpeg (motor pro video, audio a GIFy)")
        lbl_ff.setObjectName("SectionLabel")
        self.ffmpeg_status_lbl = QLabel("")
        self.ffmpeg_status_lbl.setWordWrap(True)

        ff_row = QHBoxLayout()
        self.ffmpeg_input = QLineEdit(self.config.custom_ffmpeg_path)
        self.ffmpeg_input.setPlaceholderText("Ponechte prázdné pro automatickou detekci vestavěného FFmpeg")
        btn_browse_ff = QPushButton("Vybrat ffmpeg.exe…")
        btn_browse_ff.clicked.connect(self._browse_ffmpeg)
        ff_row.addWidget(self.ffmpeg_input, 1)
        ff_row.addWidget(btn_browse_ff)

        ff_layout.addWidget(lbl_ff)
        ff_layout.addWidget(self.ffmpeg_status_lbl)
        ff_layout.addLayout(ff_row)
        root.addWidget(ff_card)

        # --- Updates card ---
        upd_card = Card()
        upd_layout = QVBoxLayout(upd_card)
        upd_layout.setContentsMargins(16, 14, 16, 14)
        upd_layout.setSpacing(10)

        is_exe = getattr(sys, "frozen", False)
        install_mode = (
            "Samostatný MultiTool.exe (GitHub Releases: latest)"
            if is_exe
            else ("Git repozitář (vývojový režim)" if is_git_installation() else "Přenosná složka")
        )
        from version import BUILD_DATE, BUILD_SHORT_SHA

        ver_extra = f" ({BUILD_SHORT_SHA})" if BUILD_SHORT_SHA and BUILD_SHORT_SHA != "dev" else ""
        date_extra = f"  •  Sestaveno: {BUILD_DATE}" if BUILD_DATE else ""
        lbl_upd = QLabel(f"🔄 Aktualizace aplikace — v{APP_VERSION}{ver_extra}")
        lbl_upd.setObjectName("SectionLabel")
        lbl_mode = QLabel(f"Režim: {install_mode}{date_extra}\nRepozitář: {GITHUB_REPO_URL}")
        lbl_mode.setObjectName("MutedLabel")
        lbl_mode.setWordWrap(True)

        self.auto_update_check = QCheckBox("Automaticky kontrolovat aktualizace po spuštění aplikace")
        self.auto_update_check.setChecked(self.config.auto_check_updates)

        lbl_tok = QLabel("GitHub Token (volitelné — nutné pouze pokud je repozitář na GitHubu soukromý / Private):")
        lbl_tok.setObjectName("MutedLabel")
        self.token_input = QLineEdit(self.config.github_token)
        self.token_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_input.setPlaceholderText("ghp_… (pro veřejný repozitář nechte prázdné)")

        upd_btn_row = QHBoxLayout()
        self.btn_check_update = QPushButton("🔄 Zkontrolovat a aktualizovat aplikaci")
        self.btn_check_update.setObjectName("PrimaryButton")
        self.btn_check_update.clicked.connect(self.request_update_check.emit)

        self.btn_update_ytdlp = QPushButton("⬆️ Aktualizovat pouze yt-dlp")
        self.btn_update_ytdlp.clicked.connect(self._update_ytdlp)
        self.btn_update_ytdlp.setVisible(not is_exe)

        upd_btn_row.addWidget(self.btn_check_update)
        upd_btn_row.addWidget(self.btn_update_ytdlp)
        upd_btn_row.addStretch()

        self.ytdlp_status_lbl = QLabel("")
        self.ytdlp_status_lbl.setObjectName("MutedLabel")
        self.ytdlp_status_lbl.setVisible(False)

        upd_layout.addWidget(lbl_upd)
        upd_layout.addWidget(lbl_mode)
        upd_layout.addWidget(self.auto_update_check)
        upd_layout.addWidget(lbl_tok)
        upd_layout.addWidget(self.token_input)
        upd_layout.addLayout(upd_btn_row)
        upd_layout.addWidget(self.ytdlp_status_lbl)
        root.addWidget(upd_card)

        # Save button
        save_row = QHBoxLayout()
        self.btn_save = QPushButton("💾 Uložit nastavení")
        self.btn_save.setObjectName("PrimaryButton")
        self.btn_save.clicked.connect(self._save_settings)
        self.save_status_lbl = QLabel("")
        self.save_status_lbl.setObjectName("StatusOk")
        save_row.addWidget(self.btn_save)
        save_row.addWidget(self.save_status_lbl)
        save_row.addStretch()
        root.addLayout(save_row)
        root.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll)

        self._refresh_ffmpeg_status()

    def _refresh_ffmpeg_status(self) -> None:
        ff = get_ffmpeg_path(self.ffmpeg_input.text().strip())
        if ff:
            self.ffmpeg_status_lbl.setObjectName("StatusOk")
            self.ffmpeg_status_lbl.setText(f"✅ FFmpeg nalezen a připraven: {ff}")
        else:
            self.ffmpeg_status_lbl.setObjectName("StatusErr")
            self.ffmpeg_status_lbl.setText("❌ FFmpeg nebyl nalezen! Zadejte cestu nebo nainstalujte imageio-ffmpeg.")
        self.ffmpeg_status_lbl.style().unpolish(self.ffmpeg_status_lbl)
        self.ffmpeg_status_lbl.style().polish(self.ffmpeg_status_lbl)

    def sync_output_dir(self, path: str | None = None) -> None:
        self.output_dir_input.setText(path or self.config.output_dir)

    def _browse_output_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Vybrat výstupní složku", self.output_dir_input.text())
        if chosen:
            self.output_dir_input.setText(chosen)
            self.config.output_dir = chosen
            self.config.save()
            self.output_dir_changed.emit(chosen)
            self.save_status_lbl.setText("✅ Výstupní složka změněna a uložena!")

    def _browse_ffmpeg(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, "Vybrat ffmpeg", "", "FFmpeg (ffmpeg.exe ffmpeg);;Vše (*.*)")
        if chosen:
            self.ffmpeg_input.setText(chosen)
            self._refresh_ffmpeg_status()

    def _save_settings(self) -> None:
        out_dir = self.output_dir_input.text().strip()
        if out_dir:
            self.config.output_dir = out_dir
        self.config.open_folder_after_done = self.auto_open_check.isChecked()
        self.config.cookies_browser = str(self.cookies_combo.currentData() or "")
        self.config.custom_ffmpeg_path = self.ffmpeg_input.text().strip()
        self.config.auto_check_updates = self.auto_update_check.isChecked()
        self.config.github_token = self.token_input.text().strip()
        self.config.save()
        if out_dir:
            self.output_dir_changed.emit(out_dir)
        self._refresh_ffmpeg_status()
        self.save_status_lbl.setText("✅ Nastavení uloženo!")

    def _update_ytdlp(self) -> None:
        self.btn_update_ytdlp.setEnabled(False)
        self.ytdlp_status_lbl.setVisible(True)
        self.ytdlp_status_lbl.setText("Aktualizuji yt-dlp…")

        self._ytdlp_worker = SimpleWorkerThread(update_yt_dlp_package, pass_status_cb=True, parent=self)
        self._ytdlp_worker.status.connect(self.ytdlp_status_lbl.setText)
        self._ytdlp_worker.finished_ok.connect(self._on_ytdlp_done)
        self._ytdlp_worker.failed.connect(self._on_ytdlp_failed)
        self._ytdlp_worker.start()

    def _on_ytdlp_done(self, result: tuple[bool, str]) -> None:
        ok, msg = result
        self.btn_update_ytdlp.setEnabled(True)
        self.ytdlp_status_lbl.setText(("✅ " if ok else "⚠️ ") + msg)
        if not ok:
            QMessageBox.warning(self, "Aktualizace yt-dlp", msg)

    def _on_ytdlp_failed(self, err: str) -> None:
        self.btn_update_ytdlp.setEnabled(True)
        self.ytdlp_status_lbl.setText(f"❌ {err}")
