"""Один бюджет сетевых операций для сессии поиска в процессе API."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import deque
from pathlib import Path

LOG = logging.getLogger(__name__)


class MusicBudget:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._calls: deque[float] = deque()
        self._save_lock = asyncio.Lock()
        self.until = 0.0
        self.slow_until = 0.0
        self._backoff = 0

    @property
    def slow(self) -> bool:
        return time.monotonic() < self.slow_until

    @property
    def wait(self) -> int:
        now = time.monotonic()
        while self._calls and self._calls[0] <= now - 60:
            self._calls.popleft()
        until = self.until
        burst, minute = (4, 8) if self.slow else (12, 24)
        if len(self._calls) >= burst:
            until = max(until, self._calls[-burst] + 10)
        if len(self._calls) >= minute:
            until = max(until, self._calls[-minute] + 60)
        return max(0, math.ceil(until - now))

    @property
    def background_ready(self) -> bool:
        # Не занимать сессию сразу после поиска и оставить запас на следующую страницу.
        return (not self.slow and not self.wait and len(self._calls) < 12
                and (not self._calls or time.monotonic() - self._calls[-1] >= 10))

    def take(self) -> bool:
        # Без ожидания и без await между проверкой и списанием.
        if self.wait:
            return False
        self._calls.append(time.monotonic())
        return True

    def restore(self) -> None:
        if not self.path:
            return
        try:
            until, backoff = json.loads(self.path.read_text())
            self.until = time.monotonic() + float(until) - time.time()
            self.slow_until = self.until + 1800
            self._backoff = int(backoff)
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, OSError):
            LOG.warning("Не удалось прочитать паузу Telegram")
            self.slow_until = time.monotonic() + 1800

    def _save(self) -> None:
        if self.path:
            tmp = self.path.with_suffix(".tmp")
            until = time.time() + self.until - time.monotonic()
            tmp.write_text(json.dumps([until, self._backoff]))
            tmp.replace(self.path)

    async def flood(self, seconds: int) -> None:
        now = time.monotonic()
        # Параллельные ответы одного пакета не удваивают задержку.
        if now >= self.until:
            self._backoff = min(900, self._backoff * 2) if self.slow and self._backoff else 60
        self.until = max(self.until, now + max(seconds, self._backoff))
        self.slow_until = self.until + 1800
        LOG.warning("Пауза Telegram %d с, поиск приостановлен на %d с", seconds, self.wait)
        if self.path:
            async with self._save_lock:
                try:
                    await asyncio.to_thread(self._save)
                except OSError:
                    LOG.warning("Не удалось сохранить паузу Telegram")
