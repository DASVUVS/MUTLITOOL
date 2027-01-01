"""GIF Studio engine: Video -> GIF with 2-pass palettegen and URL -> GIF/Video/Format."""

from __future__ import annotations

import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import requests

from multitool.core.converter import ConversionOptions, convert_file
from multitool.core.downloader import DownloadRequest, download_media
from multitool.utils.crop_utils import CropRect
from multitool.utils.ffmpeg_helper import (
    CancelledError,
    ProgressCallback,
    probe_media,
    require_ffmpeg,
    run_ffmpeg_with_progress,
)
from multitool.utils.file_utils import sanitize_filename, unique_output_path

GIF_QUALITY_PRESETS: dict[str, tuple[str, int, str]] = {
    # key: (label, max_colors, dither)
    "high": ("★ Vysoká kvalita — 256 barev (doporučeno)", 256, "sierra2_4a"),
    "medium": ("Vyvážená (128 barev)", 128, "bayer:bayer_scale=3"),
    "compact": ("Kompaktní / Discord (64 barev, malá velikost)", 64, "bayer:bayer_scale=2"),
}

URL_GIF_OUTPUT_FORMATS: list[tuple[str, str]] = [
    ("gif", "★ GIF — animovaný obrázek (doporučeno)"),
    ("mp4", "MP4 (video)"),
    ("webm", "WEBM (webové video)"),
    ("mov", "MOV (QuickTime video)"),
    ("mkv", "MKV (video)"),
    ("mp3", "MP3 (pouze zvuk)"),
]


@dataclass
class GifSettings:
    """Customizable settings for GIF creation."""

    start_time: float | None = None   # seconds
    end_time: float | None = None     # seconds
    fps: int = 15                     # 5..30
    width: int | None = 480           # None = original width
    speed: float = 1.0                # 0.25..4.0
    quality: str = "high"             # "high", "medium", "compact"
    loop: int = 0                     # 0 = infinite, -1 = play once, N = loop N times
    reverse: bool = False
    boomerang: bool = False
    crop: CropRect | None = None


def _build_gif_video_filter(settings: GifSettings) -> str:
    """Construct the FFmpeg video filter chain before palettegen/paletteuse."""
    filters: list[str] = []

    if settings.crop is not None and not settings.crop.is_full():
        filters.append(settings.crop.to_ffmpeg_crop_filter())

    if settings.speed != 1.0 and settings.speed > 0:
        pts_factor = 1.0 / settings.speed
        filters.append(f"setpts={pts_factor:.4f}*PTS")

    fps = max(1, min(60, int(settings.fps)))
    filters.append(f"fps={fps}")

    if settings.width and settings.width > 0:
        filters.append(f"scale={int(settings.width)}:-1:flags=lanczos")

    if settings.reverse and not settings.boomerang:
        filters.append("reverse")

    return ",".join(filters)


