"""Filesystem, path, and formatting helper functions."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, fallback: str = "output") -> str:
    """Make a filename safe for Windows, macOS, and Linux filesystems."""
    cleaned = _INVALID_FILENAME_RE.sub("_", name).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return fallback
    return cleaned[:160]


def unique_output_path(directory: str | Path, stem: str, ext: str) -> Path:
    """Generate a non-colliding output file path inside directory."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = sanitize_filename(stem)
    clean_ext = ext.lstrip(".").lower()
    candidate = out_dir / f"{safe_stem}.{clean_ext}"
    counter = 1
    while candidate.exists():
        candidate = out_dir / f"{safe_stem}_{counter}.{clean_ext}"
        counter += 1
    return candidate


def unique_output_dir(directory: str | Path, folder_name: str) -> Path:
    """Generate a non-colliding output subdirectory path."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(folder_name)
    candidate = out_dir / safe_name
    counter = 1
    while candidate.exists():
        candidate = out_dir / f"{safe_name}_{counter}"
        counter += 1
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def format_size(num_bytes: int | float | None) -> str:
    """Format bytes as a human-readable size string."""
    if num_bytes is None or num_bytes < 0:
        return "—"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} TB"


def format_duration(seconds: float | int | None) -> str:
    """Format duration in seconds into MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "—"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def parse_time_to_seconds(text: str) -> float | None:
    """Parse 'SS', 'SS.ms', 'MM:SS', or 'HH:MM:SS' into float seconds.

    Returns None for empty strings; raises ValueError for malformed strings.
    """
    raw = text.strip()
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) == 1:
        val = float(parts[0].replace(",", "."))
        if val < 0:
            raise ValueError("Čas nesmí být záporný.")
        return val
    if len(parts) == 2:
        mins = int(parts[0])
        secs = float(parts[1].replace(",", "."))
        if mins < 0 or secs < 0 or secs >= 60:
            raise ValueError("Neplatný formát času (očekáváno MM:SS).")
        return mins * 60 + secs
    if len(parts) == 3:
        hours = int(parts[0])
        mins = int(parts[1])
        secs = float(parts[2].replace(",", "."))
        if hours < 0 or mins < 0 or mins >= 60 or secs < 0 or secs >= 60:
            raise ValueError("Neplatný formát času (očekáváno HH:MM:SS).")
        return hours * 3600 + mins * 60 + secs
    raise ValueError("Neplatný formát času (použijte např. 12.5 nebo 01:30).")


def open_in_file_explorer(path: str | Path) -> None:
    """Open a folder or highlight a file in the system file explorer."""
    target = Path(path).resolve()
    if not target.exists():
        target = target.parent
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        if target.is_file():
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["open", str(target)])
    else:
        folder = target.parent if target.is_file() else target
        subprocess.Popen(["xdg-open", str(folder)])
