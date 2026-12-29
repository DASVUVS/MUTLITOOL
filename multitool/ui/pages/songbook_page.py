"""Zpěvník (SongBook) page inspired by Miraf SongBook in MultiTool's dark theme."""

from __future__ import annotations

import webbrowser
from pathlib import Path
from urllib.parse import quote_plus, unquote

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from multitool.config import AppConfig
from multitool.core.chord_diagrams import (
    extract_unique_chords,
    render_chord_diagram_pixmap,
)
from multitool.core.songbook_chords import (
    auto_convert_to_chordpro,
    estimate_key,
    render_chordpro_to_html,
    render_chordpro_to_plain,
    transpose_chord,
)
from multitool.core.songbook_db import SongBookDB, SongRecord
from multitool.core.songbook_scraper import (
    OnlineSongResult,
    download_song_chordpro,
    search_songs_online,
)
from multitool.ui.widgets import Card, SimpleWorkerThread
from multitool.utils.file_utils import sanitize_filename


class ChordHoverPopup(QFrame):
    """Floating guitar chord diagram popup shown when hovering a chord in the lyrics."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.img_lbl = QLabel()
        self.img_lbl.setStyleSheet("background: transparent;")
        layout.addWidget(self.img_lbl)

    def show_chord(self, chord_name: str, notation: str, global_pos: QPoint) -> None:
        pix = render_chord_diagram_pixmap(chord_name, notation=notation, width=140, height=164)
        self.img_lbl.setPixmap(pix)
        self.adjustSize()
        # Position cleanly above-right of cursor so it never blocks the lyric line
        x = global_pos.x() - self.width() // 2
        y = global_pos.y() - self.height() - 16
        screen = self.screen()
        if screen:
            geo = screen.availableGeometry()
            x = max(geo.left() + 8, min(x, geo.right() - self.width() - 8))
            if y < geo.top() + 8:
                y = global_pos.y() + 20
        self.move(x, y)
        self.show()


class SongTextBrowser(QTextBrowser):
    """QTextBrowser with guaranteed smooth wheel scrolling and manual-scroll notification."""

    manual_scrolled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.verticalScrollBar().setSingleStep(28)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta != 0:
            bar = self.verticalScrollBar()
            step = int(-delta / 120 * 54)
            bar.setValue(bar.value() + step)
            self.manual_scrolled.emit()
            event.accept()
            return
        super().wheelEvent(event)


class SmoothTextEdit(QTextEdit):
    """QTextEdit with guaranteed smooth mouse-wheel scrolling and always-visible scrollbar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.verticalScrollBar().setSingleStep(28)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta != 0:
            bar = self.verticalScrollBar()
            step = int(-delta / 120 * 54)
            bar.setValue(bar.value() + step)
            event.accept()
            return
        super().wheelEvent(event)


