"""End-to-end tests for IG Clips (9:16 split-screen compositor, auto-detect, .ass subtitles, and UI)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from multitool.core.ig_clips import (
    IgClipSettings,
    SubtitleCue,
    SubtitleWord,
    auto_detect_webcam_and_content,
    generate_ass_subtitles,
    render_ig_clip,
)
from multitool.utils.crop_utils import CropRect, extract_video_frame_bytes
from multitool.utils.ffmpeg_helper import probe_media, require_ffmpeg


def _make_stream_video(path: Path) -> Path:
    ff = require_ffmpeg()
    subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=2.5:size=640x360:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.5",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            str(path),
        ],
        check=True,
    )
    return path


def test_ig_clips_ass_subtitles_and_9_16_render(tmp_path: Path) -> None:
    vid = _make_stream_video(tmp_path / "stream.mp4")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    # Auto-detect returns valid normalized boxes
    frame = extract_video_frame_bytes(vid)
    cam, content, msg = auto_detect_webcam_and_content(frame)
    assert 0.0 <= cam.x < 1.0 and 0.05 <= cam.w <= 1.0
    assert 0.0 <= content.x < 1.0 and 0.05 <= content.w <= 1.0
    assert msg

    # Generate styled Reels .ass subtitles with Czech diacritics and per-word highlights
    cues = [
        SubtitleCue(
            start=0.1,
            end=1.8,
            text="Ahoj lidi žluťoučký kůň",
            words=[
                SubtitleWord("Ahoj", 0.1, 0.5),
                SubtitleWord("lidi", 0.5, 0.9),
                SubtitleWord("žluťoučký", 0.9, 1.4),
                SubtitleWord("kůň", 1.4, 1.8),
            ],
        )
    ]
    settings = IgClipSettings(
        webcam_crop=CropRect(0.65, 0.02, 0.33, 0.40),
        content_crop=CropRect(0.05, 0.05, 0.60, 0.90),
        webcam_position="top",
        webcam_ratio=0.40,
        output_size=(720, 1280),
        start_time=0.2,
        end_time=2.0,
        subtitles_enabled=True,
        subtitle_style="reels",
        subtitle_position="seam",
        precomputed_cues=cues,
    )

    ass_file = generate_ass_subtitles(cues, tmp_path / "test.ass", settings)
    ass_txt = ass_file.read_text(encoding="utf-8")
    assert "PlayResX: 720" in ass_txt and "PlayResY: 1280" in ass_txt
    assert "\\c&H0000E5FF&" in ass_txt  # Reels yellow active-word highlight
    assert "žluťoučký" in ass_txt

    # Full FFmpeg 9:16 render with burned-in .ass subtitles
    out_mp4 = render_ig_clip(vid, out_dir, settings)
    assert out_mp4.is_file()
    info = probe_media(out_mp4)
    assert info.width == 720 and info.height == 1280
    assert info.duration is not None and 1.3 <= info.duration <= 2.3

    # Also test webcam_position="bottom" without subtitles
    settings_bot = IgClipSettings(
        webcam_position="bottom",
        webcam_ratio=0.50,
        output_size=(720, 1280),
        subtitles_enabled=False,
    )
    out_bot = render_ig_clip(vid, out_dir, settings_bot, output_stem="bottom_cam")
    assert out_bot.is_file()
    info_bot = probe_media(out_bot)
    assert info_bot.width == 720 and info_bot.height == 1280


def test_ig_clips_page_ui_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from multitool.config import AppConfig
    from multitool.ui.pages.ig_clips_page import IgClipsPage

    _app = QApplication.instance() or QApplication([])
    page = IgClipsPage(AppConfig(output_dir=str(tmp_path)))

    assert page.pos_combo.currentData() == "top"
    page._swap_webcam_position()
    assert page.pos_combo.currentData() == "bottom"

    page._switch_source_mode("url")
    assert page.input_stack.currentIndex() == 1
    page._switch_source_mode("local")
    assert page.input_stack.currentIndex() == 0

    built = page._build_settings()
    assert built.webcam_position == "bottom"
    assert built.output_size == (1080, 1920)
