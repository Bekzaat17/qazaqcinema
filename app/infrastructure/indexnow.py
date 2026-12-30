"""IndexNow: мгновенная подсказка Яндексу, Bing и другим участникам протокола.

Одной отправки на общий адрес достаточно: участники обмениваются адресами между собой.
⚠️ Google протокол не поддерживает — для него остаются sitemap и Search Console.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout

logger = logging.getLogger(__name__)

_ENDPOINT = "https://api.indexnow.org/indexnow"
# Отправка стоит на пути визарда /add: админ не должен ждать чужой сервис.
_TIMEOUT = ClientTimeout(total=5)
# Путь файла, которым сайт подтверждает владение ключом. Лежит в корне: ключ из
# подкаталога действовал бы только на адреса внутри него.
KEY_PATH = "/indexnow.txt"


class IndexNowPing:
    def __init__(self, site_url: str, key: str) -> None:
        self._site = site_url.rstrip("/")
        self._key = key

    def payload(self, urls: Sequence[str]) -> dict[str, object]:
        return {
            "host": urlsplit(self._site).netloc,
            "key": self._key,
            "keyLocation": f"{self._site}{KEY_PATH}",
            "urlList": list(urls),
        }

    async def submit(self, urls: Sequence[str]) -> bool:
        # Без https это dev или тесты: чужим поисковикам localhost не показываем.
        if not self._key or not urls or not self._site.startswith("https://"):
            return False
        try:
            async with (
                ClientSession(timeout=_TIMEOUT) as client,
                client.post(_ENDPOINT, json=self.payload(urls)) as response,
            ):
                # 202 — адреса приняты, ключ ещё проверяется.
                if response.status in (200, 202):
                    logger.info("IndexNow: принято %d адресов (%s)", len(urls), response.status)
                    return True
                body = (await response.text())[:300]
                logger.warning("IndexNow отклонил адреса: %s %s", response.status, body)
        except (ClientError, TimeoutError) as exc:
            logger.warning("IndexNow недоступен: %r", exc)
        return False
