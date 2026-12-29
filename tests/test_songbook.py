"""Unit tests for SongBook chords, transposition, SQLite DB, and scraper helpers."""

from __future__ import annotations

from pathlib import Path

from multitool.core.songbook_chords import (
    auto_convert_to_chordpro,
    estimate_key,
    render_chordpro_to_html,
    render_chordpro_to_plain,
    transpose_chord,
    transpose_chordpro,
)
from multitool.core.songbook_db import SongBookDB


def test_transposition_all_12_semitones_and_slash_chords() -> None:
    # Slash chord G/H +2 semitones -> A/C#
    assert transpose_chord("G/H", 2, target_notation="cz") == "A/C#"
    assert transpose_chord("G/H", 2, target_notation="intl") == "A/C#"

    # Czech vs International notation conversion
    assert transpose_chord("Ami7", 0, target_notation="intl") == "Am7"
    assert transpose_chord("Am7", 0, target_notation="cz") == "Ami7"
    assert transpose_chord("Bm", 0, target_notation="cz", source_is_czech=False) == "Hmi"
    assert transpose_chord("Hmi", 0, target_notation="intl", source_is_czech=True) == "Bm"

    # Full octave wrap-around returns identical chord
    assert transpose_chord("F#m7", 12, target_notation="intl") == "F#m7"
    assert transpose_chord("Dmaj7", -12, target_notation="cz") == "Dmaj7"

    # ChordPro transposition preserves section headers
    cp = "[Refrén]\n[C]Když se [Ami]ráno [G/H]probudím"
    t = transpose_chordpro(cp, 2, target_notation="cz")
    assert "[Refrén]" in t
    assert "[D]Když se [Hmi]ráno [A/C#]probudím" in t


def test_auto_detect_chords_above_lyrics_and_ug_tags() -> None:
    raw = (
        "C        Ami       F       G\n"
        "Když se ráno probudím a venku svítí\n"
    )
    cp = auto_convert_to_chordpro(raw)
    assert "[C]" in cp and "[Ami]" in cp and "[F]" in cp and "[G]" in cp
    assert estimate_key(cp, "cz") == "C"

    ug_raw = "[Intro]\n[ch]F#m7[/ch]   [ch]A[/ch]   [ch]Esus4[/ch]\nToday is gonna be the day"
    ug_cp = auto_convert_to_chordpro(ug_raw)
    assert "[Intro]" in ug_cp
    assert "[F#m7]" in ug_cp and "[Esus4]" in ug_cp

    html_out = render_chordpro_to_html(cp, transpose_offset=2, notation="cz", font_size=15)
    assert "#38BDF8" in html_out
    plain_out = render_chordpro_to_plain(cp, transpose_offset=2, notation="cz")
    assert "D" in plain_out and "Hmi" in plain_out


def test_songbook_sqlite_db_crud_and_import(tmp_path: Path) -> None:
    db = SongBookDB(tmp_path / "songbook.db")
    song = db.add_song(
        title="Pohoda",
        artist="Kabát",
        content="[E]Když se [A]ráno [H]vzbudím",
        source="velkyzpevnik.cz",
    )
    assert song.id is not None
    assert song.key == "E"

    db.update_transpose(song.id, 3)
    loaded = db.get_song(song.id)
    assert loaded is not None and loaded.transpose_offset == 3

    # Import .cho file with ChordPro directives
    cho_file = tmp_path / "wonderwall.cho"
    cho_file.write_text(
        "{title: Wonderwall}\n{artist: Oasis}\n[F#m7]Today is [A]gonna be the day\n",
        encoding="utf-8",
    )
    imported = db.import_text_file(cho_file)
    assert imported.title == "Wonderwall"
    assert imported.artist == "Oasis"
    assert len(db.list_songs()) == 2

    db.delete_song(song.id)
    assert len(db.list_songs()) == 1


def test_guitar_chord_diagrams_and_hover_links() -> None:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from multitool.core.chord_diagrams import (
        extract_unique_chords,
        get_guitar_voicing,
        render_chord_diagram_pixmap,
    )

    _app = QApplication.instance() or QApplication([])

    # Open & barre chords resolve to 6-string voicings
    for ch in ("C", "Ami", "G", "D", "F#m7", "C#m", "Bb", "G/H", "Esus4"):
        v = get_guitar_voicing(ch, notation="cz")
        assert v is not None and len(v) == 6
        pix = render_chord_diagram_pixmap(ch, notation="cz")
        assert not pix.isNull() and pix.width() == 112 and pix.height() == 132

    cp = "[C]První [Ami]sloka [F]a [G]zase [C]konec"
    assert extract_unique_chords(cp, transpose_offset=0, notation="cz") == ["C", "Ami", "F", "G"]
    assert extract_unique_chords(cp, transpose_offset=2, notation="cz") == ["D", "Hmi", "G", "A"]

    html_doc = render_chordpro_to_html(cp, transpose_offset=0, notation="cz")
    assert "href='chord:C'" in html_doc
    assert "href='chord:Ami'" in html_doc

    # Regression 1: line starting AND ending with chord brackets must NOT render as a section header (▸)
    tricky = "[B]I'm already w[G#m]ay too deep[F#]"
    tricky_html = render_chordpro_to_html(tricky, transpose_offset=0, notation="cz")
    assert "▸" not in tricky_html
    assert "I&#x27;m" in tricky_html or "I'm" in tricky_html

    # Regression 2: sharp chords (G#mi, F#) are URL-encoded so QUrl doesn't strip '#' as fragment
    assert "href='chord:G%23mi'" in tricky_html
    assert "href='chord:F%23'" in tricky_html
    from urllib.parse import unquote
    from PySide6.QtCore import QUrl

    u = QUrl("chord:G%23mi")
    assert unquote(u.path(QUrl.ComponentFormattingOption.FullyEncoded)) == "G#mi"
