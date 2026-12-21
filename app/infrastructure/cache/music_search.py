"""Общий кеш метаданных без пользовательских токенов скачивания."""

import hashlib
import time
from bisect import bisect_left
from collections import OrderedDict
from typing import Self

from pydantic import BaseModel, Field
from redis.asyncio import Redis

from app.domain.music.search import match_text, related_song, song_parts
from app.infrastructure.telegram.live_music import RESULT_LIMIT, Source


def _key(query: str) -> str:
    return "qm:query:v10:" + hashlib.sha256(query.casefold().encode()).hexdigest()


class RecentTitles:
    """Ограниченный кеш процесса API. Не сохраняет запросы и данные пользователя."""

    def __init__(self, capacity: int = 1024) -> None:
        self._capacity = capacity
        self._entries: OrderedDict[str, tuple[float, Source]] = OrderedDict()
        self._prefixes: list[tuple[str, str]] = []

    def remember(self, rows: list[Source]) -> None:
        expires = time.monotonic() + 3600
        for row in rows:
            if row.indexed:
                continue
            self._entries[row.key] = (expires, row)
            self._entries.move_to_end(row.key)
            if len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
        if rows:
            self._prefixes.clear()

    def matches(self, query: str) -> list[Source]:
        # Один набор для названия, имени, их сочетания и префиксов.
        prefix = match_text(query).replace(" ", "")
        if len(prefix) < 3:
            return []
        if not self._prefixes:
            for key, (_, row) in self._entries.items():
                artist, song = song_parts(row.performer, row.title)
                for text in (artist + song, song + artist):
                    self._prefixes.append((text.replace(" ", ""), key))
            self._prefixes.sort()
        start = bisect_left(self._prefixes, (prefix, ""))
        now = time.monotonic()
        results: dict[str, Source] = {}
        for text, key in self._prefixes[start:start + 120]:
            if not text.startswith(prefix):
                break
            expires, row = self._entries[key]
            if expires > now and related_song(query, row.performer, row.title):
                results[key] = row
                if len(results) >= RESULT_LIMIT:
                    break
        return list(results.values())


recent_titles = RecentTitles()


class SearchPage(BaseModel):
    refreshed: float = Field(default_factory=time.time)
    attempted_at: float = Field(default_factory=time.time)
    searched_to: int = 0
    visited: set[str] = Field(default_factory=set)
    rows: list[Source]

    @classmethod
    async def load(cls, redis: Redis, query: str) -> Self | None:
        cached = await redis.get(_key(query))
        return cls.model_validate_json(cached) if cached else None

    async def store(self, redis: Redis, query: str) -> None:
        ttl = max(1, int(86400 - (time.time() - self.refreshed))) if self.rows else 600
        await redis.set(_key(query), self.model_dump_json(), ex=ttl)

    @property
    def fresh(self) -> bool:
        return time.time() - self.refreshed < (7200 if self.rows else 600)

    def visible(self, local: set[str]) -> list[Source]:
        return [row for row in self.rows if row.key not in local]

    def attempted(self, stage: int) -> bool:
        # Не повторяем тот же неполный проход при каждом открытии поиска.
        return self.searched_to >= stage and time.time() - self.attempted_at < 600


def unique_sources(rows: list[Source]) -> list[Source]:
    """Сохраняем порядок и отсекаем копии с другими тегами до среза страницы."""
    unique: dict[str, Source] = {}
    documents: set[int] = set()
    for row in rows:
        key = row.key
        if key in unique or (row.document_id and row.document_id in documents):
            continue
        documents.add(row.document_id)
        unique[key] = row
    return list(unique.values())
