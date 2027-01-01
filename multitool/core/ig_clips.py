"""IG Clips engine: 9:16 vertical split-screen (Webcam + Content) + auto-webcam detection + local AI subtitles."""

from __future__ import annotations

import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from multitool.config import get_app_data_dir
from multitool.core.downloader import DownloadRequest, download_media
from multitool.utils.crop_utils import CropRect
from multitool.utils.ffmpeg_helper import (
    CancelledError,
    ProgressCallback,
    get_subprocess_flags,
    probe_media,
    require_ffmpeg,
    run_ffmpeg_with_progress,
)
from multitool.utils.file_utils import unique_output_path


WEBCAM_RATIO_CHOICES: list[tuple[float, str]] = [
    (0.30, "30 % Webka / 70 % Obsah"),
    (0.35, "35 % Webka / 65 % Obsah"),
    (0.40, "★ 40 % Webka / 60 % Obsah (doporučeno)"),
    (0.45, "45 % Webka / 55 % Obsah"),
    (0.50, "50 % Webka / 50 % Obsah (půl na půl)"),
]

SUBTITLE_MODEL_CHOICES: list[tuple[str, str]] = [
    ("tiny", "Tiny (~75 MB — nejrychlejší, základní)"),
    ("base", "Base (~145 MB — rychlý)"),
    ("small", "★ Small (~465 MB — nejlepší pro češtinu, doporučeno)"),
    ("medium", "Medium (~1.5 GB — maximální přesnost)"),
]

SUBTITLE_LANG_CHOICES: list[tuple[str, str]] = [
    ("cs", "★ Čeština (doporučeno)"),
    ("auto", "Automatická detekce jazyka"),
    ("en", "Angličtina"),
    ("sk", "Slovenština"),
]

SUBTITLE_STYLE_CHOICES: list[tuple[str, str]] = [
    ("reels", "★ Reels / TikTok (tučné bílé + žluté zvýraznění slova)"),
    ("classic", "Klasické bílé s černým obrysem"),
    ("box", "Bílé v tmavém rámečku"),
]

SUBTITLE_POS_CHOICES: list[tuple[str, str]] = [
    ("seam", "★ Na předělu u webky (doporučeno)"),
    ("bottom", "V dolní části obrazu"),
    ("top", "V horní části obrazu"),
]

RESOLUTION_CHOICES: list[tuple[tuple[int, int], str]] = [
    ((1080, 1920), "★ Full HD 1080×1920 — 9:16 (doporučeno)"),
    ((720, 1280), "HD 720×1280 — 9:16 (rychlejší)"),
]


@dataclass
class SubtitleWord:
    """Single word with start/end timestamps (seconds)."""

    text: str
    start: float
    end: float


@dataclass
class SubtitleCue:
    """One displayed subtitle chunk (2–5 words) with optional per-word timings."""

    start: float
    end: float
    text: str
    words: list[SubtitleWord] = field(default_factory=list)


@dataclass
class IgClipSettings:
    """Full configuration for rendering a 9:16 IG/TikTok/Shorts split-screen clip."""

    webcam_crop: CropRect = field(default_factory=lambda: CropRect(0.70, 0.02, 0.28, 0.34))
    content_crop: CropRect = field(default_factory=lambda: CropRect(0.08, 0.05, 0.62, 0.90))
    webcam_position: str = "top"             # "top" or "bottom"
    webcam_ratio: float = 0.40               # fraction of output height for webcam (0.25..0.60)
    output_size: tuple[int, int] = (1080, 1920)
    start_time: float | None = None
    end_time: float | None = None
    subtitles_enabled: bool = True
    subtitle_language: str = "cs"            # "cs", "auto", "en", "sk"
    subtitle_model: str = "small"            # "tiny", "base", "small", "medium"
    subtitle_style: str = "reels"            # "reels", "classic", "box"
    subtitle_position: str = "seam"          # "seam", "bottom", "top"
    subtitle_font_size: int = 62             # 44..84
    precomputed_cues: list[SubtitleCue] | None = None


def get_whisper_models_dir() -> Path:
    """Persistent cache directory for downloaded Whisper speech models."""
    d = get_app_data_dir() / "models" / "whisper"
    d.mkdir(parents=True, exist_ok=True)
    return d


