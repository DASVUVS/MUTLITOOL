"""Offline SQLite songbook database persisted in %APPDATA%/MultiTool/songbook.db."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from multitool.config import get_app_data_dir
from multitool.core.songbook_chords import auto_convert_to_chordpro, estimate_key


@dataclass
class SongRecord:
    """Single song stored in the local SongBook database."""

    id: int | None
    title: str
    artist: str
    key: str
    source: str
    source_url: str
    content: str               # Unified ChordPro format: [Ami]Text...
    transpose_offset: int = 0
    created_at: str = ""


class SongBookDB:
    """SQLite persistence layer for offline SongBook songs."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else (get_app_data_dir() / "songbook.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS songs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    artist TEXT NOT NULL DEFAULT '',
                    song_key TEXT NOT NULL DEFAULT '—',
                    source TEXT NOT NULL DEFAULT 'Ruční',
                    source_url TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    transpose_offset INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> SongRecord:
        return SongRecord(
            id=int(row["id"]),
            title=str(row["title"]),
            artist=str(row["artist"]),
            key=str(row["song_key"]),
            source=str(row["source"]),
            source_url=str(row["source_url"]),
            content=str(row["content"]),
            transpose_offset=int(row["transpose_offset"]),
            created_at=str(row["created_at"]),
        )

    def list_songs(self) -> list[SongRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM songs ORDER BY created_at DESC, id DESC").fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_song(self, song_id: int) -> SongRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM songs WHERE id = ?", (song_id,)).fetchone()
        return self._row_to_record(row) if row else None

    def add_song(
        self,
        title: str,
        artist: str,
        content: str,
        key: str = "",
        source: str = "Ruční",
        source_url: str = "",
        transpose_offset: int = 0,
    ) -> SongRecord:
        clean_title = title.strip() or "Bez názvu"
        clean_artist = artist.strip()
        clean_key = key.strip() or estimate_key(content)
        created = datetime.now().strftime("%Y-%m-%d %H:%M")

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO songs (title, artist, song_key, source, source_url, content, transpose_offset, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (clean_title, clean_artist, clean_key, source.strip() or "Ruční", source_url.strip(), content, int(transpose_offset), created),
            )
            conn.commit()
            new_id = int(cur.lastrowid)
        return SongRecord(
            id=new_id,
            title=clean_title,
            artist=clean_artist,
            key=clean_key,
            source=source.strip() or "Ruční",
            source_url=source_url.strip(),
            content=content,
            transpose_offset=int(transpose_offset),
            created_at=created,
        )

    def update_song(
        self,
        song_id: int,
        title: str,
        artist: str,
        content: str,
        key: str = "",
        transpose_offset: int = 0,
    ) -> SongRecord | None:
        clean_title = title.strip() or "Bez názvu"
        clean_artist = artist.strip()
        clean_key = key.strip() or estimate_key(content)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE songs
                SET title = ?, artist = ?, song_key = ?, content = ?, transpose_offset = ?
                WHERE id = ?
                """,
                (clean_title, clean_artist, clean_key, content, int(transpose_offset), song_id),
            )
            conn.commit()
        return self.get_song(song_id)

    def update_transpose(self, song_id: int, offset: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE songs SET transpose_offset = ? WHERE id = ?", (int(offset), song_id))
            conn.commit()

    def delete_song(self, song_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM songs WHERE id = ?", (song_id,))
            conn.commit()

    def import_text_file(self, file_path: str | Path) -> SongRecord:
        """Import a .txt, .cho, or .chopro file into the database with ChordPro directive parsing."""
        p = Path(file_path)
        raw = p.read_text(encoding="utf-8", errors="replace")

        title = ""
        artist = ""
        key = ""
        body_lines: list[str] = []

        for line in raw.splitlines():
            m_t = re.match(r"^\{\s*(?:title|t)\s*:\s*(.+?)\s*\}$", line.strip(), flags=re.IGNORECASE)
            if m_t:
                title = m_t.group(1).strip()
                continue
            m_a = re.match(r"^\{\s*(?:artist|subtitle|st)\s*:\s*(.+?)\s*\}$", line.strip(), flags=re.IGNORECASE)
            if m_a:
                artist = m_a.group(1).strip()
                continue
            m_k = re.match(r"^\{\s*key\s*:\s*(.+?)\s*\}$", line.strip(), flags=re.IGNORECASE)
            if m_k:
                key = m_k.group(1).strip()
                continue
            body_lines.append(line)

        if not title:
            stem = p.stem
            if " - " in stem:
                parts = stem.split(" - ", 1)
                artist = artist or parts[0].strip()
                title = parts[1].strip()
            else:
                title = stem

        chordpro = auto_convert_to_chordpro("\n".join(body_lines))
        return self.add_song(
            title=title,
            artist=artist,
            content=chordpro,
            key=key,
            source=f"Import ({p.suffix.lstrip('.').lower() or 'txt'})",
        )
