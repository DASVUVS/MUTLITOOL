"""Media downloader engine powered by yt-dlp for YouTube, Twitter/X, Instagram, and TikTok."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import yt_dlp

from multitool.utils.ffmpeg_helper import (
    CancelledError,
    ProgressCallback,
    require_ffmpeg,
    run_ffmpeg_with_progress,
)
from multitool.utils.file_utils import format_duration, format_size, sanitize_filename, unique_output_path

VIDEO_FORMATS = ["mp4", "mkv", "webm", "mov", "avi"]
AUDIO_FORMATS = ["mp3", "m4a", "wav", "flac", "ogg", "opus"]

AUDIO_FORMAT_CHOICES: list[tuple[str, str]] = [
    ("mp3", "★ MP3 (doporučeno)"),
    ("m4a", "M4A (AAC)"),
    ("wav", "WAV (bezztrátový)"),
    ("flac", "FLAC (bezztrátový)"),
    ("ogg", "OGG (Vorbis)"),
    ("opus", "OPUS"),
]

VIDEO_QUALITIES: list[tuple[str, str]] = [
    ("best", "Nejlepší dostupná"),
    ("2160", "4K (2160p)"),
    ("1440", "2K (1440p)"),
    ("1080", "Full HD (1080p)"),
    ("720", "HD (720p)"),
    ("480", "SD (480p)"),
    ("360", "360p (malá velikost)"),
]

AUDIO_BITRATES: list[tuple[str, str]] = [
    ("320", "320 kbps (nejvyšší)"),
    ("256", "256 kbps (vysoká)"),
    ("192", "192 kbps (standardní)"),
    ("128", "128 kbps (kompaktní)"),
    ("0", "Původní / Best"),
]


def normalize_format(fmt: str) -> str:
    """Extract clean lowercase file extension even if passed a UI label like '★ MP3 (doporučeno)'."""
    cleaned = fmt.strip().lstrip("★*• ").strip()
    # Strip parenthetical notes like "(doporučeno)"
    cleaned = re.sub(r"\s*\(.*?\)", "", cleaned).strip()
    # Take first alphanumeric token
    match = re.search(r"[A-Za-z0-9]+", cleaned)
    return match.group(0).lower() if match else "mp3"


@dataclass
class RemoteMediaInfo:
    """Metadata fetched from a remote video/media URL."""

    url: str
    title: str
    platform: str
    uploader: str = ""
    duration: float | None = None
    thumbnail_url: str = ""
    available_heights: list[int] = field(default_factory=list)
    is_gif_like: bool = False
    is_playlist: bool = False
    entry_count: int = 1
    direct_ext: str = ""


@dataclass
class DownloadRequest:
    """User download configuration."""

    url: str
    output_dir: Path
    mode: str = "video"           # "video", "audio", "video_only"
    target_format: str = "mp4"    # e.g., mp4/mkv/webm/mov/avi or mp3/m4a/wav/flac/ogg/opus
    quality: str = "best"         # "best", "2160", "1080", ...
    audio_bitrate: str = "192"    # "320", "256", "192", "128", "0"
    cookies_browser: str = ""     # "", "chrome", "edge", "firefox", "brave", "opera"
    custom_ffmpeg_path: str = ""
    filename_override: str = ""
    allow_playlist: bool = False


def detect_platform(url: str) -> str:
    """Identify the platform from a URL."""
    host = (urlparse(url.strip()).hostname or "").lower()
    if any(d in host for d in ("youtube.com", "youtu.be", "music.youtube.com")):
        return "YouTube"
    if any(d in host for d in ("twitter.com", "x.com", "t.co", "fxtwitter.com", "vxtwitter.com")):
        return "Twitter / X"
    if any(d in host for d in ("instagram.com", "instagr.am")):
        return "Instagram"
    if any(d in host for d in ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com")):
        return "TikTok"
    if any(d in host for d in ("tenor.com", "giphy.com", "imgur.com", "reddit.com", "redd.it")):
        return "GIF / Média"
    return "Web"


def _base_ydl_opts(cookies_browser: str = "") -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "nocolor": True,
        "socket_timeout": 20,
        "retries": 3,
    }
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    return opts


def fetch_media_info(url: str, cookies_browser: str = "") -> RemoteMediaInfo:
    """Fetch video/audio metadata without downloading the media."""
    clean_url = url.strip()
    if not clean_url:
        raise ValueError("Zadejte prosím platný odkaz (URL).")

    platform = detect_platform(clean_url)
    # Handle direct .gif URLs gracefully
    parsed_path = urlparse(clean_url).path.lower()
    if parsed_path.endswith(".gif"):
        stem = Path(parsed_path).stem or "animated"
        return RemoteMediaInfo(
            url=clean_url,
            title=stem,
            platform=platform,
            is_gif_like=True,
            direct_ext="gif",
        )

    opts = _base_ydl_opts(cookies_browser)
    opts["skip_download"] = True
    opts["extract_flat"] = False
    opts["noplaylist"] = True

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(clean_url, download=False)

    if not info:
        raise RuntimeError("Nepodařilo se načíst informace z tohoto odkazu.")

    is_playlist = info.get("_type") == "playlist"
    entries = list(info.get("entries") or []) if is_playlist else []
    primary = entries[0] if (is_playlist and entries) else info

    formats = primary.get("formats") or []
    heights = sorted(
        {
            int(f["height"])
            for f in formats
            if isinstance(f.get("height"), (int, float)) and int(f["height"]) >= 144
        },
        reverse=True,
    )

    # Detect Twitter/Instagram/Tenor GIF-like clips (no audio track or explicit gif ext)
    has_audio_stream = any(
        f.get("acodec") not in (None, "none") for f in formats
    ) if formats else True
    ext = str(primary.get("ext") or "").lower()
    duration = primary.get("duration")
    is_gif_like = (
        ext == "gif"
        or (not has_audio_stream and (duration is None or duration <= 30))
        or (platform == "GIF / Média")
    )

    return RemoteMediaInfo(
        url=clean_url,
        title=str(primary.get("title") or info.get("title") or "Bez názvu"),
        platform=platform,
        uploader=str(primary.get("uploader") or primary.get("channel") or ""),
        duration=float(duration) if duration is not None else None,
        thumbnail_url=str(primary.get("thumbnail") or ""),
        available_heights=heights,
        is_gif_like=is_gif_like,
        is_playlist=is_playlist,
        entry_count=len(entries) if is_playlist else 1,
        direct_ext=ext,
    )


def build_ydl_format_selector(mode: str, quality: str, target_format: str) -> str:
    """Build an optimal yt-dlp format selector string."""
    fmt = target_format.lower()
    if mode == "audio":
        return "bestaudio/best"

    height_filter = ""
    if quality and quality != "best" and quality.isdigit():
        height_filter = f"[height<={quality}]"

    if mode == "video_only":
        if fmt == "mp4":
            return f"bestvideo{height_filter}[ext=mp4]/bestvideo{height_filter}/best{height_filter}"
        return f"bestvideo{height_filter}/best{height_filter}"

    # Video + Audio
    if fmt == "mp4":
        return (
            f"bestvideo{height_filter}[ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo{height_filter}+bestaudio/"
            f"best{height_filter}[ext=mp4]/best{height_filter}/best"
        )
    if fmt == "webm":
        return (
            f"bestvideo{height_filter}[ext=webm]+bestaudio[ext=webm]/"
            f"bestvideo{height_filter}+bestaudio/"
            f"best{height_filter}/best"
        )
    return f"bestvideo{height_filter}+bestaudio/best{height_filter}/best"


def download_media(
    request: DownloadRequest,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    """Download video or audio from YouTube, Twitter/X, Instagram, TikTok, and more."""
    clean_url = request.url.strip()
    if not clean_url:
        raise ValueError("Zadejte prosím platný odkaz (URL).")

    ffmpeg_path = require_ffmpeg(request.custom_ffmpeg_path)
    out_dir = Path(request.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    target_fmt = normalize_format(request.target_format)
    downloaded_files: list[Path] = []

    def _progress_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise CancelledError("Stahování bylo zrušeno uživatelem.")
        status = d.get("status")
        if status == "downloading" and progress_cb:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            pct = (downloaded / total * 90.0) if total > 0 else 0.0
            speed = d.get("speed")
            eta = d.get("eta")
            parts = [f"Stahuji… {pct / 0.9:.0f}%" if total > 0 else "Stahuji…"]
            if speed:
                parts.append(f"{format_size(speed)}/s")
            if eta is not None:
                parts.append(f"ETA {format_duration(eta)}")
            progress_cb(min(90.0, pct), " • ".join(parts))
        elif status == "finished" and progress_cb:
            progress_cb(92.0, "Zpracovávám a převádím formát (FFmpeg)…")

    def _postprocessor_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise CancelledError("Stahování bylo zrušeno uživatelem.")
        if d.get("status") == "finished":
            fp = d.get("info_dict", {}).get("filepath")
            if fp:
                p = Path(fp)
                if p.exists() and p not in downloaded_files:
                    downloaded_files.append(p)

    if request.filename_override:
        safe_name = sanitize_filename(request.filename_override)
        outtmpl = str(out_dir / f"{safe_name}.%(ext)s")
    else:
        outtmpl = str(out_dir / "%(title).120B [%(id)s].%(ext)s")

    opts = _base_ydl_opts(request.cookies_browser)
    opts.update({
        "format": build_ydl_format_selector(request.mode, request.quality, target_fmt),
        "outtmpl": outtmpl,
        "ffmpeg_location": ffmpeg_path,
        "noplaylist": not request.allow_playlist,
        "progress_hooks": [_progress_hook],
        "postprocessor_hooks": [_postprocessor_hook],
        "restrictfilenames": False,
        "windowsfilenames": True,
        "overwrites": False,
        "nopostoverwrites": False,
    })

    postprocessors: list[dict[str, Any]] = []
    if request.mode == "audio":
        bitrate = request.audio_bitrate if (request.audio_bitrate and request.audio_bitrate != "0") else "320"
        pp: dict[str, Any] = {
            "key": "FFmpegExtractAudio",
            "preferredcodec": target_fmt,
            "preferredquality": bitrate,
        }
        postprocessors.append(pp)

        # Enforce 100% standard Windows Media Player / Hudba compatible encoding
        if target_fmt == "mp3":
            opts["postprocessor_args"] = {
                "extractaudio": [
                    "-c:a", "libmp3lame",
                    "-b:a", f"{bitrate}k",
                    "-ar", "44100",
                    "-ac", "2",
                    "-id3v2_version", "3",
                    "-write_id3v1", "1",
                ],
            }
        elif target_fmt == "m4a":
            opts["postprocessor_args"] = {
                "extractaudio": [
                    "-c:a", "aac",
                    "-b:a", f"{bitrate}k",
                    "-ar", "44100",
                    "-ac", "2",
                    "-movflags", "+faststart",
                ],
            }
        elif target_fmt == "wav":
            opts["postprocessor_args"] = {
                "extractaudio": ["-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2"],
            }
    else:
        if target_fmt in ("mp4", "mkv", "webm"):
            opts["merge_output_format"] = target_fmt
        postprocessors.append({
            "key": "FFmpegVideoConvertor",
            "preferedformat": target_fmt,
        })

    if postprocessors:
        opts["postprocessors"] = postprocessors

    if progress_cb:
        progress_cb(2.0, f"Připojuji se ({detect_platform(clean_url)})…")

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(clean_url, download=True)

        if not downloaded_files and info:
            entries = info.get("entries") if info.get("_type") == "playlist" else [info]
            for entry in entries or []:
                if not entry:
                    continue
                req_dls = entry.get("requested_downloads") or []
                for rd in req_dls:
                    fp = rd.get("filepath")
                    if fp and Path(fp).exists():
                        p = Path(fp)
                        if p not in downloaded_files:
                            downloaded_files.append(p)
                if not downloaded_files:
                    guessed = Path(ydl.prepare_filename(entry))
                    alt = guessed.with_suffix(f".{target_fmt}")
                    if alt.exists():
                        downloaded_files.append(alt)
                    elif guessed.exists():
                        downloaded_files.append(guessed)

    # Safeguard for audio mode: if any file did not end up with clean target extension, transcode directly with FFmpeg
    if request.mode == "audio" and downloaded_files:
        bitrate = request.audio_bitrate if (request.audio_bitrate and request.audio_bitrate != "0") else "320"
        verified: list[Path] = []
        for fpath in downloaded_files:
            if fpath.suffix.lstrip(".").lower() == target_fmt:
                verified.append(fpath)
                continue
            fixed = unique_output_path(fpath.parent, fpath.stem, target_fmt)
            cmd = [ffmpeg_path, "-y", "-hide_banner", "-i", str(fpath), "-vn"]
            if target_fmt == "mp3":
                cmd.extend([
                    "-c:a", "libmp3lame", "-b:a", f"{bitrate}k",
                    "-ar", "44100", "-ac", "2", "-id3v2_version", "3", "-write_id3v1", "1",
                ])
            elif target_fmt == "m4a":
                cmd.extend(["-c:a", "aac", "-b:a", f"{bitrate}k", "-ar", "44100", "-ac", "2", "-movflags", "+faststart"])
            elif target_fmt == "wav":
                cmd.extend(["-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2"])
            elif target_fmt == "flac":
                cmd.extend(["-c:a", "flac"])
            elif target_fmt == "ogg":
                cmd.extend(["-c:a", "libvorbis", "-b:a", f"{bitrate}k"])
            elif target_fmt == "opus":
                cmd.extend(["-c:a", "libopus", "-b:a", f"{bitrate}k"])
            cmd.append(str(fixed))
            run_ffmpeg_with_progress(cmd, progress_cb=progress_cb, cancel_event=cancel_event, status_prefix=f"Převádím na {target_fmt.upper()}")
            try:
                fpath.unlink(missing_ok=True)
            except OSError:
                pass
            verified.append(fixed)
        downloaded_files = verified

    if progress_cb:
        progress_cb(100.0, "Stahování dokončeno!")

    return downloaded_files
