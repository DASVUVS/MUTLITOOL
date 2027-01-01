"""Normalized video crop rectangle utilities and local video frame extraction."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from multitool.utils.ffmpeg_helper import get_ffmpeg_path, get_subprocess_flags


@dataclass(frozen=True)
class CropRect:
    """Normalized crop rectangle in [0.0, 1.0] coordinates relative to video width/height."""

    x: float = 0.0
    y: float = 0.0
    w: float = 1.0
    h: float = 1.0

    def clamped(self) -> CropRect:
        """Return a valid CropRect guaranteed to stay within [0.0, 1.0] with minimum 5% size."""
        x = max(0.0, min(0.95, float(self.x)))
        y = max(0.0, min(0.95, float(self.y)))
        w = max(0.05, min(1.0 - x, float(self.w)))
        h = max(0.05, min(1.0 - y, float(self.h)))
        return CropRect(x=x, y=y, w=w, h=h)

    def is_full(self) -> bool:
        """Return True if the crop covers effectively the entire frame (no crop needed)."""
        c = self.clamped()
        return c.x <= 0.004 and c.y <= 0.004 and c.w >= 0.992 and c.h >= 0.992

    def to_ffmpeg_crop_filter(self) -> str:
        """Build an FFmpeg crop= filter with guaranteed even pixel dimensions (>= 2px)."""
        c = self.clamped()
        return (
            f"crop=max(2\\,trunc(iw*{c.w:.6f}/2)*2)"
            f":max(2\\,trunc(ih*{c.h:.6f}/2)*2)"
            f":trunc(iw*{c.x:.6f}/2)*2"
            f":trunc(ih*{c.y:.6f}/2)*2"
        )

    def summary_text(self) -> str:
        c = self.clamped()
        return f"{round(c.w * 100)} % × {round(c.h * 100)} %"


def extract_video_frame_bytes(
    video_path: str | Path,
    at_sec: float | None = None,
    custom_ffmpeg_path: str = "",
) -> bytes | None:
    """Extract a single JPEG preview frame from a local video file using FFmpeg."""
    src = Path(video_path)
    if not src.is_file():
        return None
    ffmpeg = get_ffmpeg_path(custom_ffmpeg_path)
    if not ffmpeg:
        return None

    seek_candidates = [at_sec] if (at_sec is not None and at_sec >= 0) else [1.0, 0.0]
    for sec in seek_candidates:
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        if sec and sec > 0:
            cmd.extend(["-ss", f"{sec:.3f}"])
        cmd.extend([
            "-i", str(src),
            "-frames:v", "1",
            "-vf", "scale='min(1280,iw)':-2",
            "-f", "image2pipe",
            "-vcodec", "mjpeg",
            "-q:v", "3",
            "pipe:1",
        ])
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                timeout=12,
                creationflags=get_subprocess_flags(),
            )
            if res.returncode == 0 and len(res.stdout) > 200:
                return res.stdout
        except Exception:
            continue
    return None
