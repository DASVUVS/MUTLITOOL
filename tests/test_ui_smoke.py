"""Offscreen PySide6 GUI smoke tests."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from multitool.config import AppConfig
from multitool.ui.main_window import MainWindow
from multitool.ui.theme import DARK_STYLESHEET


def test_main_window_and_pages_smoke(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(DARK_STYLESHEET)

    cfg = AppConfig(output_dir=str(tmp_path / "out"), auto_check_updates=False)
    win = MainWindow(config=cfg, check_updates_on_start=False)

    # Switch across all 7 pages (Converter, Downloader, GIF, IG Clips, SongBook, Library, Settings)
    for idx in range(7):
        win.switch_page(idx)
        assert win.stack.currentIndex() == idx

    # Test DownloaderPage recommended MP4 (video) and MP3 (audio) labels + clean data
    assert "★ MP4" in win.downloader_page.format_combo.itemText(0)
    assert win.downloader_page.format_combo.itemData(0) == "mp4"
    assert "★ Nejlepší" in win.downloader_page.quality_combo.itemText(0)
    win.downloader_page.mode_combo.setCurrentIndex(1)  # audio
    assert "★ MP3" in win.downloader_page.format_combo.itemText(0)
    assert win.downloader_page.format_combo.itemData(0) == "mp3"

    # Test NoWheelChangeFilter prevents wheel event from changing QComboBox selection
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from multitool.ui.widgets import NoWheelChangeFilter

    wheel_filter = NoWheelChangeFilter(app)
    app.installEventFilter(wheel_filter)
    combo = win.downloader_page.format_combo
    combo.setCurrentIndex(0)
    wheel_evt = QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    app.sendEvent(combo, wheel_evt)
    assert combo.currentIndex() == 0
    app.removeEventFilter(wheel_filter)

    # Test LibraryPage with a real file in Grid & List views
    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), (0, 128, 255)).save(out_dir / "demo.png")
    win.library_page.refresh()
    assert len(win.library_page._visible_entries) == 1
    win.library_page._set_view_mode("list")
    assert win.library_page.table.rowCount() == 1
    win.library_page._set_view_mode("grid")
    win.library_page._stop_thumb_worker()

    # Test ConverterPage smart format loading + ★ recommendation
    sample_png = tmp_path / "icon.png"
    Image.new("RGB", (64, 64), (255, 0, 0)).save(sample_png)
    win.converter_page.add_files([str(sample_png)])
    assert win.converter_page.format_combo.isEnabled()
    assert win.converter_page.btn_convert.isEnabled()
    assert "★" in win.converter_page.format_combo.itemText(0)
    targets = [win.converter_page.format_combo.itemData(i) for i in range(win.converter_page.format_combo.count())]
    assert "jpg" in targets and "ico" in targets and "pdf" in targets
    assert "mp3" not in targets

    # Test GifPage switching between local and URL mode + ★ labels
    assert "★ 15 fps" in win.gif_page.fps_combo.currentText()
    assert "★ 480 px" in win.gif_page.width_combo.currentText()
    win.gif_page._switch_source_mode("url")
    assert win.gif_page.input_stack.currentIndex() == 1
    win.gif_page.url_format_combo.setCurrentIndex(0)  # gif
    assert not win.gif_page.gif_menu_card.isHidden()
    win.gif_page.url_format_combo.setCurrentIndex(1)  # mp4
    assert win.gif_page.gif_menu_card.isHidden()

    # Window icon and sidebar logo loaded
    assert not win.windowIcon().isNull()
    assert win.brand_icon_lbl.pixmap() is not None and not win.brand_icon_lbl.pixmap().isNull()
    assert win.collapsed_icon_lbl.pixmap() is not None and not win.collapsed_icon_lbl.pixmap().isNull()

    # Update button exists and sidebar collapses/expands cleanly
    assert "Aktualizace" in win.btn_update.text()
    assert win.sidebar.width() == 248
    assert not win.header_expanded.isHidden()
    assert win.header_collapsed.isHidden()
    win.toggle_sidebar()
    assert win.sidebar.width() == 68
    assert win.header_expanded.isHidden()
    assert not win.header_collapsed.isHidden()
    assert not win.btn_update.icon().isNull()
    assert win.btn_update.text() == ""
    win.toggle_sidebar()
    assert win.sidebar.width() == 248

    # Responsive reflow in GifPage & DownloaderPage
    win.gif_page.resize(600, 700)
    win.gif_page._apply_responsive_layout()
    assert win.gif_page._is_narrow is True
    win.gif_page.resize(900, 700)
    win.gif_page._apply_responsive_layout()
    assert win.gif_page._is_narrow is False

    win.downloader_page.resize(600, 700)
    win.downloader_page._apply_responsive_layout()
    assert win.downloader_page._is_narrow is True

    win.close()
