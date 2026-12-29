"""FFmpeg discovery, media probing, and progress-tracked execution."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ProgressCallback = Callable[[float, str], None]

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_RES_RE = re.compile(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
_HAS_AUDIO_RE = re.compile(r"Stream #\d+:\d+.*?: Audio:")
_HAS_VIDEO_RE = re.compile(r"Stream #\d+:\d+.*?: Video:")


@dataclass
class MediaInfo:
    """Basic metadata parsed from FFmpeg inspection output."""

    duration: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    has_video: bool = False
    has_audio: bool = False


def get_subprocess_flags() -> int:
    """Prevent flashing console windows on Windows."""
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def get_ffmpeg_path(custom_path: str = "") -> str | None:
    """Locate an FFmpeg executable.

    Resolution order:
    1. User-specified custom path
    2. Local bin/ffmpeg(.exe) next to the app or frozen executable
    3. System PATH
    4. Bundled binary from imageio-ffmpeg
    """
    if custom_path and Path(custom_path).is_file():
        return str(Path(custom_path).resolve())

    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    base_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
    local_candidates = [
        base_dir / "bin" / exe_name,
        base_dir / exe_name,
    ]
    for candidate in local_candidates:
        if candidate.is_file():
            return str(candidate)

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        import imageio_ffmpeg  # type: ignore[import-untyped]

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file():
            return bundled
    except Exception:
        pass

    return None


def require_ffmpeg(custom_path: str = "") -> str:
    """Return FFmpeg path or raise a clear Czech RuntimeError."""
    path = get_ffmpeg_path(custom_path)
    if not path:
        raise RuntimeError(
            "FFmpeg nebyl nalezen. Nainstalujte balíček 'imageio-ffmpeg' nebo nastavte cestu k ffmpeg.exe v Nastavení."
        )
    return path


def probe_media(file_path: str | Path, custom_ffmpeg_path: str = "") -> MediaInfo:
    """Inspect a media file using `ffmpeg -i` without requiring ffprobe."""
    ffmpeg = get_ffmpeg_path(custom_ffmpeg_path)
    info = MediaInfo()
    if not ffmpeg or not Path(file_path).exists():
        return info

    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(file_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=get_subprocess_flags(),
        )
        output = proc.stderr or ""
    except Exception:
        return info

    dur_match = _DURATION_RE.search(output)
    if dur_match:
        h, m, s = int(dur_match.group(1)), int(dur_match.group(2)), float(dur_match.group(3))
        info.duration = h * 3600 + m * 60 + s

    info.has_video = bool(_HAS_VIDEO_RE.search(output))
    info.has_audio = bool(_HAS_AUDIO_RE.search(output))

    res_match = _VIDEO_RES_RE.search(output)
    if res_match:
        info.width = int(res_match.group(1))
        info.height = int(res_match.group(2))

    fps_match = _FPS_RE.search(output)
    if fps_match:
        try:
            info.fps = float(fps_match.group(1))
        except ValueError:
            pass

    return info


class CancelledError(RuntimeError):
    """Raised when a user cancels a long-running operation."""


def run_ffmpeg_with_progress(
    cmd: list[str],
    duration: float | None = None,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    status_prefix: str = "Zpracovávám",
) -> None:
    """Execute an FFmpeg command while streaming progress updates and supporting cancellation."""
    env = os.environ.copy()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        creationflags=get_subprocess_flags(),
        env=env,
    )

    stderr_chunks: list[str] = []
    buffer = ""

    assert proc.stderr is not None
    try:
        while True:
            if cancel_event and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise CancelledError("Operace byla zrušena uživatelem.")

            chunk = proc.stderr.read(256)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            stderr_chunks.append(text)
            buffer += text
            lines = re.split(r"[\r\n]+", buffer)
            buffer = lines[-1]
            for line in lines[:-1]:
                time_match = _TIME_RE.search(line)
                if time_match and progress_cb:
                    h = int(time_match.group(1))
                    m = int(time_match.group(2))
                    s = float(time_match.group(3))
                    current_sec = h * 3600 + m * 60 + s
                    if duration and duration > 0:
                        pct = min(99.0, max(0.0, (current_sec / duration) * 100.0))
                        progress_cb(pct, f"{status_prefix}… {pct:.0f}%")
                    else:
                        progress_cb(50.0, f"{status_prefix}… ({current_sec:.1f}s)")

        ret = proc.wait()
        if cancel_event and cancel_event.is_set():
            raise CancelledError("Operace byla zrušena uživatelem.")
        if ret != 0:
            full_err = "".join(stderr_chunks).strip()
            tail = "\n".join(full_err.splitlines()[-10:])
            raise RuntimeError(f"FFmpeg selhal (kód {ret}):\n{tail}")
        if progress_cb:
            progress_cb(100.0, "Hotovo")
    finally:
        if proc.poll() is None:
            proc.kill()
