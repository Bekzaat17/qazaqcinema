"""Последовательное пополнение каталога из уже собранных метаданных."""
from __future__ import annotations

import asyncio
import logging
import re
from collections import deque
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from dishka import AsyncContainer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports.lock import Lock
from app.application.ports.music import MusicRequestRepository
from app.application.services.music_catalog_service import IngestOutcome, MusicCatalogService
from app.config.settings import AppConfig
from app.domain.music.rankings import combined
from app.domain.music.search import fold, request_keys
from app.domain.music.themes import THEMES, matches, primary
from app.domain.music.track import SYSTEM_UPLOADER
from app.infrastructure.cache.music_index import MusicIndex
from app.infrastructure.db.music_models import MusicDigestModel, TrackModel
from app.infrastructure.telegram.live_music import (
    LiveSearch,
    Source,
    TransferError,
    discard_copy,
    import_post,
)

LOG = logging.getLogger(__name__)
_SKIP = re.compile(r"\b(?:podcast|подкаст|реклама|teaser|snippet|караоке|karaoke)\b", re.I)


def rank(
    rows: list[Source], requests: list[str], chart: list[str], allowed: list[int], archive: int,
) -> list[Source]:
    votes = {key: i for i, key in enumerate(dict.fromkeys(requests))}
    positions = {key: i for i, key in enumerate(chart)}
    candidates: list[tuple[int, int, int, Source]] = []
    appearances: dict[str, int] = {}
    for row in rows:
        if (not row.indexed or not row.document_id or row.channel_id == archive
                or (allowed and row.channel_id not in allowed)
                or not 60 <= row.duration_sec <= 600 or _SKIP.search(row.title)):
            continue
        priority = min((votes[k] for k in request_keys(row.performer, row.title) if k in votes),
                       default=len(votes))
        position = positions.get(row.key, len(positions))
        if (priority == len(votes) and position == len(positions)
                and not any(matches(theme, row.key, row) for theme in THEMES)):
            continue
        artist = primary(row.performer)
        seen = appearances.get(artist, 0)
        appearances[artist] = seen + 1
        candidates.append((priority, position, seen, row))
    candidates.sort(key=lambda item: item[:3])
    return [r for _, _, _, r in candidates]


class NightRefill:
    def __init__(self, container: AsyncContainer, index: MusicIndex, worker: LiveSearch) -> None:
        self.container = container
        self.index = index
        self.worker = worker
        self.day = 0
        self.pending: deque[Source] = deque()

    async def plan(self, channels: tuple[str, ...]) -> list[Source]:
        config = (await self.container.get(AppConfig)).bot
        async with self.container() as scope:
            repo = await scope.get(MusicRequestRepository)
            requests = [fold(item.query) for item in await repo.list_open(50)]
            db = await scope.get(AsyncSession)
            digest = await db.get(MusicDigestModel, 1)
            feeds = digest.payload.get("feeds") if digest else None
            chart = combined(feeds) if isinstance(feeds, dict) else []
        rows = await asyncio.to_thread(self.index.shortlist, requests + chart, channels)
        candidates = await asyncio.to_thread(
            rank, rows, requests, chart, config.music_source_ids, config.music_channel_id,
        )
        if not candidates:
            return []
        # Включая скрытые записи. Один запрос вместо запроса на каждый пост.
        async with self.container() as scope:
            db = await scope.get(AsyncSession)
            keys = {row.key for row in candidates}
            existing = set(await db.scalars(
                select(TrackModel.search_key).where(TrackModel.search_key.in_(keys))
            ))
        documents: set[int] = set()
        result = []
        for row in candidates:
            if row.key not in existing and row.document_id not in documents:
                result.append(row)
                existing.add(row.key)
                documents.add(row.document_id)
        return result

    async def step(self, day: int, slot: int, channels: tuple[str, ...]) -> None:
        config = (await self.container.get(AppConfig)).bot
        archive = config.music_channel_id
        if not archive or slot >= config.music_nightly_limit:
            return
        if self.day != day:
            self.pending = deque(await self.plan(channels))
            self.day = day
            LOG.info("Ночное пополнение: кандидатов %d", len(self.pending))
        if not self.pending or self.worker.lock.locked() or self.worker.budget.slow:
            return
        row = self.pending.popleft()
        try:
            async with self.container() as scope:
                lock = await scope.get(Lock)
                if not await lock.acquire(f"source_add:{row.key}", 45):
                    return
                db = await scope.get(AsyncSession)
                exists = await db.scalar(
                    select(TrackModel.id).where(TrackModel.search_key == row.key).limit(1)
                )
                await db.commit()
                if (exists or self.worker.lock.locked() or self.worker.retry_after
                        or not self.worker.budget.background_ready
                        or not self.worker.budget.take()):
                    return
                bot = await scope.get(Bot)
                copied = await import_post(bot, archive, row)
                if copied is None:
                    # Не удаляем индекс при неоднозначной ошибке Bot API.
                    return
                upload, post = copied
                catalog = await scope.get(MusicCatalogService)
                result = await catalog.ingest(
                    upload, SYSTEM_UPLOADER, datetime.now(UTC), archive_id=post,
                )
                if result.outcome != IngestOutcome.ADDED:
                    await discard_copy(bot, archive, post)
                LOG.info("Ночное пополнение: пост %d, %s", post, result.outcome)
        except TelegramRetryAfter as exc:
            await self.worker.budget.flood(exc.retry_after)
        except TransferError as exc:
            if str(exc) != "telegram_cooldown":
                self.pending.clear()
            LOG.warning("Ночное пополнение приостановлено (%s)", exc)
