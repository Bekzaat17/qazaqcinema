"""Ночная ротация источников в процессе API с действующей сессией поиска."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from itertools import zip_longest

from dishka import AsyncContainer
from telethon.errors import FloodWaitError
from telethon.tl.types import InputMessagesFilterMusic

from app.domain.catalog.daily import TZ
from app.infrastructure.cache.music_index import MusicIndex
from app.infrastructure.telegram.live_music import (
    FOCUSED_CHANNELS,
    KZ_CHANNELS,
    OTHER_CHANNELS,
    SESSION,
    LiveSearch,
    Source,
    candidate,
    public_channel,
)
from app.infrastructure.telegram.music_availability import IndexVerifier
from app.infrastructure.telegram.music_refill import NightRefill

LOG = logging.getLogger(__name__)
IMPORT_START = 180
NIGHT_END = 200
PAGE_SIZE = 80
# Начинаем с источников, где живой поиск пропускает часть тегов.
_PRIORITY = ("kalifarniya_kz", "music909mu", "aidosik_music")
_KZ = (*_PRIORITY, *(name for name in KZ_CHANNELS if name not in _PRIORITY))
CHANNELS = tuple(
    name for group in zip_longest(_KZ, OTHER_CHANNELS, FOCUSED_CHANNELS)
    for name in group if name
)


def rotation(day: int) -> tuple[str, ...]:
    # Разные позиции в расписании при регулярной занятости отдельных минут.
    shift = day * 17 % len(CHANNELS)
    return CHANNELS[shift:] + CHANNELS[:shift]


async def read_page(
    worker: LiveSearch, name: str, offset: int,
) -> tuple[list[Source], int] | None:
    if worker.lock.locked() or worker.search_wait:
        return None
    try:
        async with worker.lock, asyncio.timeout(2):
            if worker.budget.slow or not worker.budget.take():
                return None
            await worker.connect()
            ch = await worker.peer(name)
            if not public_channel(ch) or ch.username.lower() != name:
                return None
            messages = await worker.client.get_messages(
                ch, offset_id=offset, limit=PAGE_SIZE, filter=InputMessagesFilterMusic(),
            )
            rows = [row for m in messages if (row := candidate(ch, m, ""))]
            return rows, messages[-1].id if len(messages) == PAGE_SIZE else 0
    except FloodWaitError as exc:
        await worker.budget.flood(exc.seconds)
        LOG.info("Ночной обход приостановлен Telegram на %d с", exc.seconds)
        return None


async def night_step(
    index: MusicIndex, worker: LiveSearch, verifier: IndexVerifier,
    refill: NightRefill, now: datetime,
) -> None:
    minute = now.hour * 60 + now.minute
    if (minute >= NIGHT_END or worker.lock.locked() or worker.search_wait
            or not worker.budget.background_ready):
        return
    day = now.date().toordinal()
    if not await asyncio.to_thread(index.claim, day * 1440 + minute):
        return
    channels = rotation(day)
    if minute >= IMPORT_START:
        await refill.step(day, minute - IMPORT_START, channels)
        return
    if minute >= len(channels) * 2:
        name = channels[(minute - len(channels) * 2) % len(channels)]
        oldest = await asyncio.to_thread(index.oldest, name)
        if oldest and not worker.lock.locked():
            checked, removed = await verifier.check(oldest, len(oldest))
            await index.discard_many(removed)
            if checked:
                await asyncio.to_thread(index.confirm, checked)
            LOG.info("Сверка @%s: подтверждено %d, удалено %d", name, len(checked), len(removed))
        return
    name = channels[minute // 2]
    progress = await asyncio.to_thread(index.progress)
    cursor = progress.get(name, (0, 0))[1]
    history = minute % 2
    if history and not cursor:
        return
    page = await read_page(worker, name, cursor if history else 0)
    if page is None:
        return
    rows, offset = page
    if not history and offset and 0 < cursor <= offset:
        offset = cursor
    await asyncio.to_thread(index.save, name, day, offset, rows)
    LOG.info("Индекс @%s: обработано %d, позиция %d", name, len(rows), offset)


async def maintain_index(index: MusicIndex, worker: LiveSearch, container: AsyncContainer) -> None:
    verifier = IndexVerifier(worker)
    refill = NightRefill(container, index, worker)
    while True:
        try:
            if not await asyncio.to_thread(SESSION.is_file):
                index.enabled = False
            else:
                if not index.enabled:
                    await asyncio.to_thread(index.prepare)
                await night_step(index, worker, verifier, refill, datetime.now(TZ))
        except Exception as exc:
            LOG.warning("Ночной шаг музыки пропущен (%s)", type(exc).__name__)
        await asyncio.sleep(60)
