"""Media downloader engine powered by yt-dlp for YouTube, Twitter/X, Instagram, and TikTok."""

from __future__ import annotations

import re
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import yt_dlp
from PIL import Image

from multitool.utils.crop_utils import CropRect
from multitool.utils.ffmpeg_helper import (
    CancelledError,
    ProgressCallback,
    probe_media,
    require_ffmpeg,
    run_ffmpeg_with_progress,
)
from multitool.utils.file_utils import format_duration, format_size, sanitize_filename, unique_output_path

VIDEO_FORMATS = ["mp4", "mkv", "webm", "mov", "avi"]
AUDIO_FORMATS = ["mp3", "m4a", "wav", "flac", "ogg", "opus"]

VIDEO_FORMAT_CHOICES: list[tuple[str, str]] = [
    ("mp4", "★ MP4 (doporučeno)"),
    ("mkv", "MKV (Matroska)"),
    ("webm", "WEBM (webové video)"),
    ("mov", "MOV (QuickTime)"),
    ("avi", "AVI"),
]

AUDIO_FORMAT_CHOICES: list[tuple[str, str]] = [
    ("mp3", "★ MP3 (doporučeno)"),
    ("m4a", "M4A (AAC)"),
    ("wav", "WAV (bezztrátový)"),
    ("flac", "FLAC (bezztrátový)"),
    ("ogg", "OGG (Vorbis)"),
    ("opus", "OPUS"),
]

