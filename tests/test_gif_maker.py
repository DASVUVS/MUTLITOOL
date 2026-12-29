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
