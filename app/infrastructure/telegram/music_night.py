"""Ночная ротация источников в процессе API с действующей сессией поиска."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from itertools import zip_longest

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

LOG = logging.getLogger(__name__)
NIGHT_LIMIT = 12
PAGE_SIZE = 80
# Начинаем с источников, где живой поиск пропускает часть тегов.
_PRIORITY = ("kalifarniya_kz", "music909mu", "aidosik_music")
_KZ = (*_PRIORITY, *(name for name in KZ_CHANNELS if name not in _PRIORITY))
CHANNELS = tuple(
    name for group in zip_longest(_KZ, OTHER_CHANNELS, FOCUSED_CHANNELS)
    for name in group if name
)


def rotation(progress: dict[str, tuple[int, int]], day: int) -> list[str]:
    today = sum(value[0] == day for value in progress.values())
    older = [n for n in CHANNELS if progress.get(n, (0, 0))[0] < day]
    older.sort(key=lambda n: progress.get(n, (0, 0))[0])
    return older[:max(0, NIGHT_LIMIT - today)]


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
                return [], 0
            messages = await worker.client.get_messages(
                ch, offset_id=offset, limit=PAGE_SIZE, filter=InputMessagesFilterMusic(),
            )
            rows = [row for m in messages if (row := candidate(ch, m, ""))]
            return rows, messages[-1].id if len(messages) == PAGE_SIZE else 0
    except FloodWaitError as exc:
        await worker.budget.flood(exc.seconds)
        LOG.info("Ночной обход приостановлен Telegram на %d с", exc.seconds)
        return None


async def run_night(index: MusicIndex, worker: LiveSearch, day: int) -> None:
    progress = await asyncio.to_thread(index.progress)
    for name in rotation(progress, day):
        if datetime.now(TZ).hour != 3 or worker.search_wait:
            break
        cursor = progress.get(name, (0, 0))[1]
        try:
            newest = await read_page(worker, name, 0)
            if newest is not None:
                rows, offset = newest
                if cursor and offset and cursor <= offset:
                    await asyncio.sleep(30)
                    history = (
                        await read_page(worker, name, cursor)
                        if datetime.now(TZ).hour == 3 else None
                    )
                    if history is not None:
                        older, offset = history
                        rows.extend(older)
                    else:
                        offset = cursor
                await asyncio.to_thread(index.save, name, day, offset, rows)
                LOG.info("Музыка: @%s, обработано %d записей", name, len(rows))
        except Exception as exc:
            LOG.warning("Пропуск @%s (%s)", name, type(exc).__name__)
            await asyncio.to_thread(index.save, name, day, cursor, [])
        await asyncio.sleep(30)


async def maintain_index(index: MusicIndex, worker: LiveSearch) -> None:
    while True:
        try:
            if not await asyncio.to_thread(SESSION.is_file):
                index.enabled = False
            else:
                if not index.enabled:
                    await asyncio.to_thread(index.prepare)
                now = datetime.now(TZ)
                if now.hour == 3 and not worker.search_wait and not worker.budget.slow:
                    await run_night(index, worker, now.date().toordinal())
        except Exception as exc:
            LOG.warning("Ночной индекс недоступен (%s)", type(exc).__name__)
        await asyncio.sleep(300)
