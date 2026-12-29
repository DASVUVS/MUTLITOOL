"""End-to-end tests for Multiconverter (Image, PDF, Audio, Video)."""

from __future__ import annotations

import math
import struct
import subprocess
import wave
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from PIL import Image

from multitool.core.converter import (
    ConversionOptions,
    FileCategory,
    convert_file,
    detect_category,
    get_supported_targets,
)
from multitool.utils.ffmpeg_helper import require_ffmpeg


def _create_sample_wav(path: Path, duration_sec: float = 0.6, sample_rate: int = 22050) -> Path:
    n_frames = int(duration_sec * sample_rate)
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(16000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return path


def _create_sample_mp4(path: Path) -> Path:
    ffmpeg = require_ffmpeg()
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=1.2:size=320x240:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(path),
        ],
        check=True,
    )
    return path


def test_category_detection_and_sensible_targets() -> None:
    assert detect_category("photo.png") == FileCategory.IMAGE
    assert detect_category("clip.mp4") == FileCategory.VIDEO
    assert detect_category("song.mp3") == FileCategory.AUDIO
    assert detect_category("doc.pdf") == FileCategory.PDF
    assert detect_category("archive.zip") == FileCategory.UNSUPPORTED

    # Sensible format constraints: video cannot convert to pdf or png
    vid_targets = get_supported_targets("clip.mp4")
    assert "mp3" in vid_targets
    assert "gif" in vid_targets
    assert "pdf" not in vid_targets
    assert "png" not in vid_targets

    # Audio cannot convert to mp4 or jpg
    aud_targets = get_supported_targets("song.mp3")
    assert "wav" in aud_targets
    assert "mp4" not in aud_targets
    assert "jpg" not in aud_targets

    # Animated GIF can convert to MP4
    gif_targets = get_supported_targets("anim.gif")
    assert "mp4" in gif_targets
    assert "png" in gif_targets


def test_image_conversions_including_rgba_to_jpg_ico_pdf(tmp_path: Path) -> None:
    src = tmp_path / "sample_rgba.png"
    img = Image.new("RGBA", (128, 128), (100, 150, 240, 180))
    img.save(src)

    out_dir = tmp_path / "out"
    for fmt in ("jpg", "webp", "bmp", "ico", "pdf"):
        out = convert_file(src, fmt, out_dir)
        assert out.exists() and out.stat().st_size > 0
        assert out.suffix == f".{fmt}"

    # Invalid conversion rejected
    with pytest.raises(ValueError):
        convert_file(src, "mp3", out_dir)


def test_pdf_conversions_to_images_txt_docx(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Prvni strana testovaciho PDF")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Druha strana testovaciho PDF")
    doc.save(pdf_path)
    doc.close()

    out_dir = tmp_path / "out"

    # Multi-page PDF -> PNG folder
    png_dir = convert_file(pdf_path, "png", out_dir, ConversionOptions(pdf_dpi=150))
    assert png_dir.is_dir()
    pages = sorted(png_dir.glob("*.png"))
    assert len(pages) == 2

    # PDF -> TXT
    txt_file = convert_file(pdf_path, "txt", out_dir)
    txt_content = txt_file.read_text(encoding="utf-8")
    assert "Prvni strana" in txt_content
    assert "Druha strana" in txt_content

    # PDF -> DOCX
    docx_file = convert_file(pdf_path, "docx", out_dir)
    word = Document(str(docx_file))
    joined = "\n".join(p.text for p in word.paragraphs)
    assert "Prvni strana" in joined


def test_audio_and_video_conversions(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"

    # Audio WAV -> MP3 & FLAC
    wav_src = _create_sample_wav(tmp_path / "tone.wav")
    mp3_out = convert_file(wav_src, "mp3", out_dir)
    assert mp3_out.exists() and mp3_out.stat().st_size > 1000
    flac_out = convert_file(wav_src, "flac", out_dir)
    assert flac_out.exists() and flac_out.stat().st_size > 1000

    # Video MP4 -> MKV, MP3 audio extraction, and GIF
    mp4_src = _create_sample_mp4(tmp_path / "clip.mp4")
    mkv_out = convert_file(mp4_src, "mkv", out_dir)
    assert mkv_out.exists() and mkv_out.stat().st_size > 1000

    extracted_mp3 = convert_file(mp4_src, "mp3", out_dir)
    assert extracted_mp3.exists() and extracted_mp3.stat().st_size > 1000
