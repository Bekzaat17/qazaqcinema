"""Проверка только ночного индекса. Общая с живым поиском сессия и пауза Telegram."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict, deque

from telethon.errors import FloodWaitError, RPCError

from app.infrastructure.telegram.live_music import (
    PARALLEL,
    LiveSearch,
    Source,
    candidate,
    public_channel,
)

LOG = logging.getLogger(__name__)
VALID_SECONDS = 300
MAX_ENTRIES = 4096
CHECK_SECONDS = 1.2
GROUPS_PER_MINUTE = 60


class IndexVerifier:
    def __init__(self, worker: LiveSearch) -> None:
        self.worker = worker
        self.valid: OrderedDict[str, float] = OrderedDict()
        self.calls: deque[float] = deque()

    def _fresh(self, row: Source) -> bool:
        return self.valid.get(row.model_dump_json(), 0) > time.monotonic()

    def _remember(self, row: Source) -> None:
        key = row.model_dump_json()
        self.valid[key] = time.monotonic() + VALID_SECONDS
        self.valid.move_to_end(key)
        if len(self.valid) > MAX_ENTRIES:
            self.valid.popitem(last=False)

    async def _group(self, rows: list[Source], removed: list[Source]) -> None:
        worker = self.worker
        try:
            async with asyncio.timeout(0.65):
                ch = await worker.peer(rows[0].channel.lower())
                if not public_channel(ch) or -(10**12 + ch.id) != rows[0].channel_id:
                    return
                messages = await worker.client.get_messages(ch, ids=[r.post_id for r in rows])
                # Неполный ответ не доказывает удаление. Telethon ставит None
                # на место MessageEmpty при запросе по списку идентификаторов.
                if len(messages) != len(rows):
                    return
                for row, msg in zip(rows, messages, strict=True):
                    if msg is not None and msg.id != row.post_id:
                        continue
                    if msg is None or candidate(ch, msg, "") != row.model_copy(
                        update={"indexed": False},
                    ):
                        removed.append(row)
                    else:
                        self._remember(row)
        except FloodWaitError as exc:
            worker.retry_at = max(worker.retry_at, time.monotonic() + exc.seconds)
        except (RPCError, OSError, ValueError):
            return
        except Exception as exc:
            # Сбой одного канала не прерывает проверку соседних групп.
            LOG.warning("Канал индекса недоступен (%s)", type(exc).__name__)

    async def check(self, rows: list[Source], limit: int) -> tuple[list[Source], list[Source]]:
        """Ожидающие параллельные запросы повторно проверяют кеш под общей блокировкой."""
        removed: list[Source] = []
        if not rows or limit <= 0:
            return [], removed
        if all(self._fresh(r) for r in rows[:limit]):
            return [r for r in rows if self._fresh(r)], removed
        worker = self.worker
        try:
            async with asyncio.timeout(CHECK_SECONDS), worker.lock:
                if all(self._fresh(r) for r in rows[:limit]):
                    return [r for r in rows if self._fresh(r)], removed
                now = time.monotonic()
                while self.calls and self.calls[0] <= now - 60:
                    self.calls.popleft()
                groups: dict[tuple[str, int], list[Source]] = {}
                for row in rows:
                    if not self._fresh(row):
                        groups.setdefault((row.channel.lower(), row.channel_id), []).append(row)
                pending = list(groups.values())[:min(12, GROUPS_PER_MINUTE - len(self.calls))]
                if pending and not worker.retry_after:
                    await worker.connect()
                    while pending and not worker.retry_after:
                        missing = limit - len({r.key for r in rows if self._fresh(r)})
                        if missing <= 0:
                            break
                        size = min(PARALLEL, missing)
                        batch, pending = pending[:size], pending[size:]
                        self.calls.extend(time.monotonic() for _ in batch)
                        await asyncio.gather(*(self._group(group, removed) for group in batch))
        except FloodWaitError as exc:
            worker.retry_at = max(worker.retry_at, time.monotonic() + exc.seconds)
        except TimeoutError:
            pass
        except Exception as exc:
            LOG.warning("Проверка индекса недоступна (%s)", type(exc).__name__)
        return [r for r in rows if self._fresh(r)], removed
