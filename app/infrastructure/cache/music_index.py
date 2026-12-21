"""Локальный ограниченный индекс публичных аудиопостов. Не содержит аудио или сессий."""
from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from app.domain.music.search import exact_song, match_text, related_song, song_parts
from app.infrastructure.telegram.live_music import RESULT_LIMIT, SESSION, Source

LOG = logging.getLogger(__name__)
MAX_POSTS = 300_000
PER_CHANNEL = 15_000
TTL = 180 * 86400
MIN_FREE = 512 * 1024 * 1024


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
                CREATE INDEX IF NOT EXISTS by_channel_seen ON posts(channel,seen,post);
                CREATE TABLE IF NOT EXISTS night_slots (
                    slot INTEGER PRIMARY KEY
                );
            """)
        self.enabled = True

    def claim(self, slot: int) -> bool:
        """Один шаг на минуту, без повторов после рестарта и догоняющих серий."""
        if shutil.disk_usage(self.path.parent).free < MIN_FREE:
            LOG.warning("Индекс музыки приостановлен из-за нехватки места")
            return False
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("DELETE FROM night_slots WHERE slot < ?", (slot - 2880,))
            return db.execute(
                "INSERT OR IGNORE INTO night_slots VALUES (?)", (slot,)
            ).rowcount == 1

    def oldest(self, name: str, limit: int = 80) -> list[Source]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("""
                SELECT source FROM posts WHERE channel=? AND seen < ?
                ORDER BY seen,post LIMIT ?
            """, (name, int(time.time()) - 86400, limit))
            return [Source.model_validate_json(raw).model_copy(update={"indexed": True})
                    for raw, in rows]

    def confirm(self, rows: list[Source]) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("""
                UPDATE posts SET seen=? WHERE channel=? AND post=? AND source=?
            """, [(int(time.time()), r.channel.lower(), r.post_id,
                   r.model_copy(update={"indexed": False}).model_dump_json()) for r in rows])

    def shortlist(self, keys: list[str], channels: tuple[str, ...]) -> list[Source]:
        """Точные ключи заявок и чартов, затем небольшая выборка из каждого канала."""
        found: dict[tuple[int, int], Source] = {}
        since = int(time.time()) - TTL
        with closing(sqlite3.connect(self.path)) as db:
            def collect(sql: str, args: tuple[object, ...]) -> None:
                for raw, in db.execute(sql, args):
                    row = Source.model_validate_json(raw)
                    found[row.channel_id, row.post_id] = row.model_copy(update={"indexed": True})

            for key in dict.fromkeys(keys[:300]):
                prefix = key.replace(" ", "")
                if len(prefix) < 3:
                    continue
                collect("""
                    SELECT source FROM posts INDEXED BY by_artist
                    WHERE artist >= ? AND artist < ? AND seen >= ? LIMIT 2
                """, (prefix, prefix + "{", since))
                collect("""
                    SELECT source FROM posts INDEXED BY by_song
                    WHERE song >= ? AND song < ? AND seen >= ? LIMIT 2
                """, (prefix, prefix + "{", since))
            for name in channels:
                collect("""
                    SELECT source FROM posts WHERE channel=? AND seen >= ?
                    ORDER BY post DESC LIMIT 12
                """, (name, since))
                # Ежедневно берём также часть только что прочитанной истории канала.
                collect("""
                    SELECT source FROM posts WHERE channel=? AND seen >= ?
                    ORDER BY seen DESC, post DESC LIMIT 12
                """, (name, since))
        return list(found.values())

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
            db.execute("""
                DELETE FROM posts WHERE rowid IN (
                    SELECT rowid FROM posts WHERE seen < ? ORDER BY seen LIMIT 500
                )
            """, (now - TTL,))
            db.execute("""
                DELETE FROM posts WHERE rowid IN (
                    SELECT rowid FROM posts WHERE channel=?
                    ORDER BY seen DESC, post DESC LIMIT -1 OFFSET ?
                )
            """, (name, PER_CHANNEL))
            excess = db.execute("SELECT count(*) FROM posts").fetchone()[0] - MAX_POSTS
            if excess > 0:
                db.execute("""
                    DELETE FROM posts WHERE rowid IN (
                        SELECT rowid FROM posts ORDER BY seen LIMIT ?
                    )
                """, (excess,))
            db.execute("INSERT OR REPLACE INTO progress VALUES (?,?,?)", (name, day, offset))

    def _lookup(self, query: str) -> list[Source]:
        key = match_text(query).replace(" ", "")
        if len(key) < 3:
            return []
        # Ключи содержат только a-z, 0-9. Два диапазона B-tree вместо LIKE '%...%'.
        with closing(sqlite3.connect(self.path, timeout=0.1)) as db:
            rows: list[Source] = []
            for field in ("song", "artist"):
                result = db.execute(f"""
                    SELECT source FROM posts INDEXED BY by_{field}
                    WHERE {field} >= ? AND {field} < ? AND seen >= ? LIMIT 160
                """, (key, key + "{", int(time.time()) - TTL))
                rows.extend(Source.model_validate_json(data) for data, in result)
        matches = [row for row in rows if related_song(query, row.performer, row.title)]
        matches.sort(key=lambda r: (not exact_song(query, r.performer, r.title), len(r.key)))
        # Копии из разных каналов оставляем в резерве для проверки удалённых постов.
        unique: dict[str, Source] = {}
        backups: list[Source] = []
        posts: set[tuple[int, int]] = set()
        for row in matches:
            post = (row.channel_id, row.post_id)
            if post in posts:
                continue
            posts.add(post)
            if row.key in unique:
                backups.append(row)
            else:
                unique[row.key] = row
        ranked = [*unique.values(), *backups][:RESULT_LIMIT * 2]
        return [row.model_copy(update={"indexed": True}) for row in ranked]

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
