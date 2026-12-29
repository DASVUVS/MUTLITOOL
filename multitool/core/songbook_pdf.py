"""Print-ready A4 PDF generator for SongBook songs (Title + Chord Diagrams + Chords & Lyrics)."""

from __future__ import annotations

import base64
import html
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF
from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument

from multitool.core.chord_diagrams import extract_unique_chords, render_chord_diagram_pixmap
from multitool.core.songbook_chords import (
    CHORDPRO_BRACKET_RE,
    _detect_source_is_czech,
    is_section_marker,
    transpose_chord,
)
from multitool.core.songbook_db import SongRecord


def _pixmap_to_base64_png(chord_name: str, notation: str) -> str:
    """Render a high-DPI light-mode chord diagram and encode it as base64 PNG."""
    pix = render_chord_diagram_pixmap(
        chord_name,
        notation=notation,
        width=180,
        height=212,
        light_mode=True,
    )
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    raw = bytes(buf.data())
    buf.close()
    return base64.b64encode(raw).decode("ascii")


def _build_print_lyrics_html(
    chordpro_text: str,
    transpose_offset: int = 0,
    notation: str = "cz",
) -> str:
    """Render ChordPro lyrics + chords into crisp print-friendly dark-on-white HTML."""
    src_cz = _detect_source_is_czech(chordpro_text)
    blocks: list[str] = []

    for raw_line in chordpro_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            blocks.append("<div style='height: 10px;'>&nbsp;</div>")
            continue

        # Section header only when entire line is a single [Section] marker
        if (
            stripped.startswith("[")
            and stripped.endswith("]")
            and "[" not in stripped[1:-1]
            and "]" not in stripped[1:-1]
            and is_section_marker(stripped[1:-1])
        ):
            sec = html.escape(stripped[1:-1].strip())
            blocks.append(
                "<div style='margin-top: 12px; margin-bottom: 3px; font-weight: 700; "
                f"color: #B45309; font-size: 11pt; font-family: \"Segoe UI\", Arial, sans-serif;'>▸ {sec}</div>"
            )
            continue

        chord_line_chars: list[str] = []
        lyric_chars: list[str] = []
        has_chords = False
        pos = 0

        for match in CHORDPRO_BRACKET_RE.finditer(raw_line):
            lyric_seg = raw_line[pos : match.start()]
            if lyric_seg:
                lyric_chars.append(lyric_seg)
            raw_tok = match.group(1).strip()
            tr_tok = transpose_chord(
                raw_tok,
                transpose_offset,
                target_notation=notation,
                source_is_czech=src_cz,
            )
            has_chords = True
            target_col = sum(len(s) for s in lyric_chars)
            cur_len = sum(len(s) for s in chord_line_chars)
            if target_col > cur_len:
                chord_line_chars.append(" " * (target_col - cur_len))
            elif cur_len > 0 and not chord_line_chars[-1].endswith(" "):
                chord_line_chars.append(" ")
            chord_line_chars.append(tr_tok)
            pos = match.end()

        tail = raw_line[pos:]
        if tail:
            lyric_chars.append(tail)

        lyric_str = "".join(lyric_chars)
        chord_str = "".join(chord_line_chars).rstrip()

        if has_chords and chord_str:
            esc_chords = html.escape(chord_str).replace(" ", "&nbsp;")
            blocks.append(
                "<div style='color: #0369A1; font-weight: 700; font-size: 10pt; "
                "line-height: 1.15; margin-top: 4px; "
                'font-family: "Cascadia Mono", "Consolas", "Courier New", monospace;\'>'
                f"{esc_chords}</div>"
            )

        if lyric_str.strip() or not has_chords:
            esc_lyric = html.escape(lyric_str).replace(" ", "&nbsp;")
            blocks.append(
                "<div style='color: #0F172A; font-size: 10.5pt; line-height: 1.3; "
                'font-family: "Cascadia Mono", "Consolas", "Courier New", monospace;\'>'
                f"{esc_lyric}</div>"
            )

    return "\n".join(blocks)


