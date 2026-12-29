"""Main application window with sidebar navigation and 1-click Update workflow."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from multitool.config import AppConfig
from multitool.core.updater import (
    UpdateApplyResult,
    UpdateCheckResult,
    apply_update,
    check_for_updates,
    relaunch_application,
)
from multitool.ui.pages.converter_page import ConverterPage
from multitool.ui.pages.downloader_page import DownloaderPage
from multitool.ui.pages.gif_page import GifPage
from multitool.ui.pages.library_page import LibraryPage
from multitool.ui.pages.settings_page import SettingsPage
from multitool.ui.widgets import SimpleWorkerThread
from multitool.utils.file_utils import get_asset_path, open_folder
from version import APP_NAME, APP_VERSION


class UpdateDialog(QDialog):
    """Interactive one-click Update modal showing changelog and live update progress."""

    def __init__(
        self,
        config: AppConfig,
        preloaded_check: UpdateCheckResult | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._check_result: UpdateCheckResult | None = preloaded_check
        self._worker: SimpleWorkerThread | None = None
        self.setWindowTitle(f"{APP_NAME} — Aktualizace")
        self.setMinimumWidth(480)
        self._setup_ui()

        if preloaded_check is not None:
            self._render_check_result(preloaded_check)
        else:
            self._run_check()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        self.header_lbl = QLabel("🔄 Kontroluji aktualizace…")
        self.header_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #F8FAFC;")

        self.detail_lbl = QLabel("Připojuji se k GitHubu…")
        self.detail_lbl.setObjectName("MutedLabel")
        self.detail_lbl.setWordWrap(True)

        self.changelog_box = QTextEdit()
        self.changelog_box.setReadOnly(True)
        self.changelog_box.setMaximumHeight(160)
        self.changelog_box.setVisible(False)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # indeterminate while working
        self.progress.setVisible(False)

        btn_row = QHBoxLayout()
        self.btn_recheck = QPushButton("Zkontrolovat znovu")
        self.btn_recheck.clicked.connect(self._run_check)

        self.btn_apply = QPushButton("⬇️ Aktualizovat a restartovat")
        self.btn_apply.setObjectName("PrimaryButton")
        self.btn_apply.setVisible(False)
        self.btn_apply.clicked.connect(self._run_apply)

        self.btn_close = QPushButton("Zavřít")
        self.btn_close.clicked.connect(self.reject)

        btn_row.addWidget(self.btn_recheck)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_apply)
        btn_row.addWidget(self.btn_close)

        layout.addWidget(self.header_lbl)
        layout.addWidget(self.detail_lbl)
        layout.addWidget(self.changelog_box)
        layout.addWidget(self.progress)
        layout.addLayout(btn_row)

    def _run_check(self) -> None:
        self.header_lbl.setText("🔄 Kontroluji aktualizace…")
        self.detail_lbl.setText("Hledám nové verze na GitHubu…")
        self.changelog_box.setVisible(False)
        self.btn_apply.setVisible(False)
        self.btn_recheck.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        self._worker = SimpleWorkerThread(check_for_updates, self.config.github_token, parent=self)
        self._worker.finished_ok.connect(self._render_check_result)
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    def _render_check_result(self, result: UpdateCheckResult) -> None:
        self._check_result = result
        self.progress.setVisible(False)
        self.btn_recheck.setEnabled(True)

        if result.error:
            self.header_lbl.setText("⚠️ Kontrola aktualizací selhala")
            self.detail_lbl.setText(f"{result.summary}\n\nDetail: {result.error}")
            self.btn_apply.setVisible(False)
            return

        if result.auth_required:
            self.header_lbl.setText("🔒 Vyžadováno přihlášení k soukromému repozitáři")
            self.detail_lbl.setText(result.summary)
            self.btn_apply.setVisible(False)
            return

        if result.has_update:
            self.header_lbl.setText("🚀 Je dostupná nová aktualizace!")
            self.detail_lbl.setText(
                f"Aktuální verze: {result.current_version}  →  Nová verze: {result.latest_version}\n"
                f"{result.summary}"
            )
            if result.changelog:
                self.changelog_box.setPlainText(result.changelog)
                self.changelog_box.setVisible(True)
            self.btn_apply.setVisible(True)
        else:
            self.header_lbl.setText("✅ Aplikace je aktuální")
            self.detail_lbl.setText(f"Verze: {result.current_version}\n{result.summary}")
            self.btn_apply.setVisible(False)

    def _run_apply(self) -> None:
        if not self._check_result:
            return
        self.btn_apply.setEnabled(False)
        self.btn_recheck.setEnabled(False)
        self.btn_close.setEnabled(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.header_lbl.setText("⬇️ Probíhá aktualizace…")
        self.detail_lbl.setText("Stahuji a instaluji nejnovější verzi…")

        from multitool.ui.widgets import WorkerThread

        def _apply_wrapper(progress_cb=None, cancel_event=None):
            return apply_update(
                self._check_result,
                github_token=self.config.github_token,
                also_update_ytdlp=True,
                progress_cb=progress_cb,
            )

        self._worker = WorkerThread(_apply_wrapper, parent=self)
        self._worker.progress.connect(self._on_apply_progress)
        self._worker.finished_ok.connect(self._on_apply_finished)
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    def _on_apply_progress(self, pct: float, msg: str) -> None:
        self.progress.setValue(int(max(0, min(100, pct))))
        self.detail_lbl.setText(msg)

    def _on_apply_finished(self, result: UpdateApplyResult) -> None:
        self.progress.setVisible(False)
        self.btn_close.setEnabled(True)

        if not result.success:
            self.header_lbl.setText("❌ Aktualizace selhala")
            self.detail_lbl.setText(result.message)
            self.btn_apply.setEnabled(True)
            self.btn_recheck.setEnabled(True)
            return

        self.header_lbl.setText("✅ Aktualizace dokončena!")
        self.detail_lbl.setText(result.message)
        if result.needs_restart:
            if not result.launched_external_updater:
                QMessageBox.information(self, "Aktualizace hotova", result.message)
                relaunch_application()
            QApplication.quit()

    def _on_error(self, err: str) -> None:
        self.progress.setVisible(False)
        self.btn_recheck.setEnabled(True)
        self.btn_apply.setEnabled(True)
        self.btn_close.setEnabled(True)
        self.header_lbl.setText("❌ Chyba")
        self.detail_lbl.setText(err)


class MainWindow(QMainWindow):
    """Primary MultiTool window with sidebar navigation and 1-click Update button."""

    def __init__(self, config: AppConfig | None = None, check_updates_on_start: bool = True) -> None:
        super().__init__()
        self.config = config or AppConfig.load()
        self._nav_buttons: list[QPushButton] = []
        self._bg_update_worker: SimpleWorkerThread | None = None
        self._cached_update_check: UpdateCheckResult | None = None

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self._apply_window_icon()
        self.resize(1080, 740)
        self.setMinimumSize(900, 620)
        self._setup_ui()

        if check_updates_on_start and self.config.auto_check_updates:
            QTimer.singleShot(1200, self._background_update_check)

    def _apply_window_icon(self) -> None:
        ico = get_asset_path("icon.ico")
        png = get_asset_path("icon.png")
        for candidate in (ico, png):
            if candidate.is_file():
                icon = QIcon(str(candidate))
                if not icon.isNull():
                    self.setWindowIcon(icon)
                    return

    def _setup_ui(self) -> None:
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- Sidebar ---
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(236)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 20, 14, 16)
        sb_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 0, 4, 12)
        brand_row.setSpacing(9)

        self.brand_icon_lbl = QLabel()
        self.brand_icon_lbl.setFixedSize(30, 30)
        self.brand_icon_lbl.setStyleSheet("background: transparent;")
        png_path = get_asset_path("icon.png")
        if png_path.is_file():
            pix = QPixmap(str(png_path))
            if not pix.isNull():
                self.brand_icon_lbl.setPixmap(
                    pix.scaled(
                        30,
                        30,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

        brand_lbl = QLabel(APP_NAME)
        brand_lbl.setObjectName("BrandTitle")
        version_badge = QLabel(f"v{APP_VERSION}")
        version_badge.setObjectName("VersionBadge")
        brand_row.addWidget(self.brand_icon_lbl)
        brand_row.addWidget(brand_lbl)
        brand_row.addStretch()
        brand_row.addWidget(version_badge)
        sb_layout.addLayout(brand_row)

        nav_items = [
            ("🔄  Multikonvertor", 0),
            ("⬇️  Stahování videí", 1),
            ("🎞️  GIF Studio", 2),
            ("🗂️  Knihovna", 3),
            ("⚙️  Nastavení", 4),
        ]
        for text, idx in nav_items:
            btn = QPushButton(text)
            btn.setObjectName("NavButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self.switch_page(i))
            self._nav_buttons.append(btn)
            sb_layout.addWidget(btn)

        sb_layout.addStretch()

        # Quick open output folder button (strictly opens folder in Explorer, never relaunches .exe)
        btn_output = QPushButton("📁 Otevřít výstupy")
        btn_output.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_output.clicked.connect(lambda: open_folder(self.config.output_path))
        sb_layout.addWidget(btn_output)

        # Prominent 1-Click Update Button
        self.btn_update = QPushButton("🔄 Aktualizace")
        self.btn_update.setObjectName("UpdateButton")
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.setToolTip("Zkontrolovat a jedním kliknutím aktualizovat aplikaci z GitHubu")
        self.btn_update.clicked.connect(self.open_update_dialog)
        sb_layout.addWidget(self.btn_update)

        # --- Pages stack ---
        self.stack = QStackedWidget()
        self.converter_page = ConverterPage(self.config)
        self.downloader_page = DownloaderPage(self.config)
        self.gif_page = GifPage(self.config)
        self.library_page = LibraryPage(self.config)
        self.settings_page = SettingsPage(self.config)
        self.settings_page.request_update_check.connect(self.open_update_dialog)

        self.stack.addWidget(self.converter_page)
        self.stack.addWidget(self.downloader_page)
        self.stack.addWidget(self.gif_page)
        self.stack.addWidget(self.library_page)
        self.stack.addWidget(self.settings_page)

        root.addWidget(sidebar)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.switch_page(0)

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", "true" if i == index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 3:
            self.library_page.refresh()

    def _background_update_check(self) -> None:
        self._bg_update_worker = SimpleWorkerThread(check_for_updates, self.config.github_token, parent=self)
        self._bg_update_worker.finished_ok.connect(self._on_bg_update_checked)
        self._bg_update_worker.start()

    def _on_bg_update_checked(self, result: UpdateCheckResult) -> None:
        self._cached_update_check = result
        if result.has_update:
            self.btn_update.setText("🚀 Nová aktualizace!")
            self.btn_update.setProperty("available", "true")
            self.btn_update.style().unpolish(self.btn_update)
            self.btn_update.style().polish(self.btn_update)

    def open_update_dialog(self) -> None:
        preloaded = self._cached_update_check if (self._cached_update_check and self._cached_update_check.has_update) else None
        dialog = UpdateDialog(self.config, preloaded_check=preloaded, parent=self)
        dialog.exec()
        self._cached_update_check = None