def video_to_gif(
    input_path: str | Path,
    output_dir: str | Path,
    settings: GifSettings | None = None,
    custom_ffmpeg_path: str = "",
    output_stem: str | None = None,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Convert a video (or GIF) into an optimized high-quality GIF using 2-pass palettegen."""
    src = Path(input_path)
    if not src.is_file():
        raise FileNotFoundError(f"Vstupní video neexistuje: {src}")

    cfg = settings or GifSettings()
    if cfg.start_time is not None and cfg.end_time is not None and cfg.end_time <= cfg.start_time:
        raise ValueError("Koncový čas musí být větší než počáteční čas.")

    ffmpeg = require_ffmpeg(custom_ffmpeg_path)
    media = probe_media(src, custom_ffmpeg_path)

    # Calculate expected segment duration for progress calculation
    effective_duration = media.duration
    if effective_duration is not None:
        start = cfg.start_time or 0.0
        end = cfg.end_time if cfg.end_time is not None else effective_duration
        effective_duration = max(0.1, (end - start) / max(0.1, cfg.speed))
        if cfg.boomerang:
            effective_duration *= 2.0

    _, max_colors, dither = GIF_QUALITY_PRESETS.get(cfg.quality, GIF_QUALITY_PRESETS["high"])
    base_vf = _build_gif_video_filter(cfg)

    out_path = unique_output_path(output_dir, output_stem or src.stem, "gif")

    # Build trim arguments
    trim_args: list[str] = []
    if cfg.start_time is not None and cfg.start_time > 0:
        trim_args.extend(["-ss", f"{cfg.start_time:.3f}"])
    if cfg.end_time is not None:
        trim_args.extend(["-to", f"{cfg.end_time:.3f}"])

    with tempfile.TemporaryDirectory(prefix="multitool_gif_") as tmp_dir:
        palette_path = Path(tmp_dir) / "palette.png"

        if cfg.boomerang:
            # Forward + reversed clip concatenated cleanly
            filter_complex_pass1 = (
                f"[0:v]{base_vf},split[fwd][rev_in];"
                f"[rev_in]reverse[rev];"
                f"[fwd][rev]concat=n=2:v=1:a=0,"
                f"palettegen=max_colors={max_colors}:stats_mode=diff"
            )
            filter_complex_pass2 = (
                f"[0:v]{base_vf},split[fwd][rev_in];"
                f"[rev_in]reverse[rev];"
                f"[fwd][rev]concat=n=2:v=1:a=0[vid];"
                f"[vid][1:v]paletteuse=dither={dither}:diff_mode=rectangle"
            )
        else:
            filter_complex_pass1 = f"[0:v]{base_vf},palettegen=max_colors={max_colors}:stats_mode=diff"
            filter_complex_pass2 = f"[0:v]{base_vf}[vid];[vid][1:v]paletteuse=dither={dither}:diff_mode=rectangle"

        # Pass 1: Generate optimal color palette
        if progress_cb:
            progress_cb(5.0, "Fáze 1/2: Generuji barevnou paletu…")

        def _pass1_cb(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(5.0 + pct * 0.35, f"Fáze 1/2: Barevná paleta… {pct:.0f}%")

        cmd_pass1 = [
            ffmpeg, "-y", "-hide_banner",
            *trim_args,
            "-i", str(src),
            "-filter_complex", filter_complex_pass1,
            "-frames:v", "1",
            str(palette_path),
        ]
        run_ffmpeg_with_progress(
            cmd_pass1,
            duration=effective_duration,
            progress_cb=_pass1_cb,
            cancel_event=cancel_event,
            status_prefix="Fáze 1/2: Paleta",
        )

        if cancel_event and cancel_event.is_set():
            raise CancelledError("Operace byla zrušena uživatelem.")

        # Pass 2: Render GIF with generated palette
        def _pass2_cb(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(40.0 + pct * 0.59, f"Fáze 2/2: Vytvářím GIF… {pct:.0f}%")

        cmd_pass2 = [
            ffmpeg, "-y", "-hide_banner",
            *trim_args,
            "-i", str(src),
            "-i", str(palette_path),
            "-filter_complex", filter_complex_pass2,
            "-loop", str(cfg.loop),
            str(out_path),
        ]
        run_ffmpeg_with_progress(
            cmd_pass2,
            duration=effective_duration,
            progress_cb=_pass2_cb,
            cancel_event=cancel_event,
            status_prefix="Fáze 2/2: Vytvářím GIF",
        )

    if progress_cb:
        progress_cb(100.0, "GIF vytvořen!")
    return out_path


def process_url_to_gif_or_format(
    url: str,
    output_format: str,
    output_dir: str | Path,
    gif_settings: GifSettings | None = None,
    cookies_browser: str = "",
    custom_ffmpeg_path: str = "",
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download media from a social URL (Twitter/X, Instagram, TikTok, YouTube, or direct GIF)
    and export it as GIF (with custom settings), Video, or Audio as chosen by the user."""
    clean_url = url.strip()
    if not clean_url:
        raise ValueError("Zadejte prosím platný odkaz (URL).")

    fmt = output_format.lstrip(".").lower()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="multitool_url_gif_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        parsed_path = urlparse(clean_url).path.lower()

        if parsed_path.endswith(".gif"):
            # Direct GIF link download
            if progress_cb:
                progress_cb(10.0, "Stahuji přímý GIF soubor…")
            resp = requests.get(clean_url, timeout=30, stream=True)
            resp.raise_for_status()
            stem = sanitize_filename(Path(parsed_path).stem or "gif_download")
            downloaded = tmp_path / f"{stem}.gif"
            with downloaded.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if cancel_event and cancel_event.is_set():
                        raise CancelledError("Operace byla zrušena uživatelem.")
                    if chunk:
                        f.write(chunk)
        else:
            # Download via yt-dlp (handles Twitter GIFs which are MP4, Instagram Reels/posts, TikTok, YouTube)
            def _dl_cb(pct: float, msg: str) -> None:
                if progress_cb:
                    progress_cb(pct * 0.5, f"Stahování: {msg}")

            dl_mode = "audio" if fmt in ("mp3", "wav", "m4a", "ogg", "flac") else "video"
            dl_target = fmt if fmt != "gif" else "mp4"
            dl_crop = (gif_settings.crop if (gif_settings and fmt != "gif" and dl_mode == "video") else None)

            files = download_media(
                DownloadRequest(
                    url=clean_url,
                    output_dir=tmp_path,
                    mode=dl_mode,
                    target_format=dl_target,
                    quality="best",
                    cookies_browser=cookies_browser,
                    custom_ffmpeg_path=custom_ffmpeg_path,
                    crop=dl_crop,
                ),
                progress_cb=_dl_cb,
                cancel_event=cancel_event,
            )
            if not files:
                raise RuntimeError("Z tohoto odkazu se nepodařilo stáhnout žádné médium.")
            downloaded = files[0]

        if cancel_event and cancel_event.is_set():
            raise CancelledError("Operace byla zrušena uživatelem.")

        # Export into chosen format
        if fmt == "gif":
            def _gif_cb(pct: float, msg: str) -> None:
                if progress_cb:
                    progress_cb(50.0 + pct * 0.5, msg)

            return video_to_gif(
                input_path=downloaded,
                output_dir=out_dir,
                settings=gif_settings or GifSettings(),
                custom_ffmpeg_path=custom_ffmpeg_path,
                output_stem=downloaded.stem,
                progress_cb=_gif_cb,
                cancel_event=cancel_event,
            )

        # If already in the requested target format (from yt-dlp), just move it cleanly
        if downloaded.suffix.lstrip(".").lower() == fmt:
            dest = unique_output_path(out_dir, downloaded.stem, fmt)
            shutil.move(str(downloaded), str(dest))
            if progress_cb:
                progress_cb(100.0, "Hotovo!")
            return dest

        # Otherwise convert via Multiconverter (e.g. direct .gif -> .mp4)
        def _conv_cb(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(50.0 + pct * 0.5, msg)

        return convert_file(
            input_path=downloaded,
            target_format=fmt,
            output_dir=out_dir,
            options=ConversionOptions(custom_ffmpeg_path=custom_ffmpeg_path),
            progress_cb=_conv_cb,
            cancel_event=cancel_event,
        )
