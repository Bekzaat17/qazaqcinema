"""Локальный ограниченный индекс публичных аудиопостов. Не содержит аудио или сессий."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from app.domain.music.search import exact_song, match_text, related_song, song_parts
from app.infrastructure.telegram.live_music import RESULT_LIMIT, SESSION, Source

LOG = logging.getLogger(__name__)
PER_CHANNEL = 400
TTL = 30 * 86400


class MusicIndex:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.enabled = False

    def prepare(self) -> None:
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS progress (
                    channel TEXT PRIMARY KEY, day INTEGER, offset INTEGER
                );
                CREATE TABLE IF NOT EXISTS posts (
                    channel TEXT, post INTEGER, seen INTEGER, artist TEXT, song TEXT,
                    source TEXT, PRIMARY KEY(channel, post)
                );
                CREATE INDEX IF NOT EXISTS by_artist ON posts(artist);
                CREATE INDEX IF NOT EXISTS by_song ON posts(song);
                CREATE INDEX IF NOT EXISTS by_seen ON posts(seen);
            """)
        self.enabled = True

    def progress(self) -> dict[str, tuple[int, int]]:
        with closing(sqlite3.connect(self.path)) as db:
            return {name: (day, offset) for name, day, offset in db.execute(
                "SELECT channel, day, offset FROM progress"
            )}

    def save(self, name: str, day: int, offset: int, rows: list[Source]) -> None:
        now = int(time.time())
        batch = []
        for row in rows:
            artist, song = (s.replace(" ", "") for s in song_parts(row.performer, row.title))
            if row.channel.lower() == name and song and artist:
                batch.append((name, row.post_id, now, artist + song, song + artist,
                              row.model_dump_json()))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT OR REPLACE INTO posts VALUES (?,?,?,?,?,?)", batch)
            db.execute("DELETE FROM posts WHERE seen < ?", (now - TTL,))
            db.execute("""
                DELETE FROM posts WHERE rowid IN (
                    SELECT rowid FROM posts WHERE channel=?
                    ORDER BY seen DESC, post DESC LIMIT -1 OFFSET ?
                )
            """, (name, PER_CHANNEL))
            db.execute("INSERT OR REPLACE INTO progress VALUES (?,?,?)", (name, day, offset))

    def _lookup(self, query: str) -> list[Source]:
        key = match_text(query).replace(" ", "")
        if len(key) < 3:
            return []
        # Ключи содержат только a-z, 0-9. Два диапазона B-tree вместо LIKE '%...%'.
        with closing(sqlite3.connect(self.path, timeout=0.1)) as db:
            result = db.execute("""
                SELECT source FROM posts INDEXED BY by_song
                WHERE song >= ?1 AND song < ?2 AND seen >= ?3
                UNION ALL
                SELECT source FROM posts INDEXED BY by_artist
                WHERE artist >= ?1 AND artist < ?2 AND seen >= ?3 LIMIT 120
            """, (key, key + "{", int(time.time()) - TTL))
            rows = [Source.model_validate_json(data) for data, in result]
        matches = [row for row in rows if related_song(query, row.performer, row.title)]
        matches.sort(key=lambda r: (not exact_song(query, r.performer, r.title), len(r.key)))
        return [row.model_copy(update={"indexed": True}) for row in matches[:RESULT_LIMIT]]

    def _discard(self, rows: list[Source]) -> None:
        with closing(sqlite3.connect(self.path, timeout=0.1)) as db, db:
            db.executemany(
                "DELETE FROM posts WHERE channel=? AND post=? AND source=?",
                [(row.channel.lower(), row.post_id,
                  row.model_copy(update={"indexed": False}).model_dump_json()) for row in rows],
            )

    async def discard(self, row: Source) -> None:
        await self.discard_many([row])

    async def discard_many(self, rows: list[Source]) -> None:
        if rows and self.enabled:
            try:
                await asyncio.to_thread(self._discard, rows)
            except sqlite3.Error:
                LOG.warning("Не удалось убрать изменённый пост из индекса")

    async def lookup(self, query: str) -> list[Source]:
        if not self.enabled:
            return []
        try:
            return await asyncio.to_thread(self._lookup, query)
        except (sqlite3.Error, ValueError) as exc:
            LOG.warning("Индекс музыки недоступен (%s)", type(exc).__name__)
            return []


music_index = MusicIndex(SESSION.with_name("titles.sqlite3"))
