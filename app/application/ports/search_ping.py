"""Порт: сообщить поисковикам, что на сайте появились или изменились страницы."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class SearchPing(Protocol):
    async def submit(self, urls: Sequence[str]) -> bool:
        """Отправить абсолютные адреса. True — приняты; False — не настроено или сбой.

        Исключений не бросает: подсказка поисковику не должна ронять публикацию фильма.
        """
        ...
