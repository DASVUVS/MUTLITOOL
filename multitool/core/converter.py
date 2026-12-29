"""Multiconverter engine supporting Image, Video, Audio, and PDF conversions."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from PIL import Image

from multitool.utils.ffmpeg_helper import (
    CancelledError,
    ProgressCallback,
    probe_media,
    require_ffmpeg,
    run_ffmpeg_with_progress,
)
from multitool.utils.file_utils import unique_output_dir, unique_output_path


class FileCategory(str, Enum):
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    PDF = "pdf"
    OFFICE = "office"
    UNSUPPORTED = "unsupported"


CATEGORY_LABELS: dict[FileCategory, str] = {
    FileCategory.IMAGE: "Obrázek",
    FileCategory.VIDEO: "Video",
    FileCategory.AUDIO: "Audio",
    FileCategory.PDF: "PDF dokument",
    FileCategory.OFFICE: "Office dokument",
    FileCategory.UNSUPPORTED: "Nepodporovaný formát",
}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".ico", ".tiff", ".tif", ".gif"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".wmv", ".m4v", ".mpeg", ".mpg", ".ts", ".3gp"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".wma", ".aiff"}
PDF_EXTENSIONS = {".pdf"}
OFFICE_EXTENSIONS = {".pptx", ".ppt", ".docx", ".doc", ".xlsx", ".xls"}

# Target formats available for each detected category (only sensible conversions!)
TARGET_FORMATS: dict[FileCategory, list[str]] = {
    FileCategory.IMAGE: ["png", "jpg", "webp", "bmp", "ico", "tiff", "gif", "pdf"],
    FileCategory.VIDEO: ["mp4", "mkv", "webm", "mov", "avi", "gif", "mp3", "wav", "flac", "m4a", "ogg", "aac", "opus"],
    FileCategory.AUDIO: ["mp3", "wav", "flac", "m4a", "ogg", "aac", "opus"],
    FileCategory.PDF: ["png", "jpg", "webp", "txt", "docx"],
    FileCategory.OFFICE: ["pdf"],
    FileCategory.UNSUPPORTED: [],
}

RECOMMENDED_TARGET_BY_CATEGORY: dict[FileCategory, str] = {
    FileCategory.IMAGE: "png",
    FileCategory.VIDEO: "mp4",
    FileCategory.AUDIO: "mp3",
    FileCategory.PDF: "png",
    FileCategory.OFFICE: "pdf",
}

FORMAT_DESCRIPTIONS: dict[str, str] = {
    "png": "PNG — bezztrátový obrázek s průhledností",
    "jpg": "JPG — komprimovaný obrázek (malá velikost)",
    "webp": "WEBP — moderní webový obrázek",
    "bmp": "BMP — nekomprimovaná bitmapa",
    "ico": "ICO — ikona pro Windows",
    "tiff": "TIFF — vysoce kvalitní rastrový obrázek",
    "gif": "GIF — animovaný nebo statický GIF",
    "pdf": "PDF — dokument",
    "mp4": "MP4 — univerzální video (H.264 + AAC)",
    "mkv": "MKV — Matroska video kontejner",
    "webm": "WEBM — webové video (VP9 + Opus)",
    "mov": "MOV — Apple QuickTime video",
    "avi": "AVI — starší video kontejner",
    "mp3": "MP3 — univerzální audio",
    "wav": "WAV — nekomprimované bezztrátové audio",
    "flac": "FLAC — bezztrátové komprimované audio",
    "m4a": "M4A — AAC audio (Apple / moderní)",
    "ogg": "OGG — Vorbis audio",
    "aac": "AAC — efektivní audio formát",
    "opus": "OPUS — moderní nízkobitratové audio",
    "txt": "TXT — čistý text z PDF",
    "docx": "DOCX — Microsoft Word dokument",
}


@dataclass
class ConversionOptions:
    """User-configurable conversion settings."""

    image_quality: int = 90          # 10..100 for JPG/WEBP
    video_resolution: str = ""       # "", "2160", "1440", "1080", "720", "480"
    video_crf: int = 23              # 18 (high), 23 (medium), 28 (compact)
    audio_bitrate: str = "192k"      # "320k", "256k", "192k", "128k"
    pdf_dpi: int = 200               # 150, 200, 300
    custom_ffmpeg_path: str = ""


def detect_category(file_path: str | Path) -> FileCategory:
    """Detect the media category of a file from its extension."""
    ext = Path(file_path).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return FileCategory.IMAGE
    if ext in VIDEO_EXTENSIONS:
        return FileCategory.VIDEO
    if ext in AUDIO_EXTENSIONS:
        return FileCategory.AUDIO
    if ext in PDF_EXTENSIONS:
        return FileCategory.PDF
    if ext in OFFICE_EXTENSIONS:
        return FileCategory.OFFICE
    return FileCategory.UNSUPPORTED


def get_supported_targets(file_path: str | Path) -> list[str]:
    """Return sensible target formats for the given input file."""
    ext = Path(file_path).suffix.lower()
    category = detect_category(file_path)
    targets = list(TARGET_FORMATS.get(category, []))
    # Animated GIFs can also be converted into video formats
    if ext == ".gif":
        for vid_fmt in ("mp4", "webm", "mov", "mkv"):
            if vid_fmt not in targets:
                targets.append(vid_fmt)
    return targets


def _flatten_to_rgb(img: Image.Image) -> Image.Image:
    """Flatten transparency onto a white background for formats without alpha."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[3])
        return background
    return img.convert("RGB")


