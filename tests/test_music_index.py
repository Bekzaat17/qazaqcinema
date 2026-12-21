import asyncio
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
from app.infrastructure.telegram.music_availability import IndexVerifier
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


def verifier_for(monkeypatch):
    worker = tg.LiveSearch()
    worker.connect = AsyncMock()
    worker.client = AsyncMock()
    ch, msg = sample()
    worker.client.get_entity.return_value = ch
    worker.client.get_messages.return_value = [msg]
    verifier = IndexVerifier(worker)
    monkeypatch.setattr(api, "index_verifier", verifier)
    return verifier, msg


async def test_index_verifies_exact_hit_and_completes_page(index, monkeypatch):
    verifier, msg = verifier_for(monkeypatch)
    msg.file.performer, msg.file.title = "ORDA", "Белгісіз Жан"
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
        search.assert_awaited_once()
        assert search.await_args.kwargs["goal"].needed == 9
        verifier.worker.client.get_messages.assert_awaited_once()
        await api.search(*args, "Белгисиз жан", User(44), more=True)
        assert search.await_count == 2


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


async def test_verifier_batches_deletion_replacement_and_refill(index, monkeypatch):
    verifier, msg = verifier_for(monkeypatch)
    rows = [source().model_copy(update={"post_id": i, "document_id": 996 + i})
            for i in range(1, 4)]
    _, replaced = sample()
    replaced.id = 2
    verifier.worker.client.get_messages.return_value = [None, replaced, msg]
    index.save(rows[0].channel, 7, 0, rows)
    monkeypatch.setattr(api, "music_index", index)
    monkeypatch.setattr(api, "recent_titles", RecentTitles())
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(tg.live, "search", search)
    music = AsyncMock()
    music.search.return_value = []
    async with FakeRedis(decode_responses=True) as redis:
        hits = await api.search(AsyncMock(), AsyncMock(), redis, music, "Ауру", User(8), limit=1)
        assert len(hits) == 1
        delivered = tg.Source.model_validate_json(await redis.get("qm:hit:8:" + hits[0].id))
        assert delivered.post_id == 3 and delivered.indexed
    search.assert_not_awaited()
    assert [r.post_id for r in await index.lookup("Ауру")] == [3]
    verifier.worker.client.get_messages.assert_awaited_once()
    verifier.worker.client.download_media.assert_not_called()


async def test_index_cache_shared_and_expires(monkeypatch):
    from app.infrastructure.telegram import music_availability

    verifier, msg = verifier_for(monkeypatch)
    row = source().model_copy(update={"indexed": True})
    now = 1000
    monkeypatch.setattr(music_availability, "time", SimpleNamespace(monotonic=lambda: now))
    results = await asyncio.gather(*(verifier.check([row], 1) for _ in range(40)))
    assert all(result == ([row], []) for result in results)
    client = verifier.worker.client
    client.get_messages.assert_awaited_once()
    now += 299
    assert await verifier.check([row], 1) == ([row], [])
    client.get_messages.assert_awaited_once()
    now += 1
    msg.file.title = "Changed"
    assert await verifier.check([row], 1) == ([], [row])
    assert client.get_messages.await_count == 2


@pytest.mark.parametrize("error", [TimeoutError(), OSError(), None])
async def test_index_never_shows_or_erases_unconfirmed_posts(monkeypatch, error):
    verifier, _ = verifier_for(monkeypatch)
    client = verifier.worker.client
    client.get_messages.side_effect = error
    client.get_messages.return_value = []
    assert await verifier.check([source().model_copy(update={"indexed": True})], 1) == ([], [])
    assert not verifier.valid


async def test_index_floodwait_blocks_next_request(monkeypatch):
    verifier, _ = verifier_for(monkeypatch)
    client = verifier.worker.client
    client.get_messages.side_effect = FloodWaitError(request=None, capture=42)
    rows = [source().model_copy(update={"indexed": True})]
    assert await verifier.check(rows, 1) == ([], [])
    assert verifier.worker.retry_after > 0
    assert await verifier.check(rows, 1) == ([], [])
    client.get_messages.assert_awaited_once()


async def test_index_deletion_does_not_remove_newer_version(index):
    row = source()
    index.save(row.channel, 1, 3, [row])
    old = await index.lookup("Ауру")
    index.save(row.channel, 2, 3, [row.model_copy(update={"document_id": 555})])
    await index.discard_many(old)
    assert (await index.lookup("Ауру"))[0].document_id == 555


@pytest.mark.parametrize("q", ["Кино", "Jazz", "N95", "1465", "Орда Белгисиз жан", "Kalifar"])
def test_first_channels_are_diverse_even_with_many_discovered_peers(q):
    found = [f"artist{i}" for i in range(6)]
    order = tg.channel_order(q, found, found)
    first = order[:6]
    assert first[:2] == found[:2]
    assert len(set(first) & set(tg.KZ_CHANNELS)) >= 2
    assert len(set(first) & set(tg.OTHER_CHANNELS)) >= 2
    assert len(set(order)) == len(order)


async def test_live_concurrency_and_partial_timeout():
    active = peak = 0
    visited = []

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(chats=[], messages=[], results=[])

        async def get_entity(self, handle):
            ch, _ = sample()
            ch.username = handle
            return ch

        async def iter_messages(self, peer, **kwargs):
            nonlocal active, peak
            visited.append(peer.username)
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0)
                if peer.username == "popularity_english_songs":
                    raise TimeoutError
                if peer.username == "kalifarniya_kz":
                    _, msg = sample()
                    msg.file.title, msg.file.performer = "1465", "Kalifarniya"
                    yield msg
            finally:
                active -= 1

    worker = tg.LiveSearch()
    worker.client = Client()
    rows = await worker.find("1465")
    assert [r.title for r in rows] == ["1465"]
    assert peak == tg.PARALLEL == 2
    assert len(visited) <= tg.CHANNEL_LIMIT
    assert visited[:6] == tg.fallback_handles("1465")[:6]


async def test_night_and_verifier_share_foreground_budget(monkeypatch):
    verifier, msg = verifier_for(monkeypatch)
    worker = verifier.worker
    assert all(worker.budget.take() for _ in range(11))
    row = source().model_copy(update={"indexed": True})
    assert await verifier.check([row], 1) == ([row], [])
    assert worker.search_wait > 0
    assert await night.read_page(worker, row.channel, msg.id) is None
    assert await worker.search("Ауру") is None
    assert await verifier.check([row], 1) == ([row], [])
    worker.client.get_messages.assert_awaited_once()
    assert not worker.retry_after
