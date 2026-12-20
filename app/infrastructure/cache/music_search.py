"""Общий кеш метаданных без пользовательских токенов скачивания."""

import hashlib
from typing import Self

from pydantic import BaseModel
from redis.asyncio import Redis

from app.infrastructure.telegram.live_music import RESULT_LIMIT, Source


def _key(query: str) -> str:
    return "qm:query:v4:" + hashlib.sha256(query.casefold().encode()).hexdigest()


class SearchPage(BaseModel):
    expanded: bool
    rows: list[Source]

    @classmethod
    async def load(cls, redis: Redis, query: str) -> Self | None:
        cached = await redis.get(_key(query))
        return cls.model_validate_json(cached) if cached else None

    async def store(self, redis: Redis, query: str) -> None:
        await redis.set(_key(query), self.model_dump_json(), ex=600 if self.rows else 60)

    def visible(self, local: set[str]) -> list[Source]:
        return [row for row in self.rows if row.key not in local]

    def needs_more(self, local: set[str], limit: int, requested: bool) -> bool:
        return requested and not self.expanded and len(self.visible(local)) < limit

    @classmethod
    def merge(cls, previous: Self | None, rows: list[Source], expanded: bool) -> Self:
        # Сохраняем порядок первой страницы, даже если изменились теги того же файла.
        unique: dict[str, Source] = {}
        documents: set[int] = set()
        for row in [*(previous.rows if previous else ()), *rows]:
            if row.key in unique or (row.document_id and row.document_id in documents):
                continue
            documents.add(row.document_id)
            unique[row.key] = row
            if len(unique) == RESULT_LIMIT:
                break
        return cls(expanded=expanded, rows=list(unique.values()))