VIDEO_QUALITIES: list[tuple[str, str]] = [
    ("best", "★ Nejlepší dostupná (doporučeno)"),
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
    ("192", "★ 192 kbps (doporučeno)"),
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
    start_time: float | None = None
    end_time: float | None = None
    crop: CropRect | None = None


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


def _collect_existing_paths(info: dict[str, Any] | None, hook_paths: list[Path]) -> list[Path]:
    """Collect real, existing downloaded file paths from yt-dlp info_dict and hooks."""
    found: list[Path] = []
    seen: set[str] = set()

    def _add(candidate: str | Path | None) -> None:
        if not candidate:
            return
        p = Path(candidate)
        key = str(p.resolve()) if p.exists() else str(p)
        if p.is_file() and key not in seen:
            seen.add(key)
            found.append(p)

    if info:
        entries = info.get("entries") if info.get("_type") == "playlist" else [info]
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            for rd in entry.get("requested_downloads") or []:
                if isinstance(rd, dict):
                    _add(rd.get("filepath") or rd.get("_filename"))
            _add(entry.get("_filename"))

    for hp in hook_paths:
        _add(hp)

    return found


_THUMB_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _prepare_cover_jpg(raw_audio: Path, tmp_dir: Path) -> Path | None:
    """Locate a yt-dlp downloaded thumbnail and convert it to a standard RGB JPEG for embedding."""
    candidates: list[Path] = []
    for ext in _THUMB_EXTS:
        exact = raw_audio.with_suffix(ext)
        if exact.is_file():
            candidates.append(exact)
    if not candidates:
        for item in sorted(tmp_dir.iterdir()):
            if item.is_file() and item.suffix.lower() in _THUMB_EXTS and item.stem == raw_audio.stem:
                candidates.append(item)
    if not candidates:
        # Single-item download fallback: any thumbnail file in tmp_dir
        for item in sorted(tmp_dir.iterdir()):
            if item.is_file() and item.suffix.lower() in _THUMB_EXTS and not item.name.startswith("cover_"):
                candidates.append(item)
                break

    if not candidates:
        return None

    thumb = candidates[0]
    cover_jpg = tmp_dir / f"cover_{abs(hash(raw_audio.name))}.jpg"
    try:
        with Image.open(thumb) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
            rgb.save(cover_jpg, format="JPEG", quality=92, optimize=True)
        return cover_jpg if cover_jpg.is_file() else None
    except Exception:
        return None


def _transcode_audio_single_pass(
    src: Path,
    out_dir: Path,
    target_fmt: str,
    bitrate: str,
    ffmpeg_path: str,
    cover_path: Path | None = None,
    start_time: float | None = None,
    end_time: float | None = None,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Convert (and optionally trim) a downloaded raw audio file into a standard target audio file."""
    if not src.is_file():
        raise FileNotFoundError(f"Stažený dočasný soubor nebyl nalezen: {src}")

    media = probe_media(src, ffmpeg_path)
    out_path = unique_output_path(out_dir, src.stem, target_fmt)

    has_cover = bool(cover_path and cover_path.is_file() and target_fmt in ("mp3", "m4a"))

    cmd: list[str] = [ffmpeg_path, "-y", "-hide_banner"]
    # Apply trim strictly to the audio input (index 0) so cover art (index 1) is never trimmed
    if start_time is not None and start_time > 0:
        cmd.extend(["-ss", f"{start_time:.3f}"])
    if end_time is not None:
        clip_dur = end_time - (start_time or 0.0)
        if clip_dur > 0:
            cmd.extend(["-t", f"{clip_dur:.3f}"])
    cmd.extend(["-i", str(src)])

    if has_cover:
        cmd.extend(["-i", str(cover_path), "-map", "0:a", "-map", "1:v"])
    else:
        cmd.extend(["-vn"])

    if target_fmt == "mp3":
        cmd.extend([
            "-c:a", "libmp3lame",
            "-b:a", f"{bitrate}k",
            "-ar", "44100",
            "-ac", "2",
            "-id3v2_version", "3",
            "-write_id3v1", "1",
        ])
        if has_cover:
            cmd.extend([
                "-c:v", "mjpeg",
                "-metadata:s:v", "title=Album cover",
                "-metadata:s:v", "comment=Cover (front)",
            ])
    elif target_fmt == "m4a":
        cmd.extend([
            "-c:a", "aac",
            "-b:a", f"{bitrate}k",
            "-ar", "44100",
            "-ac", "2",
            "-movflags", "+faststart",
        ])
        if has_cover:
            cmd.extend(["-c:v", "mjpeg", "-disposition:v:0", "attached_pic"])
    elif target_fmt == "wav":
        cmd.extend(["-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2"])
    elif target_fmt == "flac":
        cmd.extend(["-c:a", "flac"])
    elif target_fmt == "ogg":
        cmd.extend(["-c:a", "libvorbis", "-b:a", f"{bitrate}k"])
    elif target_fmt == "opus":
        cmd.extend(["-c:a", "libopus", "-b:a", f"{bitrate}k"])
    else:
        cmd.extend(["-c:a", "libmp3lame", "-b:a", f"{bitrate}k", "-ar", "44100", "-ac", "2"])

    cmd.append(str(out_path))

    eff_dur = media.duration
    if end_time is not None:
        eff_dur = max(0.1, end_time - (start_time or 0.0))
    elif start_time is not None and media.duration:
        eff_dur = max(0.1, media.duration - start_time)

    run_ffmpeg_with_progress(
        cmd,
        duration=eff_dur,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        status_prefix=f"Převádím na {target_fmt.upper()}",
    )
    return out_path


def _trim_video_single_pass(
    src: Path,
    out_dir: Path,
    target_fmt: str,
    ffmpeg_path: str,
    start_time: float | None = None,
    end_time: float | None = None,
    crop: CropRect | None = None,
    video_only: bool = False,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Frame-accurately trim and/or visually crop a downloaded video in one FFmpeg pass."""
    if not src.is_file():
        raise FileNotFoundError(f"Stažený dočasný soubor nebyl nalezen: {src}")

    media = probe_media(src, ffmpeg_path)
    out_path = unique_output_path(out_dir, src.stem, target_fmt)

    cmd: list[str] = [ffmpeg_path, "-y", "-hide_banner"]
    if start_time is not None and start_time > 0:
        cmd.extend(["-ss", f"{start_time:.3f}"])
    cmd.extend(["-i", str(src)])
    if end_time is not None:
        clip_dur = end_time - (start_time or 0.0)
        if clip_dur > 0:
            cmd.extend(["-t", f"{clip_dur:.3f}"])

    if crop is not None and not crop.is_full():
        cmd.extend(["-vf", crop.to_ffmpeg_crop_filter()])

    if target_fmt == "webm":
        cmd.extend(["-c:v", "libvpx", "-b:v", "2M"])
        if video_only:
            cmd.append("-an")
        else:
            cmd.extend(["-c:a", "libvorbis", "-b:a", "192k"])
    elif target_fmt == "avi":
        cmd.extend(["-c:v", "mpeg4", "-q:v", "4"])
        if video_only:
            cmd.append("-an")
        else:
            cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k"])
    else:
        # mp4, mkv, mov
        cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"])
        if video_only:
            cmd.append("-an")
        else:
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "44100"])
        if target_fmt in ("mp4", "mov"):
            cmd.extend(["-movflags", "+faststart"])

    cmd.append(str(out_path))

    eff_dur = media.duration
    if end_time is not None:
        eff_dur = max(0.1, end_time - (start_time or 0.0))
    elif start_time is not None and media.duration:
        eff_dur = max(0.1, media.duration - start_time)

    run_ffmpeg_with_progress(
        cmd,
        duration=eff_dur,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        status_prefix="Zpracovávám / ořezávám video",
    )
    return out_path