def _convert_image(
    src: Path,
    target_fmt: str,
    output_dir: Path,
    options: ConversionOptions,
    progress_cb: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> Path:
    if cancel_event and cancel_event.is_set():
        raise CancelledError("Operace byla zrušena.")

    # Handle GIF -> Video via FFmpeg
    if src.suffix.lower() == ".gif" and target_fmt in ("mp4", "webm", "mov", "mkv"):
        return _convert_video_or_audio(src, target_fmt, output_dir, options, progress_cb, cancel_event)

    if progress_cb:
        progress_cb(15.0, f"Načítám obrázek {src.name}…")

    out_path = unique_output_path(output_dir, src.stem, target_fmt)

    with Image.open(src) as img:
        if progress_cb:
            progress_cb(55.0, f"Ukládám jako .{target_fmt.upper()}…")

        if target_fmt == "jpg":
            _flatten_to_rgb(img).save(out_path, format="JPEG", quality=options.image_quality, optimize=True)
        elif target_fmt == "png":
            img.save(out_path, format="PNG", optimize=True)
        elif target_fmt == "webp":
            save_img = img.convert("RGBA") if img.mode in ("RGBA", "LA", "P") else img.convert("RGB")
            save_img.save(out_path, format="WEBP", quality=options.image_quality, method=4)
        elif target_fmt == "bmp":
            _flatten_to_rgb(img).save(out_path, format="BMP")
        elif target_fmt == "tiff":
            img.save(out_path, format="TIFF")
        elif target_fmt == "gif":
            img.convert("RGBA").save(out_path, format="GIF")
        elif target_fmt == "ico":
            ico_img = img.convert("RGBA")
            max_dim = max(ico_img.size)
            sizes = [s for s in [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)] if s[0] <= max(max_dim, 32)]
            if not sizes:
                sizes = [(32, 32)]
            ico_img.save(out_path, format="ICO", sizes=sizes)
        elif target_fmt == "pdf":
            _flatten_to_rgb(img).save(out_path, format="PDF", resolution=150.0)
        else:
            raise ValueError(f"Nepodporovaný cílový formát obrázku: {target_fmt}")

    if progress_cb:
        progress_cb(100.0, "Hotovo")
    return out_path


