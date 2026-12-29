"""Unit tests for downloader helpers, file utilities, and updater logic."""

from __future__ import annotations

import pytest

from multitool.core.downloader import build_ydl_format_selector, detect_platform
from multitool.core.updater import compare_versions
from multitool.utils.file_utils import format_duration, format_size, parse_time_to_seconds, sanitize_filename


def test_platform_detection() -> None:
    assert detect_platform("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "YouTube"
    assert detect_platform("https://youtu.be/dQw4w9WgXcQ") == "YouTube"
    assert detect_platform("https://x.com/user/status/12345") == "Twitter / X"
    assert detect_platform("https://twitter.com/user/status/12345") == "Twitter / X"
    assert detect_platform("https://www.instagram.com/reel/ABC123/") == "Instagram"
    assert detect_platform("https://www.tiktok.com/@creator/video/98765") == "TikTok"
    assert detect_platform("https://media.tenor.com/abc.gif") == "GIF / Média"


def test_format_selector_generation() -> None:
    assert build_ydl_format_selector("audio", "best", "mp3") == "bestaudio/best"
    sel_1080 = build_ydl_format_selector("video", "1080", "mp4")
    assert "[height<=1080]" in sel_1080
    assert "[ext=mp4]" in sel_1080
    sel_vo = build_ydl_format_selector("video_only", "720", "webm")
    assert "bestvideo[height<=720]" in sel_vo


def test_time_parsing_and_file_helpers() -> None:
    assert parse_time_to_seconds("") is None
    assert parse_time_to_seconds("12.5") == 12.5
    assert parse_time_to_seconds("01:30") == 90.0
    assert parse_time_to_seconds("01:02:03.5") == 3723.5
    with pytest.raises(ValueError):
        parse_time_to_seconds("01:75")

    assert sanitize_filename('video: "test"/<1>*?.mp4') == "video_ _test___1___.mp4"
    assert format_duration(125) == "02:05"
    assert format_size(1536) == "1.5 KB"


def test_updater_version_comparison() -> None:
    assert compare_versions("1.0.0", "1.0.1") is True
    assert compare_versions("1.0.0", "v1.2.0") is True
    assert compare_versions("1.2.0", "1.2.0") is False
    assert compare_versions("2.0.0", "1.9.9") is False