def auto_detect_webcam_and_content(frame_bytes: bytes | None) -> tuple[CropRect, CropRect, str]:
    """Automatically detect webcam overlay region and main content region from a video frame.

    Uses OpenCV Haar frontal face detection (when available) to locate a streamer face
    in a corner/side of the frame, expands a clean webcam crop around it, and assigns
    the opposite main region to the content crop.

    Returns (webcam_crop, content_crop, info_message).
    """
    default_cam = CropRect(0.70, 0.03, 0.28, 0.34)
    default_content = CropRect(0.10, 0.04, 0.60, 0.92)

    if not frame_bytes:
        return default_cam, default_content, "Výchozí rozložení (přetáhněte rámečky dle potřeby)."

    try:
        import cv2
        import numpy as np

        arr = np.frombuffer(frame_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return default_cam, default_content, "Výchozí rozložení (přetáhněte rámečky dle potřeby)."

        h, w = img.shape[:2]
        if w < 32 or h < 32:
            return default_cam, default_content, "Výchozí rozložení."

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        gray = cv2.equalizeHist(gray)

        cascade_path = str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
        detector = cv2.CascadeClassifier(cascade_path)
        faces = detector.detectMultiScale(
            gray,
            scaleFactor=1.12,
            minNeighbors=4,
            minSize=(max(24, int(w * 0.04)), max(24, int(h * 0.04))),
        )

        if len(faces) == 0:
            return (
                default_cam,
                default_content,
                "Obličej nebyl na tomto snímku automaticky rozpoznán — nastaveno výchozí rozložení, doladit lze tažením.",
            )

        # Prefer a face located near a corner/side (classic Twitch/YouTube webcam overlay);
        # fall back to the largest detected face.
        def _corner_score(f: tuple[int, int, int, int]) -> float:
            fx, fy, fw, fh = f
            cx = (fx + fw / 2.0) / w
            cy = (fy + fh / 2.0) / h
            dist_from_center = ((cx - 0.5) ** 2 + (cy - 0.5) ** 2) ** 0.5
            area = (fw * fh) / float(w * h)
            return dist_from_center * 2.0 + min(0.2, area * 3.0)

        best_x, best_y, best_w, best_h = max(faces, key=_corner_score)
        fcx = (best_x + best_w / 2.0) / w
        fcy = (best_y + best_h / 2.0) / h

        # Build a comfortable webcam framing box around the face (approx 3.0x face width, 2.4x face height)
        cam_w = max(0.22, min(0.45, (best_w / w) * 3.0))
        cam_h = max(0.24, min(0.50, (best_h / h) * 2.5))
        cam_x = max(0.0, min(1.0 - cam_w, fcx - cam_w / 2.0))
        cam_y = max(0.0, min(1.0 - cam_h, fcy - cam_h * 0.42))
        cam_crop = CropRect(cam_x, cam_y, cam_w, cam_h).clamped()

        # Assign the main content box to the largest clean area opposite the webcam
        if fcx >= 0.55:
            # Webcam is on the right -> content occupies left/center
            content_w = max(0.45, min(0.75, cam_crop.x if cam_crop.x >= 0.45 else 0.65))
            content_crop = CropRect(0.02, 0.04, content_w, 0.92).clamped()
            side_desc = "vpravo"
        elif fcx <= 0.45:
            # Webcam is on the left -> content occupies center/right
            start_x = min(0.45, cam_crop.x + cam_crop.w) if (cam_crop.x + cam_crop.w) <= 0.52 else 0.32
            content_crop = CropRect(start_x, 0.04, max(0.45, 0.98 - start_x), 0.92).clamped()
            side_desc = "vlevo"
        else:
            # Face centered -> webcam around face, content full central frame
            content_crop = CropRect(0.15, 0.05, 0.70, 0.90).clamped()
            side_desc = "uprostřed"

        return cam_crop, content_crop, f"✅ Webkamera automaticky detekována ({side_desc}) — rámečky můžete kdykoliv doladit."
    except Exception:
        return default_cam, default_content, "Výchozí rozložení (přetáhněte rámečky dle potřeby)."


# ---------------------------------------------------------------------------
# Local AI Speech-to-Text Subtitles (faster-whisper -> .ass)
# ---------------------------------------------------------------------------
def transcribe_subtitles(
    video_path: str | Path,
    language: str = "cs",
    model_name: str = "small",
    start_time: float | None = None,
    end_time: float | None = None,
    custom_ffmpeg_path: str = "",
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[SubtitleCue]:
    """Transcribe spoken audio locally via faster-whisper into punchy Reels subtitle cues."""
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"Vstupní video neexistuje: {src}")

    ffmpeg = require_ffmpeg(custom_ffmpeg_path)
    if progress_cb:
        progress_cb(5.0, "Extrahuji zvuk pro přepis titulků…")

    with tempfile.TemporaryDirectory(prefix="multitool_subs_") as tmp_dir:
        wav_path = Path(tmp_dir) / "audio_16k.wav"
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
        if start_time is not None and start_time > 0:
            cmd.extend(["-ss", f"{start_time:.3f}"])
        if end_time is not None:
            clip_dur = end_time - (start_time or 0.0)
            if clip_dur > 0:
                cmd.extend(["-t", f"{clip_dur:.3f}"])
        cmd.extend(["-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path)])

        res = subprocess.run(cmd, capture_output=True, text=True, creationflags=get_subprocess_flags())
        if res.returncode != 0 or not wav_path.is_file():
            raise RuntimeError("Nepodařilo se vytáhnout zvukovou stopu z videa pro titulky.")

        if cancel_event and cancel_event.is_set():
            raise CancelledError("Operace byla zrušena uživatelem.")

        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "Chybí knihovna faster-whisper pro generování titulků. "
                "Aktualizujte MultiTool.exe na nejnovější verzi."
            ) from exc

        if progress_cb:
            progress_cb(18.0, f"Načítám AI model Whisper ({model_name}) — poprvé se stáhne do počítače…")

        model = WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
            download_root=str(get_whisper_models_dir()),
        )

        if cancel_event and cancel_event.is_set():
            raise CancelledError("Operace byla zrušena uživatelem.")

        if progress_cb:
            progress_cb(35.0, "Přepisuji mluvené slovo na titulky…")

        lang_arg = None if (not language or language == "auto") else language
        segments, info = model.transcribe(
            str(wav_path),
            language=lang_arg,
            word_timestamps=True,
            vad_filter=True,
        )

        total_dur = max(0.1, float(getattr(info, "duration", 0.0) or 1.0))
        cues: list[SubtitleCue] = []

        for seg in segments:
            if cancel_event and cancel_event.is_set():
                raise CancelledError("Operace byla zrušena uživatelem.")

            seg_words = list(getattr(seg, "words", None) or [])
            if seg_words:
                # Group words into punchy 2–4 word Reels cues (max ~24 chars per cue)
                buf: list[SubtitleWord] = []
                char_len = 0
                for w_obj in seg_words:
                    w_txt = str(getattr(w_obj, "word", "")).strip()
                    if not w_txt:
                        continue
                    w_start = float(getattr(w_obj, "start", seg.start))
                    w_end = max(w_start + 0.05, float(getattr(w_obj, "end", seg.end)))
                    sw = SubtitleWord(text=w_txt, start=w_start, end=w_end)

                    if buf and (len(buf) >= 4 or (char_len + len(w_txt) > 22) or (w_start - buf[-1].end > 0.65)):
                        cues.append(
                            SubtitleCue(
                                start=buf[0].start,
                                end=buf[-1].end,
                                text=" ".join(x.text for x in buf),
                                words=list(buf),
                            )
                        )
                        buf = []
                        char_len = 0
                    buf.append(sw)
                    char_len += len(w_txt) + 1

                if buf:
                    cues.append(
                        SubtitleCue(
                            start=buf[0].start,
                            end=buf[-1].end,
                            text=" ".join(x.text for x in buf),
                            words=list(buf),
                        )
                    )
            else:
                txt = str(getattr(seg, "text", "")).strip()
                if txt:
                    cues.append(SubtitleCue(start=float(seg.start), end=float(seg.end), text=txt))

            if progress_cb:
                pct = 35.0 + min(1.0, float(seg.end) / total_dur) * 60.0
                progress_cb(min(95.0, pct), f"Přepisuji titulky… ({len(cues)} úseků)")

    if progress_cb:
        progress_cb(100.0, f"Titulky hotovy ({len(cues)} úseků)!")
    return cues


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def generate_ass_subtitles(
    cues: list[SubtitleCue],
    output_ass_path: str | Path,
    settings: IgClipSettings,
) -> Path:
    """Generate a styled .ass subtitle file positioned cleanly for 9:16 IG Clips."""
    out_w, out_h = settings.output_size
    font_size = max(32, min(96, int(settings.subtitle_font_size * (out_w / 1080.0))))

    # Compute exact vertical placement (ASS Alignment=2 = bottom-center, MarginV from bottom)
    cam_h = int(round(out_h * max(0.25, min(0.60, settings.webcam_ratio))))
    if settings.subtitle_position == "top":
        alignment = 8  # top-center
        margin_v = int(out_h * 0.06)
    elif settings.subtitle_position == "bottom":
        alignment = 2  # bottom-center
        margin_v = int(out_h * 0.10)
    else:
        # "seam" — positioned right at the lower edge of the webcam / split seam!
        alignment = 5  # middle-center with MarginV offset? Better: Alignment=2 with exact MarginV!
        alignment = 2
        if settings.webcam_position == "top":
            # Seam is at y = cam_h from top -> distance from bottom is (out_h - cam_h)
            margin_v = max(60, out_h - cam_h - int(font_size * 0.55))
        else:
            # Webcam is at bottom -> seam is at y = out_h - cam_h from top -> distance from bottom = cam_h
            margin_v = max(60, cam_h - int(font_size * 0.55))

    # ASS color format is &HAABBGGRR (alpha, blue, green, red)
    if settings.subtitle_style == "box":
        border_style = 3
        outline = 12
        shadow = 0
        back_col = "&H96000000"
    elif settings.subtitle_style == "classic":
        border_style = 1
        outline = 4
        shadow = 2
        back_col = "&H80000000"
    else:
        # "reels" — bold white with thick crisp outline + drop shadow + yellow active-word highlight
        border_style = 1
        outline = 6
        shadow = 3
        back_col = "&H90000000"

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {out_w}\n"
        f"PlayResY: {out_h}\n"
        "WrapStyle: 1\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Arial,{font_size},&H00FFFFFF,&H0000E5FF,&H00000000,{back_col},"
        f"-1,0,0,0,100,100,0,0,{border_style},{outline},{shadow},{alignment},48,48,{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    for cue in cues:
        clean_txt = cue.text.strip()
        if not clean_txt or cue.end <= cue.start:
            continue

        if settings.subtitle_style == "reels" and cue.words and len(cue.words) > 1:
            # Render one crisp dialogue event per spoken word with yellow highlight on the active word!
            for idx, active_w in enumerate(cue.words):
                parts = []
                for j, w_obj in enumerate(cue.words):
                    wt = _escape_ass_text(w_obj.text)
                    if j == idx:
                        parts.append(f"{{\\c&H0000E5FF&}}{wt}{{\\c&H00FFFFFF&}}")
                    else:
                        parts.append(wt)
                w_start = active_w.start
                w_end = cue.words[idx + 1].start if (idx + 1 < len(cue.words)) else max(active_w.end, cue.end)
                if w_end <= w_start:
                    w_end = w_start + 0.08
                events.append(
                    f"Dialogue: 0,{_fmt_ass_time(w_start)},{_fmt_ass_time(w_end)},Default,,0,0,0,,{' '.join(parts)}"
                )
        else:
            events.append(
                f"Dialogue: 0,{_fmt_ass_time(cue.start)},{_fmt_ass_time(cue.end)},Default,,0,0,0,,{_escape_ass_text(clean_txt)}"
            )

    out_path = Path(output_ass_path)
    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_path


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a Windows/POSIX file path for FFmpeg's ass='...' filter syntax."""
    posix = path.resolve().as_posix()
    # Escape colon (Windows drive letter C:) and single quotes
    return posix.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def build_ig_clip_filtergraph(settings: IgClipSettings, ass_path: Path | None = None) -> str:
    """Build the FFmpeg filter_complex graph for 9:16 split-screen + optional .ass subtitles."""
    out_w, out_h = settings.output_size
    ratio = max(0.25, min(0.60, float(settings.webcam_ratio)))
    cam_h = (int(round(out_h * ratio)) // 2) * 2
    main_h = out_h - cam_h

    cam_crop_expr = settings.webcam_crop.to_ffmpeg_crop_filter()
    main_crop_expr = settings.content_crop.to_ffmpeg_crop_filter()

    cam_chain = (
        f"[cam_in]{cam_crop_expr},"
        f"scale={out_w}:{cam_h}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={out_w}:{cam_h},setsar=1[cam]"
    )
    main_chain = (
        f"[main_in]{main_crop_expr},"
        f"scale={out_w}:{main_h}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={out_w}:{main_h},setsar=1[main]"
    )

    stack_inputs = "[cam][main]" if settings.webcam_position == "top" else "[main][cam]"
    if ass_path is not None and ass_path.is_file():
        esc_ass = _escape_ffmpeg_filter_path(ass_path)
        stack_chain = f"{stack_inputs}vstack=inputs=2,ass='{esc_ass}'[vout]"
    else:
        stack_chain = f"{stack_inputs}vstack=inputs=2[vout]"

    return f"[0:v]split=2[cam_in][main_in];{cam_chain};{main_chain};{stack_chain}"


def render_ig_clip(
    input_path: str | Path,
    output_dir: str | Path,
    settings: IgClipSettings,
    custom_ffmpeg_path: str = "",
    output_stem: str | None = None,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Render a 9:16 vertical split-screen IG Clip (with optional AI subtitles) via FFmpeg."""
    src = Path(input_path)
    if not src.is_file():
        raise FileNotFoundError(f"Vstupní video neexistuje: {src}")

    if settings.start_time is not None and settings.end_time is not None and settings.end_time <= settings.start_time:
        raise ValueError("Koncový čas musí být větší než počáteční čas.")

    ffmpeg = require_ffmpeg(custom_ffmpeg_path)
    media = probe_media(src, custom_ffmpeg_path)

    eff_dur = media.duration
    if settings.end_time is not None:
        eff_dur = max(0.1, settings.end_time - (settings.start_time or 0.0))
    elif settings.start_time is not None and media.duration:
        eff_dur = max(0.1, media.duration - settings.start_time)

    out_dir_p = Path(output_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)
    stem = output_stem or f"{src.stem}_ig_clip"
    out_path = unique_output_path(out_dir_p, stem, "mp4")

    with tempfile.TemporaryDirectory(prefix="multitool_igclip_") as tmp_dir:
        ass_path: Path | None = None
        if settings.subtitles_enabled:
            cues = settings.precomputed_cues
            if cues is None:
                def _sub_cb(pct: float, msg: str) -> None:
                    if progress_cb:
                        progress_cb(pct * 0.42, msg)

                cues = transcribe_subtitles(
                    src,
                    language=settings.subtitle_language,
                    model_name=settings.subtitle_model,
                    start_time=settings.start_time,
                    end_time=settings.end_time,
                    custom_ffmpeg_path=custom_ffmpeg_path,
                    progress_cb=_sub_cb,
                    cancel_event=cancel_event,
                )
            if cues:
                ass_path = generate_ass_subtitles(cues, Path(tmp_dir) / "subtitles.ass", settings)

        if cancel_event and cancel_event.is_set():
            raise CancelledError("Operace byla zrušena uživatelem.")

        filter_complex = build_ig_clip_filtergraph(settings, ass_path=ass_path)

        cmd: list[str] = [ffmpeg, "-y", "-hide_banner"]
        if settings.start_time is not None and settings.start_time > 0:
            cmd.extend(["-ss", f"{settings.start_time:.3f}"])
        cmd.extend(["-i", str(src)])
        if settings.end_time is not None:
            clip_dur = settings.end_time - (settings.start_time or 0.0)
            if clip_dur > 0:
                cmd.extend(["-t", f"{clip_dur:.3f}"])

        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", "0:a?",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "20",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "44100",
            "-movflags", "+faststart",
            str(out_path),
        ])

        render_offset = 45.0 if (settings.subtitles_enabled and settings.precomputed_cues is None) else 5.0
        render_span = 99.0 - render_offset

        def _render_cb(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(min(99.0, render_offset + (pct / 100.0) * render_span), msg)

        run_ffmpeg_with_progress(
            cmd,
            duration=eff_dur,
            progress_cb=_render_cb,
            cancel_event=cancel_event,
            status_prefix="Renderuji IG Clip (9:16)",
        )

    if progress_cb:
        progress_cb(100.0, "IG Clip je hotový!")
    return out_path


def process_url_to_ig_clip(
    url: str,
    output_dir: str | Path,
    settings: IgClipSettings,
    cookies_browser: str = "",
    custom_ffmpeg_path: str = "",
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download a video from YouTube/Twitch/Twitter/IG/TikTok and render it as a 9:16 IG Clip."""
    clean_url = url.strip()
    if not clean_url:
        raise ValueError("Zadejte prosím platný odkaz (URL).")

    with tempfile.TemporaryDirectory(prefix="multitool_ig_dl_") as tmp_dir:
        tmp_path = Path(tmp_dir)

        def _dl_cb(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(pct * 0.35, f"Stahování: {msg}")

        files = download_media(
            DownloadRequest(
                url=clean_url,
                output_dir=tmp_path,
                mode="video",
                target_format="mp4",
                quality="1080",
                cookies_browser=cookies_browser,
                custom_ffmpeg_path=custom_ffmpeg_path,
            ),
            progress_cb=_dl_cb,
            cancel_event=cancel_event,
        )
        if not files:
            raise RuntimeError("Z tohoto odkazu se nepodařilo stáhnout video.")

        def _ren_cb(pct: float, msg: str) -> None:
            if progress_cb:
                progress_cb(35.0 + pct * 0.65, msg)

        return render_ig_clip(
            input_path=files[0],
            output_dir=output_dir,
            settings=settings,
            custom_ffmpeg_path=custom_ffmpeg_path,
            output_stem=f"{files[0].stem}_ig_clip",
            progress_cb=_ren_cb,
            cancel_event=cancel_event,
        )
