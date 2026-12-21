import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.api.routers import music_sources as api
from app.domain.entities.user import User
from app.domain.music.search import artist_hint, related_song
from app.infrastructure.cache import music_index as cache
from app.infrastructure.cache.music_search import RecentTitles
from app.infrastructure.telegram import live_music as tg
from app.infrastructure.telegram import music_night as night
from fakeredis.aioredis import FakeRedis
from telethon.errors import FloodWaitError

from tests.test_live_music import sample, source


def test_balanced_night_rotation():
    progress = {}
    for day in range(1, 7):
        selection = night.rotation(progress, day)
        assert len(selection) == 12
        for name in selection:
            progress[name] = day, 0
        assert not night.rotation(progress, day)
    assert set(progress) == set(night.CHANNELS)
    assert tg.fallback_handles("2026")[:2] == ["kalifarniya_kz", "popularity_english_songs"]
    assert not related_song("1465", "Kalifarniya", "114659")


def test_unambiguous_prefix():
    assert artist_hint("Kalifar", ["Kalifarniya & Guest", "Kalifarniya"]) == "Kalifarniya"
    assert artist_hint("Калифар", ["Kalifarniya"]) == "Kalifarniya"
    assert not artist_hint("Kalifar", ["Kalifarniya", "Kalifarnix"])
    assert not artist_hint("ARO", ["Aroma"])


@pytest.mark.parametrize("query", [
    "Орда Белгисиз жан", "Орда Белгісіз жан", "Orda Belgisiz Zhan",
    "Белгисиз жан", "1465", "Kalifar", "Калифар",
])
async def test_cold_telegram_search(query):
    calls = []

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(chats=[], messages=[], results=[])

        async def get_entity(self, handle):
            ch, _ = sample()
            ch.username = handle
            return ch

        async def iter_messages(self, peer, **kwargs):
            term = kwargs["search"]
            calls.append((peer.username, term))
            _, msg = sample()
            if peer.username == "music909mu" and term.casefold() == "белгісіз":
                msg.file.performer, msg.file.title = "ORDA", "Белгісіз Жан"
                yield msg
            if peer.username == "kalifarniya_kz" and term in ("1465", "", "Kalifarniya"):
                msg.file.performer, msg.file.title = "Kalifarniya", "1465"
                yield msg

    worker = tg.LiveSearch()
    worker.client = Client()
    rows = await worker.find(query)
    assert len(calls) <= tg.CHANNEL_LIMIT
    expected = "1465" if query in ("1465", "Kalifar", "Калифар") else "Белгісіз Жан"
    assert [row.title for row in rows] == [expected]


@pytest.fixture
def index(tmp_path):
    db = cache.MusicIndex(tmp_path / "titles.db")
    db.prepare()
    return db


async def test_disk_index_limits_lookup_and_invalidation(index, monkeypatch):
    monkeypatch.setattr(cache, "PER_CHANNEL", 2)
    row = source().model_copy(update={"performer": "Kalifarniya", "title": "1465"})
    index.save(row.channel, 12, 25, [row.model_copy(update={"post_id": n}) for n in range(1, 4)])
    assert index.progress()[row.channel] == (12, 25)
    for query in ("Калифар", "1465", "Kalifarniya — 1465", "1465 Калифарния"):
        assert {r.post_id for r in await index.lookup(query)} == {2, 3}
    assert not await index.lookup("14652")
    hits = await index.lookup("1465")
    assert hits[0].indexed
    await index.discard(hits[0])
    assert len(await index.lookup("1465")) == 1
    with closing(sqlite3.connect(index.path)) as db, db:
        db.execute("UPDATE posts SET seen = 0")
    assert not await index.lookup("1465")


async def test_index_serves_exact_hit_without_telegram(index, monkeypatch):
    monkeypatch.setattr(api, "music_index", index)
    monkeypatch.setattr(api, "recent_titles", RecentTitles())
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(tg.live, "search", search)
    item = source().model_copy(update={"performer": "ORDA", "title": "Белгісіз Жан"})
    index.save(item.channel, 7, 1, [item])
    music = AsyncMock()
    music.search.return_value = []
    async with FakeRedis(decode_responses=True) as redis:
        args = AsyncMock(), AsyncMock(), redis, music
        hits = await api.search(*args, "Орда Белгисиз жан", User(44))
        assert len(hits) == 1 and hits[0].performer == "ORDA"
        assert await redis.exists(f"qm:hit:44:{hits[0].id}")
        assert not await redis.exists(f"qm:hit:45:{hits[0].id}")
        search.assert_not_awaited()
        await api.search(*args, "Белгисиз жан", User(44), more=True)
        search.assert_awaited_once()


async def test_background_scan_skips_busy_and_obeys_floodwait():
    worker = tg.LiveSearch()
    worker.connect = AsyncMock()
    worker.client = AsyncMock()
    ch, msg = sample()
    worker.client.get_entity.return_value = ch
    worker.client.get_messages.return_value = [msg] * night.PAGE_SIZE
    async with worker.lock:
        assert await night.read_page(worker, ch.username, 0) is None
    worker.connect.assert_not_called()
    rows, cursor = await night.read_page(worker, ch.username, 10)
    assert cursor == msg.id and rows[0] == source()
    worker.client.download_media.assert_not_called()
    worker.client.get_messages.side_effect = FloodWaitError(request=None, capture=42)
    assert await night.read_page(worker, ch.username, cursor) is None
    assert worker.retry_after > 0
    assert await night.read_page(worker, ch.username, 0) is None
    assert worker.client.get_messages.await_count == 2
