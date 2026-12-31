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


def test_clean_pyinstaller_env_and_bat_script() -> None:
    dirty = {
        "_MEIPASS": r"C:\Users\Test\AppData\Local\Temp\_MEI123456",
        "_MEIPASS2": r"C:\Users\Test\AppData\Local\Temp\_MEI123456",
        "_PYI_ARCHIVE_FILE": r"C:\Users\Test\Downloads\MultiTool.exe",
        "_PYI_APPLICATION_HOME_DIR": r"C:\Users\Test\AppData\Local\Temp\_MEI123456",
        "_PYI_PARENT_PROCESS_LEVEL": "1",
        "_PYI_SPLASH_IPC": "1234",
        "TCL_LIBRARY": r"C:\Temp\_MEI123456\tcl",
        "TK_LIBRARY": r"C:\Temp\_MEI123456\tk",
        "PATH": r"C:\Users\Test\AppData\Local\Temp\_MEI123456;C:\Windows\System32",
        "KEEP_ME": "yes",
    }
    cleaned = updater.clean_pyinstaller_env(dirty)
    for var in updater.PYINSTALLER_ENV_VARS:
        assert var not in cleaned
    assert "_MEI123456" not in cleaned["PATH"]
    assert cleaned["KEEP_ME"] == "yes"

    script = build_windows_exe_updater_script(
        current_exe=Path("C:/Apps/MultiTool.exe"),
        downloaded_exe=Path("C:/Temp/MultiTool_new.exe"),
        pid=12345,
        tmp_dir=Path("C:/Temp/update_1"),
    )
    assert "12345" in script
    assert 'set "_MEIPASS="' in script
    assert 'set "_PYI_ARCHIVE_FILE="' in script
    assert "timeout /t 2 /nobreak" in script
    assert 'move /Y "%NEWFILE%" "%TARGET%"' in script
    assert 'explorer.exe "%TARGET%"' in script
    assert 'del "%~f0"' in script


def test_single_pass_webm_with_special_chars_and_cover_art_to_mp3(tmp_path: Path) -> None:
    import subprocess
    from PIL import Image
    from multitool.core.downloader import (
        _collect_existing_paths,
        _prepare_cover_jpg,
        _transcode_audio_single_pass,
    )
    from multitool.ui.pages.library_page import LibraryEntry, ThumbnailWorker
    from multitool.utils.ffmpeg_helper import probe_media, require_ffmpeg

    ffmpeg = require_ffmpeg()
    webm = tmp_path / "Grafix - Drift Away (ft. WHAT EVA).webm"
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8",
            "-c:a", "libopus",
            str(webm),
        ],
        check=True,
    )

    # Create a matching .webp thumbnail like YouTube does
    thumb_webp = webm.with_suffix(".webp")
    Image.new("RGB", (320, 180), (99, 102, 241)).save(thumb_webp, format="WEBP")
    cover_jpg = _prepare_cover_jpg(webm, tmp_path)
    assert cover_jpg is not None and cover_jpg.is_file()

    # _collect_existing_paths ignores deleted/missing paths and returns real existing file
    ghost = tmp_path / "deleted.webm"
    info = {"requested_downloads": [{"filepath": str(ghost)}, {"filepath": str(webm)}]}
    found = _collect_existing_paths(info, [ghost])
    assert found == [webm]

    out_dir = tmp_path / "out"
    mp3 = _transcode_audio_single_pass(webm, out_dir, "mp3", "192", ffmpeg, cover_path=cover_jpg)
    assert mp3.is_file()
    assert mp3.suffix == ".mp3"
    assert mp3.name == "Grafix - Drift Away (ft. WHAT EVA).mp3"
    # Verify ID3v2.3 header (b"ID3\x03") for Windows Media Player compatibility
    assert mp3.read_bytes()[:4] == b"ID3\x03"
    media = probe_media(mp3, ffmpeg)
    assert media.has_audio is True

    # Verify Knihovna ThumbnailWorker extracts the embedded cover art from the MP3!
    st = mp3.stat()
    entry = LibraryEntry(path=mp3, name=mp3.name, ext="MP3", kind="audio", size=st.st_size, mtime=st.st_mtime)
    worker = ThumbnailWorker([entry])
    extracted = worker._load_or_create_thumb(entry, ffmpeg)
    assert extracted is not None and not extracted.isNull()
    assert extracted.width() > 0 and extracted.height() > 0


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


