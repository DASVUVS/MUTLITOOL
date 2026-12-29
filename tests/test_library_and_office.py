"""Tests for new v1.1.0 features: open_folder fix, MP3 format normalization, Office->PDF, and Knihovna."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from multitool.core.converter import FileCategory, detect_category, get_supported_targets
from multitool.core.downloader import normalize_format
from multitool.core.office_converter import convert_office_to_pdf
from multitool.ui.pages.library_page import filter_and_sort_entries, scan_library_folder
from multitool.utils import file_utils


def test_open_folder_on_windows_uses_explorer_not_startfile(tmp_path: Path) -> None:
    target = tmp_path / "MultiTool"
    assert not target.exists()

    with (
        patch.object(file_utils.sys, "platform", "win32"),
        patch.object(file_utils.subprocess, "Popen") as mock_popen,
    ):
        file_utils.open_folder(target)

    assert target.is_dir()
    mock_popen.assert_called_once_with(["explorer.exe", os.path.abspath(str(target))])

    # Test selecting a file with spaces passes "/select," and norm_path separately
    sample_file = target / "Grafix - Drift Away.mp3"
    sample_file.write_bytes(b"123")
    with (
        patch.object(file_utils.sys, "platform", "win32"),
        patch.object(file_utils.subprocess, "Popen") as mock_popen2,
    ):
        file_utils.open_in_file_explorer(sample_file, fallback_dir=target)
    mock_popen2.assert_called_once_with(
        ["explorer.exe", "/select,", os.path.normpath(os.path.abspath(str(sample_file)))]
    )


def test_normalize_format_strips_star_and_description() -> None:
    assert normalize_format("★ MP3 (doporučeno)") == "mp3"
    assert normalize_format("M4A (AAC)") == "m4a"
    assert normalize_format("WAV (bezztrátový)") == "wav"
    assert normalize_format(".MP3") == "mp3"


def test_office_category_detection_and_missing_suite_error(tmp_path: Path) -> None:
    for ext in (".pptx", ".ppt", ".docx", ".doc", ".xlsx", ".xls"):
        assert detect_category(f"report{ext}") == FileCategory.OFFICE
        assert get_supported_targets(f"report{ext}") == ["pdf"]

    fake_pptx = tmp_path / "slides.pptx"
    fake_pptx.write_bytes(b"fake")
    with (
        patch("multitool.core.office_converter._convert_via_windows_com", return_value=False),
        patch("multitool.core.office_converter.find_libreoffice", return_value=None),
    ):
        with pytest.raises(RuntimeError, match="Microsoft Office.*LibreOffice"):
            convert_office_to_pdf(fake_pptx, tmp_path / "out")


def test_library_scan_filter_and_sort(tmp_path: Path) -> None:
    f_img = tmp_path / "b_photo.png"
    Image.new("RGB", (40, 40), (10, 200, 100)).save(f_img)
    f_aud = tmp_path / "a_song.mp3"
    f_aud.write_bytes(b"\x00" * 5000)
    f_doc = tmp_path / "c_report.pdf"
    f_doc.write_bytes(b"\x00" * 1000)

    now = time.time()
    os.utime(f_img, (now - 300, now - 300))
    os.utime(f_aud, (now - 100, now - 100))
    os.utime(f_doc, (now - 200, now - 200))

    entries = scan_library_folder(tmp_path)
    assert len(entries) == 3

    # Sort newest -> oldest
    assert [e.name for e in filter_and_sort_entries(entries, "all", "newest")] == [
        "a_song.mp3", "c_report.pdf", "b_photo.png",
    ]
    assert [e.name for e in filter_and_sort_entries(entries, "all", "oldest")] == [
        "b_photo.png", "c_report.pdf", "a_song.mp3",
    ]
    # Sort largest / smallest
    assert filter_and_sort_entries(entries, "all", "largest")[0].name == "a_song.mp3"
    assert filter_and_sort_entries(entries, "all", "smallest")[0].name == "b_photo.png"
    # Sort name
    assert [e.name for e in filter_and_sort_entries(entries, "all", "name")] == [
        "a_song.mp3", "b_photo.png", "c_report.pdf",
    ]
    # Filter by kind & search
    assert [e.name for e in filter_and_sort_entries(entries, "audio", "newest")] == ["a_song.mp3"]
    assert [e.name for e in filter_and_sort_entries(entries, "document", "newest")] == ["c_report.pdf"]
    assert [e.name for e in filter_and_sort_entries(entries, "all", "newest", "photo")] == ["b_photo.png"]
