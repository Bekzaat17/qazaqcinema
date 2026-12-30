"""IndexNow: что уходит поисковикам и когда отправка обязана молчать."""

from __future__ import annotations

import pytest
from app.api.routers.public_seo import indexnow_key
from app.config.settings import AppConfig
from app.infrastructure import indexnow
from app.infrastructure.indexnow import IndexNowPing
from fastapi import HTTPException

_KEY = "0123456789abcdef"
_URL = "https://qazaqcinema.kz/m/1-barbi"


def test_payload_points_to_the_public_key_file() -> None:
    assert IndexNowPing("https://qazaqcinema.kz/", _KEY).payload([_URL]) == {
        "host": "qazaqcinema.kz",
        "key": _KEY,
        "keyLocation": "https://qazaqcinema.kz/indexnow.txt",
        "urlList": [_URL],
    }


@pytest.mark.parametrize(
    ("site", "key", "urls"),
    [
        ("https://qazaqcinema.kz", "", [_URL]),
        ("http://localhost", _KEY, ["http://localhost/m/1"]),
        ("https://qazaqcinema.kz", _KEY, []),
    ],
)
async def test_nothing_leaves_without_key_https_or_urls(
    monkeypatch: pytest.MonkeyPatch, site: str, key: str, urls: list[str]
) -> None:
    def forbidden(**_: object) -> None:
        raise AssertionError("сеть не должна использоваться")

    monkeypatch.setattr(indexnow, "ClientSession", forbidden)
    assert await IndexNowPing(site, key).submit(urls) is False


async def test_key_file_is_served_only_when_configured() -> None:
    page = await indexnow_key(AppConfig(indexnow_key=_KEY))
    assert bytes(page.body).decode() == _KEY
    with pytest.raises(HTTPException):
        await indexnow_key(AppConfig(indexnow_key=""))