def build_song_print_html(
    song: SongRecord,
    notation: str = "cz",
) -> str:
    """Build complete light-mode A4 HTML document with Title, Chord Diagrams, and Lyrics."""
    offset = song.transpose_offset
    title_html = html.escape(song.title)
    artist_html = html.escape(song.artist) if song.artist else ""

    meta_parts: list[str] = []
    if artist_html:
        meta_parts.append(f"<b>{artist_html}</b>")
    if song.key and song.key != "—":
        tr_key = transpose_chord(song.key, offset, notation)
        if offset != 0:
            sign = f"+{offset}" if offset > 0 else str(offset)
            meta_parts.append(f"Tónina: <b>{html.escape(tr_key)}</b> (pův. {html.escape(song.key)}, posun {sign})")
        else:
            meta_parts.append(f"Tónina: <b>{html.escape(tr_key)}</b>")

    meta_line = " &nbsp;•&nbsp; ".join(meta_parts)

    # Unique chords diagram grid (7 per row fits A4 cleanly)
    unique_chords = extract_unique_chords(song.content, offset, notation)
    chords_section = ""
    if unique_chords:
        rows_html: list[str] = []
        per_row = 7
        for i in range(0, len(unique_chords), per_row):
            chunk = unique_chords[i : i + per_row]
            cells = []
            for ch in chunk:
                b64 = _pixmap_to_base64_png(ch, notation)
                cells.append(
                    "<td style='padding: 3px 4px; text-align: center;'>"
                    f"<img src='data:image/png;base64,{b64}' width='82' height='96' />"
                    "</td>"
                )
            rows_html.append(f"<tr>{''.join(cells)}</tr>")
        chords_section = (
            "<div style='margin-top: 8px; margin-bottom: 12px; padding-bottom: 8px; "
            "border-bottom: 1px solid #CBD5E1;'>"
            "<div style='font-size: 9pt; font-weight: 700; color: #475569; margin-bottom: 4px; "
            "font-family: \"Segoe UI\", Arial, sans-serif;'>AKORDY V PÍSNIČCE</div>"
            f"<table cellspacing='0' cellpadding='0' style='border-collapse: collapse;'>{''.join(rows_html)}</table>"
            "</div>"
        )

    lyrics_html = _build_print_lyrics_html(song.content, offset, notation)

    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'></head>"
        "<body style='color: #0F172A; background: #FFFFFF; margin: 0; padding: 0; "
        "font-family: \"Segoe UI\", Arial, sans-serif;'>"
        "<div style='border-bottom: 2px solid #0F172A; padding-bottom: 8px; margin-bottom: 10px;'>"
        f"<div style='font-size: 18pt; font-weight: 700; color: #0F172A;'>{title_html}</div>"
        + (f"<div style='font-size: 10.5pt; color: #334155; margin-top: 3px;'>{meta_line}</div>" if meta_line else "")
        + "</div>"
        + chords_section
        + f"<div style='margin-top: 6px;'>{lyrics_html}</div>"
        + "</body></html>"
    )


def export_song_to_pdf(
    song: SongRecord,
    output_pdf_path: str | Path,
    notation: str = "cz",
) -> Path:
    """Render a SongRecord into a clean, print-ready A4 PDF using Qt's built-in QPdfWriter."""
    out_path = Path(output_pdf_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    writer = QPdfWriter(str(out_path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(14, 14, 14, 14), QPageLayout.Unit.Millimeter)
    writer.setResolution(150)
    writer.setTitle(song.title)
    if song.artist:
        writer.setCreator(f"MultiTool Zpěvník — {song.artist}")

    doc = QTextDocument()
    doc.setHtml(build_song_print_html(song, notation=notation))
    doc.print_(writer)
    return out_path