def _convert_pdf(
    src: Path,
    target_fmt: str,
    output_dir: Path,
    options: ConversionOptions,
    progress_cb: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> Path:
    import pymupdf

    if progress_cb:
        progress_cb(5.0, f"Otevírám PDF {src.name}…")

    doc = pymupdf.open(src)
    try:
        total_pages = len(doc)
        if total_pages == 0:
            raise RuntimeError("PDF soubor neobsahuje žádné stránky.")

        if target_fmt == "txt":
            out_path = unique_output_path(output_dir, src.stem, "txt")
            texts: list[str] = []
            for idx, page in enumerate(doc):
                if cancel_event and cancel_event.is_set():
                    raise CancelledError("Operace byla zrušena.")
                texts.append(f"--- Strana {idx + 1} ---\n{page.get_text('text')}")
                if progress_cb:
                    progress_cb(((idx + 1) / total_pages) * 95.0, f"Extrahuji text (strana {idx + 1}/{total_pages})…")
            out_path.write_text("\n\n".join(texts), encoding="utf-8")
            if progress_cb:
                progress_cb(100.0, "Hotovo")
            return out_path

        if target_fmt == "docx":
            from docx import Document

            out_path = unique_output_path(output_dir, src.stem, "docx")
            word_doc = Document()
            for idx, page in enumerate(doc):
                if cancel_event and cancel_event.is_set():
                    raise CancelledError("Operace byla zrušena.")
                page_text = page.get_text("text").strip()
                if page_text:
                    for paragraph in page_text.split("\n\n"):
                        cleaned = paragraph.strip()
                        if cleaned:
                            word_doc.add_paragraph(cleaned)
                if idx < total_pages - 1:
                    word_doc.add_page_break()
                if progress_cb:
                    progress_cb(((idx + 1) / total_pages) * 95.0, f"Převádím do DOCX (strana {idx + 1}/{total_pages})…")
            word_doc.save(str(out_path))
            if progress_cb:
                progress_cb(100.0, "Hotovo")
            return out_path

        if target_fmt in ("png", "jpg", "webp"):
            zoom = options.pdf_dpi / 72.0
            matrix = pymupdf.Matrix(zoom, zoom)

            if total_pages == 1:
                out_path = unique_output_path(output_dir, src.stem, target_fmt)
                pix = doc[0].get_pixmap(matrix=matrix, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                if target_fmt == "png":
                    img.save(out_path, format="PNG", optimize=True)
                elif target_fmt == "jpg":
                    img.save(out_path, format="JPEG", quality=options.image_quality, optimize=True)
                else:
                    img.save(out_path, format="WEBP", quality=options.image_quality)
                if progress_cb:
                    progress_cb(100.0, "Hotovo")
                return out_path

            pages_dir = unique_output_dir(output_dir, f"{src.stem}_{target_fmt}")
            for idx, page in enumerate(doc):
                if cancel_event and cancel_event.is_set():
                    raise CancelledError("Operace byla zrušena.")
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                page_file = pages_dir / f"strana_{idx + 1:03d}.{target_fmt}"
                if target_fmt == "png":
                    img.save(page_file, format="PNG", optimize=True)
                elif target_fmt == "jpg":
                    img.save(page_file, format="JPEG", quality=options.image_quality, optimize=True)
                else:
                    img.save(page_file, format="WEBP", quality=options.image_quality)
                if progress_cb:
                    progress_cb(((idx + 1) / total_pages) * 95.0, f"Renderuji stranu {idx + 1}/{total_pages}…")
            if progress_cb:
                progress_cb(100.0, f"Hotovo ({total_pages} stran)")
            return pages_dir

        raise ValueError(f"Nepodporovaný cílový formát pro PDF: {target_fmt}")
    finally:
        doc.close()


def _convert_video_or_audio(
    src: Path,
    target_fmt: str,
    output_dir: Path,
    options: ConversionOptions,
    progress_cb: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> Path:
    ffmpeg = require_ffmpeg(options.custom_ffmpeg_path)
    media = probe_media(src, options.custom_ffmpeg_path)

    # Video -> GIF delegates to high-quality 2-pass GIF maker
    if target_fmt == "gif":
        from multitool.core.gif_maker import GifSettings, video_to_gif

        return video_to_gif(
            input_path=src,
            output_dir=output_dir,
            settings=GifSettings(fps=15, width=480, quality="high"),
            custom_ffmpeg_path=options.custom_ffmpeg_path,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    out_path = unique_output_path(output_dir, src.stem, target_fmt)
    cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(src)]

    # Audio-only targets (from audio or extracted from video)
    audio_targets = {"mp3", "wav", "flac", "m4a", "ogg", "aac", "opus"}
    if target_fmt in audio_targets:
        cmd.extend(["-vn"])
        if target_fmt == "mp3":
            cmd.extend([
                "-c:a", "libmp3lame",
                "-b:a", options.audio_bitrate,
                "-ar", "44100",
                "-ac", "2",
                "-id3v2_version", "3",
                "-write_id3v1", "1",
            ])
        elif target_fmt == "wav":
            cmd.extend(["-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2"])
        elif target_fmt == "flac":
            cmd.extend(["-c:a", "flac"])
        elif target_fmt == "m4a":
            cmd.extend(["-c:a", "aac", "-b:a", options.audio_bitrate, "-ar", "44100", "-ac", "2", "-movflags", "+faststart"])
        elif target_fmt == "aac":
            cmd.extend(["-c:a", "aac", "-b:a", options.audio_bitrate])
        elif target_fmt == "ogg":
            cmd.extend(["-c:a", "libvorbis", "-b:a", options.audio_bitrate])
        elif target_fmt == "opus":
            cmd.extend(["-c:a", "libopus", "-b:a", options.audio_bitrate])
        cmd.append(str(out_path))
        run_ffmpeg_with_progress(
            cmd,
            duration=media.duration,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            status_prefix=f"Převádím na {target_fmt.upper()}",
        )
        return out_path

    # Video targets
    vf_filters: list[str] = []
    if options.video_resolution:
        vf_filters.append(f"scale=-2:{options.video_resolution}")
    elif src.suffix.lower() == ".gif":
        # H.264 requires even dimensions
        vf_filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")

    if vf_filters:
        cmd.extend(["-vf", ",".join(vf_filters)])

    if target_fmt == "mp4":
        cmd.extend([
            "-c:v", "libx264",
            "-crf", str(options.video_crf),
            "-preset", "medium",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", options.audio_bitrate,
            "-movflags", "+faststart",
        ])
    elif target_fmt == "mkv":
        cmd.extend([
            "-c:v", "libx264",
            "-crf", str(options.video_crf),
            "-preset", "medium",
            "-c:a", "aac",
            "-b:a", options.audio_bitrate,
        ])
    elif target_fmt == "mov":
        cmd.extend([
            "-c:v", "libx264",
            "-crf", str(options.video_crf),
            "-preset", "medium",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", options.audio_bitrate,
        ])
    elif target_fmt == "webm":
        cmd.extend([
            "-c:v", "libvpx-vp9",
            "-crf", str(min(40, options.video_crf + 8)),
            "-b:v", "0",
            "-c:a", "libopus",
            "-b:a", options.audio_bitrate,
        ])
    elif target_fmt == "avi":
        cmd.extend([
            "-c:v", "mpeg4",
            "-q:v", "5",
            "-c:a", "libmp3lame",
            "-b:a", options.audio_bitrate,
        ])
    else:
        raise ValueError(f"Nepodporovaný cílový video formát: {target_fmt}")

    cmd.append(str(out_path))
    run_ffmpeg_with_progress(
        cmd,
        duration=media.duration,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        status_prefix=f"Převádím na {target_fmt.upper()}",
    )
    return out_path


def convert_file(
    input_path: str | Path,
    target_format: str,
    output_dir: str | Path,
    options: ConversionOptions | None = None,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Convert a single file to the requested target format."""
    src = Path(input_path)
    if not src.is_file():
        raise FileNotFoundError(f"Vstupní soubor neexistuje: {src}")

    fmt = target_format.lstrip(".").lower()
    allowed = get_supported_targets(src)
    if fmt not in allowed:
        raise ValueError(
            f"Převod z '{src.suffix}' na '{fmt}' není podporován. Podporované formáty: {', '.join(allowed)}"
        )

    opts = options or ConversionOptions()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    category = detect_category(src)
    if category == FileCategory.IMAGE:
        return _convert_image(src, fmt, out_dir, opts, progress_cb, cancel_event)
    if category == FileCategory.PDF:
        return _convert_pdf(src, fmt, out_dir, opts, progress_cb, cancel_event)
    if category == FileCategory.OFFICE:
        from multitool.core.office_converter import convert_office_to_pdf

        return convert_office_to_pdf(src, out_dir, progress_cb, cancel_event)
    if category in (FileCategory.VIDEO, FileCategory.AUDIO):
        return _convert_video_or_audio(src, fmt, out_dir, opts, progress_cb, cancel_event)

    raise ValueError(f"Nepodporovaný vstupní soubor: {src.name}")
