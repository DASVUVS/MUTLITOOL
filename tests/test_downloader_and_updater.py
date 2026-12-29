"""Unit tests for downloader helpers, file utilities, and standalone .exe updater logic."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from multitool.core import updater
from multitool.core.downloader import build_ydl_format_selector, detect_platform
from multitool.core.updater import (
    _is_commit_newer,
    build_windows_exe_updater_script,
    compare_versions,
)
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


def test_updater_version_and_commit_comparison() -> None:
    assert compare_versions("1.0.0", "1.0.1") is True
    assert compare_versions("1.0.0", "v1.2.0") is True
    assert compare_versions("1.2.0", "1.2.0") is False
    assert compare_versions("2.0.0", "1.9.9") is False

    assert _is_commit_newer("abc1234", "abc1234567890") is False
    assert _is_commit_newer("abc1234567890", "abc1234") is False
    assert _is_commit_newer("abc1234", "def5678") is True
    assert _is_commit_newer("dev", "def5678") is True


def test_windows_exe_updater_bat_script_structure() -> None:
    script = build_windows_exe_updater_script(
        current_exe=Path("C:/Apps/MultiTool.exe"),
        downloaded_exe=Path("C:/Temp/MultiTool_new.exe"),
        pid=12345,
        tmp_dir=Path("C:/Temp/update_1"),
    )
    assert "12345" in script
    assert 'move /Y "%NEWFILE%" "%TARGET%"' in script
    assert 'start "" "%TARGET%"' in script
    assert 'del "%~f0"' in script


def test_frozen_exe_check_uses_github_release_latest_not_git() -> None:
    release_resp = MagicMock()
    release_resp.status_code = 200
    release_resp.json.return_value = {
        "tag_name": "latest",
        "body": "Commit: `9999aaa`",
        "published_at": "2026-12-29T16:35:00Z",
        "assets": [
            {
                "name": "MultiTool.exe",
                "browser_download_url": "https://example.com/MultiTool.exe",
                "url": "https://api.github.com/assets/1",
            },
            {
                "name": "version.json",
                "browser_download_url": "https://example.com/version.json",
                "url": "https://api.github.com/assets/2",
            },
        ],
    }
    meta_resp = MagicMock()
    meta_resp.status_code = 200
    meta_resp.json.return_value = {
        "version": "1.0.0",
        "commit_sha": "9999aaaa11112222",
        "short_sha": "9999aaa",
        "built_at": "2026-12-29 16:35 UTC",
        "commit_message": "feat: new cool tool",
    }

    with (
        patch.object(updater, "is_frozen_exe", return_value=True),
        patch.object(updater, "BUILD_COMMIT", "1111bbbb0000"),
        patch.object(updater, "BUILD_SHORT_SHA", "1111bbb"),
        patch.object(updater, "_run_git", side_effect=AssertionError("git must not be called in .exe mode")),
        patch("multitool.core.updater.requests.get", side_effect=[release_resp, meta_resp]),
    ):
        res = updater.check_for_updates()
        assert res.mode == "release"
        assert res.has_update is True
        assert res.asset_name == "MultiTool.exe"
        assert res.remote_commit == "9999aaaa11112222"
        assert "9999aaa" in res.latest_version

    # When commit matches local BUILD_COMMIT, has_update must be False
    with (
        patch.object(updater, "is_frozen_exe", return_value=True),
        patch.object(updater, "BUILD_COMMIT", "9999aaaa11112222"),
        patch.object(updater, "BUILD_SHORT_SHA", "9999aaa"),
        patch("multitool.core.updater.requests.get", side_effect=[release_resp, meta_resp]),
    ):
        res_same = updater.check_for_updates()
        assert res_same.mode == "release"
        assert res_same.has_update is False
