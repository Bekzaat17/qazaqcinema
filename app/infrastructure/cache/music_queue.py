"""Один процесс uvicorn, один клиент Telegram. Не создаём фоновых задач на запрос."""
import asyncio
from collections.abc import Awaitable, Callable

from app.infrastructure.cache.music_search import SearchPage

Refresh = Callable[[], Awaitable[SearchPage | None]]


class SearchQueue:
    """FIFO для промахов кеша. Клиенты одного запроса разделяют только метаданные."""

    def __init__(self, capacity: int = 5, max_clients: int = 80, wait: float = 5) -> None:
        self._capacity = capacity
        self._max_clients = max_clients
        self._wait = wait
        self._clients = 0
        self._lock = asyncio.Lock()
        self._pending: dict[tuple[str, bool], asyncio.Future[SearchPage | None]] = {}

    async def run(
        self, query: str, more: bool, refresh: Refresh,
    ) -> SearchPage | None:
        key = (query.casefold(), more)
        if self._clients >= self._max_clients:
            return None
        self._clients += 1
        try:
            if shared := self._pending.get(key):
                # Отмена ожидания одним слушателем не отменяет поиск для остальных.
                return await asyncio.shield(shared)
            if len(self._pending) >= self._capacity:
                return None
            return await self._lead(key, refresh)
        finally:
            self._clients -= 1

    async def _lead(self, key: tuple[str, bool], refresh: Refresh) -> SearchPage | None:
        result: asyncio.Future[SearchPage | None] = asyncio.get_running_loop().create_future()
        self._pending[key] = result
        page = None
        try:
            try:
                async with asyncio.timeout(self._wait):
                    await self._lock.acquire()
            except TimeoutError:
                return None
            try:
                page = await refresh()
                return page
            finally:
                self._lock.release()
        finally:
            self._pending.pop(key)
            result.set_result(page)


search_queue = SearchQueue()
