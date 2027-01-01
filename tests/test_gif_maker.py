"""End-to-end tests for GIF Studio engine."""

from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image

from multitool.core.gif_maker import GifSettings, video_to_gif
from multitool.utils.ffmpeg_helper import require_ffmpeg


def _make_test_video(path: Path) -> Path:
    ffmpeg = require_ffmpeg()
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=2.0:size=320x240:rate=15",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


def test_video_to_gif_standard_and_trimmed(tmp_path: Path) -> None:
    vid = _make_test_video(tmp_path / "input.mp4")
    out_dir = tmp_path / "out"

    settings = GifSettings(
        start_time=0.2,
        end_time=1.4,
        fps=10,
        width=240,
        speed=1.0,
        quality="high",
        loop=0,
    )
    gif_path = video_to_gif(vid, out_dir, settings)
    assert gif_path.exists()
    assert gif_path.suffix == ".gif"

    with Image.open(gif_path) as im:
        assert im.format == "GIF"
        assert im.size[0] == 240
        assert getattr(im, "n_frames", 1) > 3


def test_video_to_gif_boomerang_compact(tmp_path: Path) -> None:
    vid = _make_test_video(tmp_path / "input2.mp4")
    out_dir = tmp_path / "out"

    settings = GifSettings(
        start_time=0.0,
        end_time=0.8,
        fps=10,
        width=180,
        quality="compact",
        boomerang=True,
    )
    gif_path = video_to_gif(vid, out_dir, settings)
    assert gif_path.exists()
    with Image.open(gif_path) as im:
        assert im.size[0] == 180
        assert getattr(im, "n_frames", 1) >= 10


def test_visual_crop_video_gif_and_dialog(tmp_path: Path) -> None:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    from multitool.core.downloader import _trim_video_single_pass
    from multitool.ui.crop_dialog import VideoCropDialog
    from multitool.utils.crop_utils import CropRect, extract_video_frame_bytes
    from multitool.utils.ffmpeg_helper import probe_media

    _app = QApplication.instance() or QApplication([])

    assert CropRect(0.0, 0.0, 1.0, 1.0).is_full() is True
    assert CropRect(0.1, 0.1, 0.5, 0.5).is_full() is False

    vid = _make_test_video(tmp_path / "crop_src.mp4")  # 320x240
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    # 1) Preview frame extraction
    frame_bytes = extract_video_frame_bytes(vid)
    assert frame_bytes is not None and len(frame_bytes) > 500
    pix = QPixmap()
    assert pix.loadFromData(frame_bytes) and pix.width() == 320 and pix.height() == 240

    # 2) Video crop: 50% width x 50% height -> 160x120
    cropped_vid = _trim_video_single_pass(
        src=vid,
        out_dir=out_dir,
        target_fmt="mp4",
        ffmpeg_path=require_ffmpeg(),
        crop=CropRect(0.25, 0.25, 0.5, 0.5),
        video_only=True,
    )
    info = probe_media(cropped_vid)
    assert info.width == 160 and info.height == 120

    # 3) GIF crop: 50% width x 100% height with width=None -> 160x240 GIF
    cropped_gif = video_to_gif(
        vid,
        out_dir,
        GifSettings(fps=10, width=None, crop=CropRect(0.25, 0.0, 0.5, 1.0)),
    )
    with Image.open(cropped_gif) as im:
        assert im.format == "GIF"
        assert im.size == (160, 240)

    # 4) VideoCropDialog UI + aspect ratio preset 1:1
    dlg = VideoCropDialog(pix, video_size=(320, 240))
    dlg.crop_widget.set_aspect_ratio(1.0)
    c = dlg.crop_widget.crop_rect()
    assert not c.is_full()
    assert abs((c.w * 320) - (c.h * 240)) < 2.0
    dlg.crop_widget.reset_crop()
    assert dlg.crop_widget.crop_rect().is_full()