class SongEditorDialog(QDialog):
    """Dialog for adding a new song manually / from clipboard or editing an existing one."""

    def __init__(self, song: SongRecord | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.song = song
        self.setWindowTitle("Upravit písničku" if song else "Přidat písničku do Zpěvníku")
        self.resize(680, 580)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(10)

        self.title_input = QLineEdit(self.song.title if self.song else "")
        self.title_input.setPlaceholderText("Název písničky (např. Pohoda)")

        self.artist_input = QLineEdit(self.song.artist if self.song else "")
        self.artist_input.setPlaceholderText("Interpret (např. Kabát)")

        self.key_input = QLineEdit(self.song.key if (self.song and self.song.key != "—") else "")
        self.key_input.setPlaceholderText("Tónina (auto)")
        self.key_input.setFixedWidth(110)

        meta_row.addWidget(self.title_input, 2)
        meta_row.addWidget(self.artist_input, 2)
        meta_row.addWidget(self.key_input, 0)
        layout.addLayout(meta_row)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(8)
        btn_paste = QPushButton("📋 Vložit ze schránky")
        btn_paste.clicked.connect(self._paste_clipboard)

        btn_detect = QPushButton("✨ Automaticky rozpoznat akordy")
        btn_detect.setObjectName("PrimaryButton")
        btn_detect.setToolTip("Převede akordy nad textem do jednotného ChordPro formátu [Akord]")
        btn_detect.clicked.connect(self._auto_detect)

        tools_row.addWidget(btn_paste)
        tools_row.addWidget(btn_detect)
        tools_row.addStretch()
        layout.addLayout(tools_row)

        hint = QLabel(
            "Vložte text s akordy (akordy mohou být na řádcích nad textem nebo už v hranatých závorkách [Ami]Text…):"
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.content_edit = SmoothTextEdit()
        self.content_edit.setStyleSheet(
            'font-family: "Cascadia Mono", "Consolas", "Courier New", monospace; font-size: 13px;'
        )
        self.content_edit.setPlainText(self.song.content if self.song else "")
        layout.addWidget(self.content_edit, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("Zrušit")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("💾 Uložit písničku")
        btn_save.setObjectName("PrimaryButton")
        btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        layout.addLayout(btn_row)

    def _paste_clipboard(self) -> None:
        clip = QGuiApplication.clipboard()
        if clip and clip.text():
            self.content_edit.setPlainText(clip.text())

    def _auto_detect(self) -> None:
        raw = self.content_edit.toPlainText()
        if not raw.strip():
            return
        converted = auto_convert_to_chordpro(raw)
        self.content_edit.setPlainText(converted)
        if not self.key_input.text().strip():
            est = estimate_key(converted)
            if est and est != "—":
                self.key_input.setText(est)

    def _on_save(self) -> None:
        if not self.title_input.text().strip():
            QMessageBox.warning(self, "Chybí název", "Zadejte prosím název písničky.")
            return
        if not self.content_edit.toPlainText().strip():
            QMessageBox.warning(self, "Chybí text", "Vložte prosím text písničky.")
            return
        self.accept()

    def get_values(self) -> tuple[str, str, str, str]:
        content = auto_convert_to_chordpro(self.content_edit.toPlainText())
        key = self.key_input.text().strip() or estimate_key(content)
        return (
            self.title_input.text().strip(),
            self.artist_input.text().strip(),
            key,
            content,
        )


class SongBookPage(QWidget):
    """Miraf SongBook-inspired offline library + verified multi-site online search + chord transposer."""

    def __init__(
        self,
        config: AppConfig,
        db: SongBookDB | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.db = db or SongBookDB()
        self._songs: list[SongRecord] = []
        self._current_song: SongRecord | None = None
        self._font_size: int = 15
        self._notation: str = "cz"  # "cz" (H / Ami) or "intl" (B / Am)
        self._show_chord_strip: bool = True
        self._search_worker: SimpleWorkerThread | None = None
        self._download_worker: SimpleWorkerThread | None = None

        # Autoscroller state
        self._autoscroll_active: bool = False
        self._autoscroll_accum: float = 0.0
        self._countdown_remaining: int = 0
        self._autoscroll_timer = QTimer(self)
        self._autoscroll_timer.setInterval(40)  # 25 FPS silky-smooth scroll
        self._autoscroll_timer.timeout.connect(self._on_autoscroll_tick)
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._on_countdown_tick)

        self._chord_popup = ChordHoverPopup(self)

        self._setup_ui()
        self.refresh_library()

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.main_stack = QStackedWidget()
        outer.addWidget(self.main_stack)

        # =====================================================================
        # VIEW 0: Library + Online Search
        # =====================================================================
        browse_page = QWidget()
        root = QVBoxLayout(browse_page)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(14)

        # Header row
        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Zpěvník")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Offline knihovna písniček s akordy, chytrým online vyhledáváním a transpozicí.")
        subtitle.setWordWrap(True)
        subtitle.setObjectName("PageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)

        self.btn_add_manual = QPushButton("＋ Přidat ručně")
        self.btn_add_manual.setObjectName("PrimaryButton")
        self.btn_add_manual.clicked.connect(self._add_song_manual)

        self.btn_import = QPushButton("📂 Import (.txt / .cho)")
        self.btn_import.clicked.connect(self._import_song_file)

        header_row.addLayout(title_col, 1)
        header_row.addWidget(self.btn_import)
        header_row.addWidget(self.btn_add_manual)
        root.addLayout(header_row)

        # Mode switch bar: My Library vs Online Search
        tab_row = QHBoxLayout()
        tab_row.setSpacing(8)
        self.btn_tab_lib = QPushButton("📚 Moje knihovna")
        self.btn_tab_lib.setObjectName("SegmentButton")
        self.btn_tab_lib.clicked.connect(lambda: self._switch_subtab(0))

        self.btn_tab_online = QPushButton("🌐 Hledat online")
        self.btn_tab_online.setObjectName("SegmentButton")
        self.btn_tab_online.clicked.connect(lambda: self._switch_subtab(1))

        tab_row.addWidget(self.btn_tab_lib)
        tab_row.addWidget(self.btn_tab_online)
        tab_row.addStretch()
        root.addLayout(tab_row)

        self.sub_stack = QStackedWidget()
        root.addWidget(self.sub_stack, 1)

        # --- Subtab 0: Offline Library (Miraf SongBook table) ---
        lib_widget = QWidget()
        lib_layout = QVBoxLayout(lib_widget)
        lib_layout.setContentsMargins(0, 0, 0, 0)
        lib_layout.setSpacing(10)

        filter_card = Card()
        f_layout = QHBoxLayout(filter_card)
        f_layout.setContentsMargins(12, 10, 12, 10)
        f_layout.setSpacing(10)

        self.lib_search = QLineEdit()
        self.lib_search.setPlaceholderText("🔍 Filtrovat podle názvu, interpreta nebo textu…")
        self.lib_search.setClearButtonEnabled(True)
        self.lib_search.textChanged.connect(self._render_library_table)

        self.key_filter = QComboBox()
        self.key_filter.addItem("Všechny tóniny", "all")
        self.key_filter.currentIndexChanged.connect(self._render_library_table)

        self.source_filter = QComboBox()
        self.source_filter.addItem("Všechny zdroje", "all")
        self.source_filter.currentIndexChanged.connect(self._render_library_table)

        f_layout.addWidget(self.lib_search, 1)
        f_layout.addWidget(self.key_filter)
        f_layout.addWidget(self.source_filter)
        lib_layout.addWidget(filter_card)

        self.table = QTableWidget(0, 5)
        self.table.setObjectName("LibraryTable")
        self.table.setHorizontalHeaderLabels(["Název", "Interpret", "Tónina", "Zdroj", "Přidáno"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.cellClicked.connect(self._on_table_clicked)
        self.table.cellDoubleClicked.connect(self._on_table_clicked)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        lib_layout.addWidget(self.table, 1)

        self.lib_footer = QLabel("0 uložených písniček")
        self.lib_footer.setObjectName("MutedLabel")
        lib_layout.addWidget(self.lib_footer)

        self.sub_stack.addWidget(lib_widget)

        # --- Subtab 1: Online Search ---
        online_widget = QWidget()
        on_layout = QVBoxLayout(online_widget)
        on_layout.setContentsMargins(0, 0, 0, 0)
        on_layout.setSpacing(12)

        search_card = Card()
        sc_layout = QVBoxLayout(search_card)
        sc_layout.setContentsMargins(14, 12, 14, 12)
        sc_layout.setSpacing(8)

        s_row = QHBoxLayout()
        s_row.setSpacing(8)
        self.online_input = QLineEdit()
        self.online_input.setPlaceholderText("Zadejte název nebo interpreta (např. Kabát Pohoda, Oasis Wonderwall)…")
        self.online_input.returnPressed.connect(self._run_online_search)

        self.btn_online_search = QPushButton("🔍 Hledat")
        self.btn_online_search.setObjectName("PrimaryButton")
        self.btn_online_search.clicked.connect(self._run_online_search)

        self.btn_ug_browser = QPushButton("🎸 Hledat na Ultimate Guitar v prohlížeči")
        self.btn_ug_browser.clicked.connect(self._open_ug_browser)

        s_row.addWidget(self.online_input, 1)
        s_row.addWidget(self.btn_online_search)
        sc_layout.addLayout(s_row)

        info_row = QHBoxLayout()
        self.online_status = QLabel(
            "Prohledává ověřené weby: Ultimate Guitar, Velký zpěvník, GuitarTabs.cc (+ Písničky-Akordy & Supermusic)."
        )
        self.online_status.setObjectName("MutedLabel")
        self.online_status.setWordWrap(True)
        info_row.addWidget(self.online_status, 1)
        info_row.addWidget(self.btn_ug_browser)
        sc_layout.addLayout(info_row)
        on_layout.addWidget(search_card)

        self.online_scroll = QScrollArea()
        self.online_scroll.setWidgetResizable(True)
        self.online_results_container = QWidget()
        self.online_results_layout = QVBoxLayout(self.online_results_container)
        self.online_results_layout.setContentsMargins(0, 2, 0, 12)
        self.online_results_layout.setSpacing(8)
        self.online_results_layout.addStretch()
        self.online_scroll.setWidget(self.online_results_container)
        on_layout.addWidget(self.online_scroll, 1)

        self.sub_stack.addWidget(online_widget)
        self.main_stack.addWidget(browse_page)

        # =====================================================================
        # VIEW 1: Song Detail & Transposition Viewer
        # =====================================================================
        detail_page = QWidget()
        det_layout = QVBoxLayout(detail_page)
        det_layout.setContentsMargins(24, 16, 24, 16)
        det_layout.setSpacing(10)

        # Top control bar
        ctrl_card = Card()
        ctrl_vbox = QVBoxLayout(ctrl_card)
        ctrl_vbox.setContentsMargins(14, 10, 14, 10)
        ctrl_vbox.setSpacing(8)

        row_top = QHBoxLayout()
        row_top.setSpacing(8)
        self.btn_back = QPushButton("← Zpět")
        self.btn_back.clicked.connect(self._back_to_library)

        self.btn_youtube = QPushButton("▶️ YouTube")
        self.btn_youtube.setToolTip("Otevřít odpovídající video písničky na YouTube")
        self.btn_youtube.clicked.connect(self._open_song_youtube)

        self.btn_source_url = QPushButton("🌐 Zdroj")
        self.btn_source_url.setToolTip("Otevřít původní webovou stránku písničky")
        self.btn_source_url.clicked.connect(self._open_song_source)
        self.btn_source_url.setVisible(False)

        self.btn_toggle_chords = QPushButton("🎸 Akordy")
        self.btn_toggle_chords.setToolTip("Zobrazit / skrýt horní pruh s diagramy akordů")
        self.btn_toggle_chords.clicked.connect(self._toggle_chord_strip)

        self.btn_edit = QPushButton("✏️ Upravit")
        self.btn_edit.clicked.connect(self._edit_current_song)

        self.btn_copy_song = QPushButton("📋 Kopírovat")
        self.btn_copy_song.clicked.connect(self._copy_current_song)

        self.btn_export_txt = QPushButton("💾 Export")
        self.btn_export_txt.clicked.connect(self._export_current_song)

        self.btn_delete_song = QPushButton("🗑️")
        self.btn_delete_song.setToolTip("Smazat písničku")
        self.btn_delete_song.setObjectName("DangerButton")
        self.btn_delete_song.setFixedWidth(40)
        self.btn_delete_song.clicked.connect(self._delete_current_song)

        row_top.addWidget(self.btn_back)
        row_top.addWidget(self.btn_youtube)
        row_top.addWidget(self.btn_source_url)
        row_top.addWidget(self.btn_toggle_chords)
        row_top.addStretch()
        row_top.addWidget(self.btn_edit)
        row_top.addWidget(self.btn_copy_song)
        row_top.addWidget(self.btn_export_txt)
        row_top.addWidget(self.btn_delete_song)
        ctrl_vbox.addLayout(row_top)

        # Transposition + Notation + Font row
        row_play = QHBoxLayout()
        row_play.setSpacing(6)

        lbl_tr = QLabel("Transpozice:")
        lbl_tr.setObjectName("SectionLabel")
        self.btn_tr_down = QPushButton("−1")
        self.btn_tr_down.setFixedWidth(40)
        self.btn_tr_down.clicked.connect(lambda: self._change_transpose(-1))

        self.lbl_tr_val = QLabel("0")
        self.lbl_tr_val.setObjectName("PlatformBadge")
        self.lbl_tr_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_tr_val.setFixedWidth(42)

        self.btn_tr_up = QPushButton("+1")
        self.btn_tr_up.setFixedWidth(40)
        self.btn_tr_up.clicked.connect(lambda: self._change_transpose(1))

        self.btn_tr_reset = QPushButton("Reset")
        self.btn_tr_reset.clicked.connect(lambda: self._set_transpose(0))

        self.notation_combo = QComboBox()
        self.notation_combo.addItem("České (H / Ami)", "cz")
        self.notation_combo.addItem("Mezinárodní (B / Am)", "intl")
        self.notation_combo.currentIndexChanged.connect(self._on_notation_changed)

        self.btn_font_minus = QPushButton("A−")
        self.btn_font_minus.setFixedWidth(40)
        self.btn_font_minus.clicked.connect(lambda: self._change_font(-2))

        self.btn_font_plus = QPushButton("A+")
        self.btn_font_plus.setFixedWidth(40)
        self.btn_font_plus.clicked.connect(lambda: self._change_font(2))

        row_play.addWidget(lbl_tr)
        row_play.addWidget(self.btn_tr_down)
        row_play.addWidget(self.lbl_tr_val)
        row_play.addWidget(self.btn_tr_up)
        row_play.addWidget(self.btn_tr_reset)
        row_play.addSpacing(8)
        row_play.addWidget(self.notation_combo)
        row_play.addStretch()
        row_play.addWidget(self.btn_font_minus)
        row_play.addWidget(self.btn_font_plus)
        ctrl_vbox.addLayout(row_play)

        # Autoposun bar
        row_auto = QHBoxLayout()
        row_auto.setSpacing(8)

        self.btn_autoscroll = QPushButton("▶ Autoposun")
        self.btn_autoscroll.setObjectName("PrimaryButton")
        self.btn_autoscroll.clicked.connect(self._toggle_autoscroll)

        self.btn_scroll_top = QPushButton("⏮")
        self.btn_scroll_top.setFixedWidth(36)
        self.btn_scroll_top.setToolTip("Skočit na začátek písničky")
        self.btn_scroll_top.clicked.connect(self._scroll_to_top)

        lbl_spd = QLabel("Rychlost:")
        lbl_spd.setObjectName("MutedLabel")

        self.btn_spd_down = QPushButton("−")
        self.btn_spd_down.setFixedWidth(30)
        self.btn_spd_down.clicked.connect(lambda: self.speed_slider.setValue(max(1, self.speed_slider.value() - 1)))

        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(1, 20)
        self.speed_slider.setValue(5)
        self.speed_slider.setFixedWidth(130)
        self.speed_slider.valueChanged.connect(self._on_speed_changed)

        self.btn_spd_up = QPushButton("+")
        self.btn_spd_up.setFixedWidth(30)
        self.btn_spd_up.clicked.connect(lambda: self.speed_slider.setValue(min(20, self.speed_slider.value() + 1)))

        self.lbl_speed_val = QLabel("5 / 20")
        self.lbl_speed_val.setObjectName("MutedLabel")
        self.lbl_speed_val.setFixedWidth(48)

        self.btn_auto_settings = QPushButton("⚙️ Nastavení posunu")
        self.btn_auto_settings.clicked.connect(self._toggle_autoscroll_settings)

        row_auto.addWidget(self.btn_autoscroll)
        row_auto.addWidget(self.btn_scroll_top)
        row_auto.addSpacing(6)
        row_auto.addWidget(lbl_spd)
        row_auto.addWidget(self.btn_spd_down)
        row_auto.addWidget(self.speed_slider)
        row_auto.addWidget(self.btn_spd_up)
        row_auto.addWidget(self.lbl_speed_val)
        row_auto.addStretch()
        row_auto.addWidget(self.btn_auto_settings)
        ctrl_vbox.addLayout(row_auto)

        # Collapsible Autoposun Settings panel
        self.autoscroll_settings_box = QFrame()
        self.autoscroll_settings_box.setStyleSheet(
            "QFrame { background-color: #11151E; border: 1px solid #262E42; border-radius: 8px; }"
        )
        self.autoscroll_settings_box.setVisible(False)
        as_row = QHBoxLayout(self.autoscroll_settings_box)
        as_row.setContentsMargins(12, 8, 12, 8)
        as_row.setSpacing(14)

        lbl_delay = QLabel("Zpoždění startu:")
        lbl_delay.setObjectName("MutedLabel")
        self.delay_combo = QComboBox()
        self.delay_combo.addItem("Okamžitě (0 s)", 0)
        self.delay_combo.addItem("3 sekundy", 3)
        self.delay_combo.addItem("5 sekund", 5)
        self.delay_combo.addItem("10 sekund", 10)
        self.delay_combo.setCurrentIndex(1)  # 3s default

        self.chk_pause_on_wheel = QCheckBox("Pauza při ručním posunu")
        self.chk_pause_on_wheel.setChecked(True)

        self.chk_stop_at_end = QCheckBox("Zastavit na konci")
        self.chk_stop_at_end.setChecked(True)

        as_row.addWidget(lbl_delay)
        as_row.addWidget(self.delay_combo)
        as_row.addWidget(self.chk_pause_on_wheel)
        as_row.addWidget(self.chk_stop_at_end)
        as_row.addStretch()
        ctrl_vbox.addWidget(self.autoscroll_settings_box)

        det_layout.addWidget(ctrl_card)

        # Song title + key strip
        info_strip = QHBoxLayout()
        self.detail_title_lbl = QLabel("")
        self.detail_title_lbl.setObjectName("PageTitle")
        self.detail_key_badge = QLabel("")
        self.detail_key_badge.setObjectName("GifHintBadge")
        info_strip.addWidget(self.detail_title_lbl, 1)
        info_strip.addWidget(self.detail_key_badge)
        det_layout.addLayout(info_strip)

        # Top horizontal Guitar Chord Diagrams strip
        self.chord_strip_scroll = QScrollArea()
        self.chord_strip_scroll.setWidgetResizable(True)
        self.chord_strip_scroll.setFixedHeight(148)
        self.chord_strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chord_strip_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chord_strip_container = QWidget()
        self.chord_strip_container.setStyleSheet("background: transparent;")
        self.chord_strip_layout = QHBoxLayout(self.chord_strip_container)
        self.chord_strip_layout.setContentsMargins(0, 2, 0, 4)
        self.chord_strip_layout.setSpacing(10)
        self.chord_strip_layout.addStretch()
        self.chord_strip_scroll.setWidget(self.chord_strip_container)
        det_layout.addWidget(self.chord_strip_scroll)

        # Main scrollable song lyrics viewer with chord hover popups
        self.song_viewer = SongTextBrowser()
        self.song_viewer.setMinimumHeight(200)
        self.song_viewer.setStyleSheet(
            "QTextBrowser { background-color: #131722; border: 1px solid #242B3D; border-radius: 12px; padding: 16px; }"
        )
        self.song_viewer.highlighted.connect(self._on_chord_hovered)
        self.song_viewer.manual_scrolled.connect(self._on_manual_scroll)
        det_layout.addWidget(self.song_viewer, 1)

        self.main_stack.addWidget(detail_page)
        self._switch_subtab(0)

    # ------------------------------------------------------------------
    # Subtab switching & Offline Library
    # ------------------------------------------------------------------
    def _switch_subtab(self, idx: int) -> None:
        self.sub_stack.setCurrentIndex(idx)
        for btn, selected in ((self.btn_tab_lib, idx == 0), (self.btn_tab_online, idx == 1)):
            btn.setProperty("selected", "true" if selected else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def refresh_library(self) -> None:
        self._songs = self.db.list_songs()
        self._rebuild_filter_combos()
        self._render_library_table()

    def _rebuild_filter_combos(self) -> None:
        cur_key = str(self.key_filter.currentData() or "all")
        cur_src = str(self.source_filter.currentData() or "all")

        keys = sorted({s.key for s in self._songs if s.key and s.key != "—"})
        sources = sorted({s.source for s in self._songs if s.source})

        self.key_filter.blockSignals(True)
        self.key_filter.clear()
        self.key_filter.addItem("Všechny tóniny", "all")
        for k in keys:
            self.key_filter.addItem(f"Tónina: {k}", k)
        idx_k = self.key_filter.findData(cur_key)
        self.key_filter.setCurrentIndex(max(0, idx_k))
        self.key_filter.blockSignals(False)

        self.source_filter.blockSignals(True)
        self.source_filter.clear()
        self.source_filter.addItem("Všechny zdroje", "all")
        for src in sources:
            self.source_filter.addItem(src, src)
        idx_s = self.source_filter.findData(cur_src)
        self.source_filter.setCurrentIndex(max(0, idx_s))
        self.source_filter.blockSignals(False)

    def _render_library_table(self) -> None:
        q = self.lib_search.text().strip().lower()
        kf = str(self.key_filter.currentData() or "all")
        sf = str(self.source_filter.currentData() or "all")

        filtered = []
        for s in self._songs:
            if kf != "all" and s.key != kf:
                continue
            if sf != "all" and s.source != sf:
                continue
            if q and (q not in s.title.lower() and q not in s.artist.lower() and q not in s.content.lower()):
                continue
            filtered.append(s)

        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(filtered))
        for row, song in enumerate(filtered):
            it_title = QTableWidgetItem(f"🎵  {song.title}")
            it_title.setData(Qt.ItemDataRole.UserRole, song.id)
            it_artist = QTableWidgetItem(song.artist or "—")
            it_key = QTableWidgetItem(song.key or "—")
            it_key.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_source = QTableWidgetItem(song.source)
            it_date = QTableWidgetItem(song.created_at)

            self.table.setItem(row, 0, it_title)
            self.table.setItem(row, 1, it_artist)
            self.table.setItem(row, 2, it_key)
            self.table.setItem(row, 3, it_source)
            self.table.setItem(row, 4, it_date)
            self.table.setRowHeight(row, 36)

        self.table.setSortingEnabled(True)
        self.lib_footer.setText(f"Zobrazeno {len(filtered)} z {len(self._songs)} uložených písniček")

    def _on_table_clicked(self, row: int, _col: int) -> None:
        item = self.table.item(row, 0)
        if not item:
            return
        song_id = item.data(Qt.ItemDataRole.UserRole)
        if song_id is not None:
            song = self.db.get_song(int(song_id))
            if song:
                self.open_song(song)

    # ------------------------------------------------------------------
    # Manual Add & Import
    # ------------------------------------------------------------------
    def _add_song_manual(self) -> None:
        dlg = SongEditorDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            title, artist, key, content = dlg.get_values()
            saved = self.db.add_song(title=title, artist=artist, content=content, key=key, source="Ruční")
            self.refresh_library()
            self.open_song(saved)

    def _import_song_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Importovat písničku (.txt / .cho)",
            "",
            "Zpěvník (*.txt *.cho *.chopro *.crd);;Všechny soubory (*.*)",
        )
        if not file_path:
            return
        try:
            saved = self.db.import_text_file(file_path)
            self.refresh_library()
            self.open_song(saved)
        except Exception as exc:
            QMessageBox.critical(self, "Chyba importu", str(exc))

    # ------------------------------------------------------------------
    # Online Search & Download
    # ------------------------------------------------------------------
    def _open_ug_browser(self) -> None:
        q = self.online_input.text().strip()
        url = (
            f"https://www.ultimate-guitar.com/search.php?search_type=title&value={quote_plus(q)}"
            if q
            else "https://www.ultimate-guitar.com/"
        )
        webbrowser.open(url)

    def _run_online_search(self) -> None:
        q = self.online_input.text().strip()
        if not q:
            QMessageBox.information(self, "Zadejte hledaný výraz", "Napište název písničky nebo interpreta.")
            return

        self.btn_online_search.setEnabled(False)
        self.online_status.setText(f"🔍 Hledám „{q}“ na českých i zahraničních webech…")
        self._clear_online_results()

        self._search_worker = SimpleWorkerThread(search_songs_online, q, parent=self)
        self._search_worker.finished_ok.connect(self._on_online_results)
        self._search_worker.failed.connect(self._on_online_error)
        self._search_worker.start()

    def _clear_online_results(self) -> None:
        while self.online_results_layout.count() > 1:
            item = self.online_results_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _on_online_results(self, results: list[OnlineSongResult]) -> None:
        self.btn_online_search.setEnabled(True)
        self._clear_online_results()

        if not results:
            self.online_status.setText("Nebyly nalezeny žádné výsledky. Zkuste jiný dotaz nebo tlačítko Ultimate Guitar v prohlížeči.")
            return

        self.online_status.setText(f"✅ Nalezeno {len(results)} výsledků (seřazeno od nejlepší shody).")
        for hit in results:
            card = self._build_online_result_card(hit)
            self.online_results_layout.insertWidget(self.online_results_layout.count() - 1, card)

    def _on_online_error(self, err: str) -> None:
        self.btn_online_search.setEnabled(True)
        self.online_status.setText(f"❌ Chyba vyhledávání: {err}")

    def _build_online_result_card(self, hit: OnlineSongResult) -> QFrame:
        card = Card()
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(10)

        info_col = QVBoxLayout()
        info_col.setSpacing(3)

        top_line = QHBoxLayout()
        top_line.setSpacing(8)
        title_lbl = QLabel(f"{hit.title}" + (f" — {hit.artist}" if hit.artist else ""))
        title_lbl.setStyleSheet("font-size: 13.5px; font-weight: 600; color: #F8FAFC; background: transparent;")
        top_line.addWidget(title_lbl)

        if hit.is_recommended:
            rec = QLabel("★ Nejlepší verze")
            rec.setObjectName("GifHintBadge")
            top_line.addWidget(rec)
        top_line.addStretch()

        meta_parts = [hit.source]
        if hit.rating > 0:
            meta_parts.append(f"Hodnocení {hit.rating:.1f}/5 ({hit.votes}×)")
        meta_lbl = QLabel("  •  ".join(meta_parts))
        meta_lbl.setObjectName("MutedLabel")

        info_col.addLayout(top_line)
        info_col.addWidget(meta_lbl)

        btn_dl = QPushButton("⬇️ Stáhnout do knihovny")
        btn_dl.setObjectName("PrimaryButton")
        btn_dl.clicked.connect(lambda _c=False, h=hit, b=btn_dl: self._download_online_song(h, b, copy_only=False))

        btn_copy = QPushButton("📋 Zkopírovat")
        btn_copy.clicked.connect(lambda _c=False, h=hit, b=btn_copy: self._download_online_song(h, b, copy_only=True))

        btn_open = QPushButton("🔗 Otevřít")
        btn_open.clicked.connect(lambda _c=False, u=hit.url: webbrowser.open(u))

        row.addLayout(info_col, 1)
        row.addWidget(btn_dl)
        row.addWidget(btn_copy)
        row.addWidget(btn_open)
        return card

    def _download_online_song(self, hit: OnlineSongResult, btn: QPushButton, copy_only: bool) -> None:
        orig_text = btn.text()
        btn.setEnabled(False)
        btn.setText("⏳ Stahuji…")
        self.online_status.setText(f"Stahuji „{hit.title}“ z {hit.source}…")

        worker = SimpleWorkerThread(download_song_chordpro, hit, parent=self)

        def _ok(payload: tuple[str, str]) -> None:
            chordpro, key = payload
            btn.setEnabled(True)
            btn.setText(orig_text)
            if copy_only:
                plain = render_chordpro_to_plain(chordpro, 0, self._notation)
                clip = QGuiApplication.clipboard()
                if clip:
                    clip.setText(plain)
                self.online_status.setText(f"📋 Text písničky „{hit.title}“ zkopírován do schránky!")
            else:
                saved = self.db.add_song(
                    title=hit.title,
                    artist=hit.artist,
                    content=chordpro,
                    key=key,
                    source=hit.source,
                    source_url=hit.url,
                )
                self.refresh_library()
                self.online_status.setText(f"✅ Uloženo do knihovny: {saved.title} (tónina {saved.key})")
                self.open_song(saved)

        def _err(msg: str) -> None:
            btn.setEnabled(True)
            btn.setText(orig_text)
            self.online_status.setText(f"❌ Stažení selhalo: {msg}")
            QMessageBox.warning(self, "Chyba stahování písničky", msg)

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        self._download_worker = worker
        worker.start()

    # ------------------------------------------------------------------
    # Song Viewer, Chord Diagrams, Autoscroller & Transposition
    # ------------------------------------------------------------------
    def open_song(self, song: SongRecord) -> None:
        self._stop_autoscroll()
        self._chord_popup.hide()
        self._current_song = song
        self.main_stack.setCurrentIndex(1)
        self._render_current_song()
        self._scroll_to_top()

    def _back_to_library(self) -> None:
        self._stop_autoscroll()
        self._chord_popup.hide()
        self.main_stack.setCurrentIndex(0)
        self._switch_subtab(0)
        self.refresh_library()

    def _render_chord_strip(self, song: SongRecord) -> None:
        while self.chord_strip_layout.count() > 1:
            item = self.chord_strip_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        unique_chords = extract_unique_chords(song.content, song.transpose_offset, self._notation)
        if not unique_chords:
            self.chord_strip_scroll.setVisible(False)
            return

        for chord in unique_chords:
            lbl = QLabel()
            lbl.setPixmap(render_chord_diagram_pixmap(chord, notation=self._notation, width=106, height=126))
            lbl.setToolTip(f"Akord {chord}")
            lbl.setStyleSheet("background: transparent;")
            self.chord_strip_layout.insertWidget(self.chord_strip_layout.count() - 1, lbl)

        self.chord_strip_scroll.setVisible(self._show_chord_strip)

    def _toggle_chord_strip(self) -> None:
        self._show_chord_strip = not self._show_chord_strip
        if self._current_song:
            has_chords = self.chord_strip_layout.count() > 1
            self.chord_strip_scroll.setVisible(self._show_chord_strip and has_chords)

    def _on_chord_hovered(self, url: QUrl) -> None:
        if url.isEmpty() or url.scheme() != "chord":
            self._chord_popup.hide()
            return
        # Use raw path + unquote so URL-encoded '#' (%23) in G#, G#mi, F#m7 is preserved!
        chord_name = unquote(url.path(QUrl.ComponentFormattingOption.FullyEncoded)).strip()
        if chord_name:
            self._chord_popup.show_chord(chord_name, self._notation, QCursor.pos())

    def _open_song_youtube(self) -> None:
        if not self._current_song:
            return
        q = f"{self._current_song.artist} {self._current_song.title}".strip()
        webbrowser.open(f"https://www.youtube.com/results?search_query={quote_plus(q)}")

    def _open_song_source(self) -> None:
        if self._current_song and self._current_song.source_url:
            webbrowser.open(self._current_song.source_url)

    def _toggle_autoscroll_settings(self) -> None:
        self.autoscroll_settings_box.setVisible(not self.autoscroll_settings_box.isVisible())

    def _on_speed_changed(self, value: int) -> None:
        self.lbl_speed_val.setText(f"{value} / 20")

    def _scroll_to_top(self) -> None:
        self.song_viewer.verticalScrollBar().setValue(0)
        self._autoscroll_accum = 0.0

    def _toggle_autoscroll(self) -> None:
        if self._autoscroll_active or self._countdown_timer.isActive():
            self._stop_autoscroll()
            return

        delay = int(self.delay_combo.currentData() or 0)
        if delay > 0:
            self._countdown_remaining = delay
            self.btn_autoscroll.setText(f"⏳ Start za {delay} s…")
            self._countdown_timer.start()
        else:
            self._start_autoscroll_now()

    def _on_countdown_tick(self) -> None:
        self._countdown_remaining -= 1
        if self._countdown_remaining <= 0:
            self._countdown_timer.stop()
            self._start_autoscroll_now()
        else:
            self.btn_autoscroll.setText(f"⏳ Start za {self._countdown_remaining} s…")

    def _start_autoscroll_now(self) -> None:
        self._autoscroll_active = True
        self._autoscroll_accum = 0.0
        self.btn_autoscroll.setText("⏸ Pauza")
        self._autoscroll_timer.start()

    def _stop_autoscroll(self) -> None:
        self._countdown_timer.stop()
        self._autoscroll_timer.stop()
        self._autoscroll_active = False
        self._countdown_remaining = 0
        self.btn_autoscroll.setText("▶ Autoposun")

    def _on_manual_scroll(self) -> None:
        self._chord_popup.hide()
        if self._autoscroll_active and self.chk_pause_on_wheel.isChecked():
            self._stop_autoscroll()

    def _on_autoscroll_tick(self) -> None:
        bar = self.song_viewer.verticalScrollBar()
        if bar.value() >= bar.maximum():
            if self.chk_stop_at_end.isChecked():
                self._stop_autoscroll()
            return
        # Speed 1..20 -> ~8 px/s (very slow ballad) up to ~115 px/s (fast rock)
        px_per_tick = 0.32 + (self.speed_slider.value() - 1) * 0.23
        self._autoscroll_accum += px_per_tick
        if self._autoscroll_accum >= 1.0:
            step = int(self._autoscroll_accum)
            self._autoscroll_accum -= step
            bar.setValue(min(bar.maximum(), bar.value() + step))

    def hideEvent(self, event) -> None:  # noqa: N802
        self._stop_autoscroll()
        self._chord_popup.hide()
        super().hideEvent(event)

    def _render_current_song(self) -> None:
        song = self._current_song
        if not song:
            return
        # Preserve vertical scroll position when transposing or resizing font
        saved_scroll = self.song_viewer.verticalScrollBar().value()

        has_source_url = bool(song.source_url and song.source_url.startswith(("http://", "https://")))
        self.btn_source_url.setVisible(has_source_url)
        if has_source_url:
            self.btn_source_url.setToolTip(f"Otevřít zdrojovou stránku ({song.source or song.source_url})")

        offset = song.transpose_offset
        sign = f"+{offset}" if offset > 0 else str(offset)
        self.lbl_tr_val.setText(sign)

        header_txt = song.title + (f"  —  {song.artist}" if song.artist else "")
        self.detail_title_lbl.setText(header_txt)

        if song.key and song.key != "—":
            transposed_key = transpose_chord(song.key, offset, self._notation)
            if offset != 0:
                self.detail_key_badge.setText(f"Tónina: {song.key} → {transposed_key}")
            else:
                self.detail_key_badge.setText(f"Tónina: {transposed_key}")
            self.detail_key_badge.setVisible(True)
        else:
            self.detail_key_badge.setVisible(False)

        self._render_chord_strip(song)

        html_doc = render_chordpro_to_html(
            song.content,
            transpose_offset=offset,
            notation=self._notation,
            font_size=self._font_size,
        )
        self.song_viewer.setHtml(html_doc)
        self.song_viewer.verticalScrollBar().setValue(saved_scroll)

    def _change_transpose(self, delta: int) -> None:
        if not self._current_song:
            return
        new_off = self._current_song.transpose_offset + delta
        if new_off > 11:
            new_off -= 12
        elif new_off < -11:
            new_off += 12
        self._set_transpose(new_off)

    def _set_transpose(self, offset: int) -> None:
        if not self._current_song:
            return
        self._current_song.transpose_offset = offset
        if self._current_song.id is not None:
            self.db.update_transpose(self._current_song.id, offset)
        self._render_current_song()

    def _on_notation_changed(self) -> None:
        self._notation = str(self.notation_combo.currentData() or "cz")
        self._render_current_song()

    def _change_font(self, delta: int) -> None:
        self._font_size = max(10, min(28, self._font_size + delta))
        self._render_current_song()

    def _edit_current_song(self) -> None:
        if not self._current_song or self._current_song.id is None:
            return
        dlg = SongEditorDialog(song=self._current_song, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            title, artist, key, content = dlg.get_values()
            updated = self.db.update_song(
                self._current_song.id,
                title=title,
                artist=artist,
                content=content,
                key=key,
                transpose_offset=self._current_song.transpose_offset,
            )
            if updated:
                self._current_song = updated
                self._render_current_song()

    def _copy_current_song(self) -> None:
        if not self._current_song:
            return
        plain = render_chordpro_to_plain(
            self._current_song.content,
            self._current_song.transpose_offset,
            self._notation,
        )
        header = f"{self._current_song.title}" + (f" - {self._current_song.artist}" if self._current_song.artist else "")
        clip = QGuiApplication.clipboard()
        if clip:
            clip.setText(f"{header}\n\n{plain}")
        QMessageBox.information(self, "Zkopírováno", "Text písničky s aktuálně transponovanými akordy byl zkopírován do schránky.")

    def _export_current_song(self) -> None:
        if not self._current_song:
            return
        default_name = sanitize_filename(
            f"{self._current_song.artist} - {self._current_song.title}"
            if self._current_song.artist
            else self._current_song.title
        )
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Exportovat písničku (.txt)",
            str(self.config.output_path / f"{default_name}.txt"),
            "Textový soubor (*.txt)",
        )
        if not target:
            return
        plain = render_chordpro_to_plain(
            self._current_song.content,
            self._current_song.transpose_offset,
            self._notation,
        )
        header = f"{self._current_song.title}" + (f" - {self._current_song.artist}" if self._current_song.artist else "")
        Path(target).write_text(f"{header}\n\n{plain}\n", encoding="utf-8")
        QMessageBox.information(self, "Export hotov", f"Písnička byla uložena do:\n{target}")

    def _delete_current_song(self) -> None:
        if not self._current_song or self._current_song.id is None:
            return
        confirm = QMessageBox.question(
            self,
            "Smazat písničku",
            f"Opravdu chcete smazat písničku „{self._current_song.title}“ ze Zpěvníku?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self.db.delete_song(self._current_song.id)
            self._current_song = None
            self._back_to_library()
