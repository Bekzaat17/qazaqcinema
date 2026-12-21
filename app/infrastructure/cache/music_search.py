"""Общий кеш метаданных без пользовательских токенов скачивания."""

import hashlib
import time
from collections import OrderedDict
from typing import Self

from pydantic import BaseModel, Field
from redis.asyncio import Redis

from app.domain.music.search import match_text, song_parts
from app.infrastructure.telegram.live_music import Source


def _key(query: str) -> str:
    return "qm:query:v10:" + hashlib.sha256(query.casefold().encode()).hexdigest()


class RecentTitles:
    """Ограниченный кеш процесса API. Не сохраняет запросы и данные пользователя."""

    def __init__(self, capacity: int = 512) -> None:
        self._capacity = capacity
        self._entries: OrderedDict[str, dict[str, tuple[float, Source]]] = OrderedDict()

    def remember(self, rows: list[Source]) -> None:
        expires = time.monotonic() + 600
        for row in rows:
            title = song_parts(row.performer, row.title)[1].replace(" ", "")
            if not title:
                continue
            group = self._entries.setdefault(title, {})
            key = row.key
            if len(group) < 8 or key in group:
                group[key] = (expires, row)
            self._entries.move_to_end(title)
            if len(self._entries) > self._capacity:
                self._entries.popitem(last=False)

    def matches(self, query: str) -> list[Source]:
        now = time.monotonic()
        group = self._entries.get(match_text(query).replace(" ", ""), {})
        return [row for expires, row in group.values() if expires > now]


recent_titles = RecentTitles()


class SearchPage(BaseModel):
    refreshed: float = Field(default_factory=time.time)
    attempted_at: float = Field(default_factory=time.time)
    searched_to: int = 0
    rows: list[Source]

    @classmethod
    async def load(cls, redis: Redis, query: str) -> Self | None:
        cached = await redis.get(_key(query))
        return cls.model_validate_json(cached) if cached else None

    async def store(self, redis: Redis, query: str) -> None:
        await redis.set(_key(query), self.model_dump_json(), ex=7200 if self.rows else 90)

    @property
    def fresh(self) -> bool:
        return time.time() - self.refreshed < (1800 if self.rows else 90)

    def visible(self, local: set[str]) -> list[Source]:
        return [row for row in self.rows if row.key not in local]

    def attempted(self, stage: int) -> bool:
        # Не повторяем тот же неполный проход при каждом открытии поиска.
        return self.searched_to >= stage and time.time() - self.attempted_at < 90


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