def test_hybrid_hot_patch_selection_and_atomic_install(tmp_path: Path) -> None:
    import os
    import zipfile

    release_resp = MagicMock()
    release_resp.status_code = 200
    release_resp.json.return_value = {
        "tag_name": "latest",
        "body": "Patch release",
        "published_at": "2026-12-29T18:25:00Z",
        "assets": [
            {
                "name": "app_patch.zip",
                "size": 95_000,
                "browser_download_url": "https://example.com/app_patch.zip",
                "url": "https://api.github.com/assets/10",
            },
            {
                "name": "MultiTool.exe",
                "size": 178_000_000,
                "browser_download_url": "https://example.com/MultiTool.exe",
                "url": "https://api.github.com/assets/11",
            },
            {
                "name": "version.json",
                "size": 250,
                "browser_download_url": "https://example.com/version.json",
                "url": "https://api.github.com/assets/12",
            },
        ],
    }
    meta_resp = MagicMock()
    meta_resp.status_code = 200
    meta_resp.json.return_value = {
        "version": "1.3.1",
        "commit_sha": "aaaa1111bbbb2222",
        "short_sha": "aaaa111",
        "built_at": "2026-12-29 18:25 UTC",
        "commit_message": "fix: quick UI tweak",
        "min_exe_engine_version": 1,
    }

    # Compatible engine (1 >= 1) -> selects ~95 KB app_patch.zip!
    with (
        patch.dict(os.environ, {"MULTITOOL_EXE_ENGINE_VERSION": "1"}, clear=False),
        patch.object(updater, "is_frozen_exe", return_value=True),
        patch.object(updater, "BUILD_COMMIT", "000011112222"),
        patch("multitool.core.updater.requests.get", side_effect=[release_resp, meta_resp]),
    ):
        res_patch = updater.check_for_updates()
        assert res_patch.has_update is True
        assert res_patch.update_kind == "patch"
        assert res_patch.asset_name == "app_patch.zip"
        assert "Blesková aktualizace" in res_patch.summary

    # Older engine (0 < 1) -> falls back to full MultiTool.exe!
    with (
        patch.dict(os.environ, {"MULTITOOL_EXE_ENGINE_VERSION": "0"}, clear=False),
        patch.object(updater, "is_frozen_exe", return_value=True),
        patch.object(updater, "BUILD_COMMIT", "000011112222"),
        patch("multitool.core.updater.requests.get", side_effect=[release_resp, meta_resp]),
    ):
        res_full = updater.check_for_updates()
        assert res_full.has_update is True
        assert res_full.update_kind == "full_exe"
        assert res_full.asset_name == "MultiTool.exe"

    # Atomic patch install works and rejects incomplete zips
    good_zip = tmp_path / "good_patch.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("version.py", 'APP_VERSION = "1.3.1"\n')
        zf.writestr("multitool/__init__.py", "# ok\n")
    patch_dir = tmp_path / "app_code"
    installed = updater.install_patch_zip(good_zip, patch_dir=patch_dir)
    assert (installed / "version.py").is_file()
    assert (installed / "multitool" / "__init__.py").is_file()

    bad_zip = tmp_path / "bad_patch.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("random.txt", "oops")
    with pytest.raises(RuntimeError, match="neúplný"):
        updater.install_patch_zip(bad_zip, patch_dir=patch_dir)
    # Existing valid installation remains intact
    assert (patch_dir / "version.py").is_file()

    # Restart script clears PyInstaller env and launches via explorer.exe
    r_script = updater.build_windows_exe_restart_script(Path("C:/Apps/MultiTool.exe"), 999, tmp_path)
    assert 'set "_MEIPASS="' in r_script
    assert 'explorer.exe "%TARGET%"' in r_script


def test_downloader_audio_and_video_trimming(tmp_path: Path) -> None:
    import subprocess
    from PIL import Image
    from multitool.core.downloader import (
        DownloadRequest,
        _transcode_audio_single_pass,
        _trim_video_single_pass,
        download_media,
    )
    from multitool.utils.ffmpeg_helper import probe_media, require_ffmpeg

    # Validation rejects end_time <= start_time
    with pytest.raises(ValueError, match="větší než čas začátku"):
        download_media(
            DownloadRequest(
                url="https://youtu.be/dQw4w9WgXcQ",
                output_dir=tmp_path,
                start_time=15.0,
                end_time=5.0,
            )
        )

    ff = require_ffmpeg()
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    # 1) Create a 6-second audio file + cover image and trim 1.5s -> 4.5s (3.0s clip)
    src_audio = tmp_path / "sample_song.wav"
    subprocess.run(
        [ff, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=6", str(src_audio)],
        check=True,
        capture_output=True,
    )
    cover = tmp_path / "cover.jpg"
    Image.new("RGB", (200, 200), (40, 120, 220)).save(cover, format="JPEG")

    mp3_trimmed = _transcode_audio_single_pass(
        src=src_audio,
        out_dir=out_dir,
        target_fmt="mp3",
        bitrate="192",
        ffmpeg_path=ff,
        cover_path=cover,
        start_time=1.5,
        end_time=4.5,
    )
    assert mp3_trimmed.is_file()
    mp3_info = probe_media(mp3_trimmed, ff)
    assert mp3_info.duration is not None and 2.5 <= mp3_info.duration <= 3.6

    # 2) Create a 6-second video+audio MP4 and trim 1.0s -> 3.5s (2.5s clip)
    src_vid = tmp_path / "sample_clip.mp4"
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=6",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(src_vid),
        ],
        check=True,
        capture_output=True,
    )

    vid_trimmed = _trim_video_single_pass(
        src=src_vid,
        out_dir=out_dir,
        target_fmt="mp4",
        ffmpeg_path=ff,
        start_time=1.0,
        end_time=3.5,
    )
    assert vid_trimmed.is_file()
    vid_info = probe_media(vid_trimmed, ff)
    assert vid_info.duration is not None and 2.0 <= vid_info.duration <= 3.1