def download_media(
    request: DownloadRequest,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    """Download video or audio from YouTube, Twitter/X, Instagram, TikTok, and more."""
    clean_url = request.url.strip()
    if not clean_url:
        raise ValueError("Zadejte prosím platný odkaz (URL).")

    if request.start_time is not None and request.start_time < 0:
        raise ValueError("Čas začátku nesmí být záporný.")
    if request.end_time is not None and request.end_time <= 0:
        raise ValueError("Čas konce musí být větší než 0.")
    if (
        request.start_time is not None
        and request.end_time is not None
        and request.end_time <= request.start_time
    ):
        raise ValueError("Čas konce musí být větší než čas začátku.")

    has_trim = request.start_time is not None or request.end_time is not None
    has_crop = request.crop is not None and not request.crop.is_full()
    needs_video_process = has_trim or has_crop

    ffmpeg_path = require_ffmpeg(request.custom_ffmpeg_path)
    out_dir = Path(request.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    target_fmt = normalize_format(request.target_format)
    is_audio_mode = request.mode == "audio"

    # For audio mode, download raw stream + thumbnail into an isolated temp folder
    # and run ONE clean FFmpeg pass embedding cover art into MP3/M4A.
    if is_audio_mode:
        bitrate = request.audio_bitrate if (request.audio_bitrate and request.audio_bitrate != "0") else "320"
        hook_paths: list[Path] = []

        def _audio_dl_hook(d: dict[str, Any]) -> None:
            if cancel_event and cancel_event.is_set():
                raise CancelledError("Stahování bylo zrušeno uživatelem.")
            status = d.get("status")
            if status == "downloading" and progress_cb:
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                pct = (downloaded / total * 70.0) if total > 0 else 0.0
                speed = d.get("speed")
                eta = d.get("eta")
                parts = [f"Stahuji audio… {pct / 0.7:.0f}%" if total > 0 else "Stahuji audio…"]
                if speed:
                    parts.append(f"{format_size(speed)}/s")
                if eta is not None:
                    parts.append(f"ETA {format_duration(eta)}")
                progress_cb(min(70.0, pct), " • ".join(parts))
            elif status == "finished":
                fn = d.get("filename")
                if fn:
                    hook_paths.append(Path(fn))
                if progress_cb:
                    progress_cb(72.0, f"Staženo, převádím na {target_fmt.upper()} s obalem (FFmpeg)…")

        with tempfile.TemporaryDirectory(prefix="multitool_audio_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            if request.filename_override:
                safe_name = sanitize_filename(request.filename_override)
                outtmpl = str(tmp_path / f"{safe_name}.%(ext)s")
            else:
                outtmpl = str(tmp_path / "%(title).140B.%(ext)s")

            opts = _base_ydl_opts(request.cookies_browser)
            opts.update({
                "format": build_ydl_format_selector("audio", request.quality, target_fmt),
                "outtmpl": outtmpl,
                "ffmpeg_location": ffmpeg_path,
                "noplaylist": not request.allow_playlist,
                "progress_hooks": [_audio_dl_hook],
                "writethumbnail": target_fmt in ("mp3", "m4a"),
                "restrictfilenames": False,
                "windowsfilenames": True,
                "overwrites": True,
            })

            if progress_cb:
                progress_cb(2.0, f"Připojuji se ({detect_platform(clean_url)})…")

            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(clean_url, download=True)

            raw_files = [
                p for p in _collect_existing_paths(info, hook_paths)
                if p.suffix.lower() not in _THUMB_EXTS
            ]
            if not raw_files:
                raw_files = [
                    p for p in sorted(tmp_path.iterdir())
                    if p.is_file() and not p.name.endswith(".part") and p.suffix.lower() not in _THUMB_EXTS
                ]
            if not raw_files:
                raise RuntimeError("Nepodařilo se stáhnout žádný audio soubor z tohoto odkazu.")

            final_files: list[Path] = []
            total_items = len(raw_files)
            for idx, raw_file in enumerate(raw_files):
                if cancel_event and cancel_event.is_set():
                    raise CancelledError("Stahování bylo zrušeno uživatelem.")

                cover_jpg = _prepare_cover_jpg(raw_file, tmp_path) if target_fmt in ("mp3", "m4a") else None

                def _conv_cb(pct: float, msg: str, i: int = idx) -> None:
                    if progress_cb:
                        overall = 72.0 + ((i + pct / 100.0) / total_items) * 27.0
                        progress_cb(min(99.0, overall), msg)

                converted = _transcode_audio_single_pass(
                    src=raw_file,
                    out_dir=out_dir,
                    target_fmt=target_fmt,
                    bitrate=bitrate,
                    ffmpeg_path=ffmpeg_path,
                    cover_path=cover_jpg,
                    start_time=request.start_time,
                    end_time=request.end_time,
                    progress_cb=_conv_cb,
                    cancel_event=cancel_event,
                )
                final_files.append(converted)

        if progress_cb:
            progress_cb(100.0, "Stahování dokončeno!")
        return final_files

    # Video / Video-only mode: download into a same-drive temp dir inside out_dir,
    # then rename atomically (or trim/crop via FFmpeg if requested) into out_dir.
    hook_paths_vid: list[Path] = []
    dl_pct_cap = 72.0 if needs_video_process else 90.0

    def _video_progress_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise CancelledError("Stahování bylo zrušeno uživatelem.")
        status = d.get("status")
        if status == "downloading" and progress_cb:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            pct = (downloaded / total * dl_pct_cap) if total > 0 else 0.0
            speed = d.get("speed")
            eta = d.get("eta")
            parts = [f"Stahuji… {(downloaded / total * 100.0):.0f}%" if total > 0 else "Stahuji…"]
            if speed:
                parts.append(f"{format_size(speed)}/s")
            if eta is not None:
                parts.append(f"ETA {format_duration(eta)}")
            progress_cb(min(dl_pct_cap, pct), " • ".join(parts))
        elif status == "finished":
            fn = d.get("filename")
            if fn:
                hook_paths_vid.append(Path(fn))
            if progress_cb:
                msg = "Staženo, připravuji ořez videa (FFmpeg)…" if needs_video_process else "Spojuji video a zvuk (FFmpeg)…"
                progress_cb(dl_pct_cap + 2.0, msg)

    def _video_pp_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise CancelledError("Stahování bylo zrušeno uživatelem.")
        if d.get("status") == "finished":
            fp = d.get("info_dict", {}).get("filepath")
            if fp:
                hook_paths_vid.append(Path(fp))

    with tempfile.TemporaryDirectory(prefix=".multitool_dl_", dir=str(out_dir)) as stage_dir:
        stage_path = Path(stage_dir)
        if request.filename_override:
            safe_name = sanitize_filename(request.filename_override)
            outtmpl = str(stage_path / f"{safe_name}.%(ext)s")
        else:
            outtmpl = str(stage_path / "%(title).140B.%(ext)s")

        opts = _base_ydl_opts(request.cookies_browser)
        opts.update({
            "format": build_ydl_format_selector(request.mode, request.quality, target_fmt),
            "outtmpl": outtmpl,
            "ffmpeg_location": ffmpeg_path,
            "noplaylist": not request.allow_playlist,
            "progress_hooks": [_video_progress_hook],
            "postprocessor_hooks": [_video_pp_hook],
            "restrictfilenames": False,
            "windowsfilenames": True,
            "overwrites": True,
            "nopostoverwrites": False,
        })

        if target_fmt in ("mp4", "mkv", "webm"):
            opts["merge_output_format"] = target_fmt
        elif not needs_video_process:
            opts["postprocessors"] = [{
                "key": "FFmpegVideoConvertor",
                "preferedformat": target_fmt,
            }]

        if progress_cb:
            progress_cb(2.0, f"Připojuji se ({detect_platform(clean_url)})…")

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(clean_url, download=True)

        staged_files = _collect_existing_paths(info, hook_paths_vid)
        if not staged_files:
            staged_files = [
                p for p in sorted(stage_path.iterdir())
                if p.is_file() and not p.name.endswith(".part")
            ]

        downloaded_files: list[Path] = []
        total_staged = max(1, len(staged_files))
        for idx, sf in enumerate(staged_files):
            if needs_video_process:
                def _trim_cb(pct: float, msg: str, i: int = idx) -> None:
                    if progress_cb:
                        overall = 74.0 + ((i + pct / 100.0) / total_staged) * 25.0
                        progress_cb(min(99.0, overall), msg)

                trimmed = _trim_video_single_pass(
                    src=sf,
                    out_dir=out_dir,
                    target_fmt=target_fmt,
                    ffmpeg_path=ffmpeg_path,
                    start_time=request.start_time,
                    end_time=request.end_time,
                    crop=request.crop,
                    video_only=(request.mode == "video_only"),
                    progress_cb=_trim_cb,
                    cancel_event=cancel_event,
                )
                downloaded_files.append(trimmed)
            else:
                ext = sf.suffix.lstrip(".").lower() or target_fmt
                dest = unique_output_path(out_dir, sf.stem, ext)
                shutil.move(str(sf), str(dest))
                downloaded_files.append(dest)

    if progress_cb:
        progress_cb(100.0, "Stahování dokončeno!")

    return downloaded_files
