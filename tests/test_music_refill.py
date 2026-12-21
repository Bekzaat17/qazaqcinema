from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from app.application.ports.lock import Lock
from app.application.ports.music import MusicRequestRepository
from app.application.services.music_catalog_service import MusicCatalogService
from app.config.settings import AppConfig
from app.domain.music.track import AudioUpload
from app.infrastructure.cache import music_index as cache
from app.infrastructure.db.repositories.music import PgMusicRequestRepository, PgTrackRepository
from app.infrastructure.db.repositories.wave import PgWaveStore
from app.infrastructure.telegram import live_music as tg
from app.infrastructure.telegram import music_night as night
from app.infrastructure.telegram import music_refill as refill
from sqlalchemy.ext.asyncio import AsyncSession

from tests.test_live_music import source
from tests.test_music_services import _catalog, _upload


@pytest.fixture
def index(tmp_path):
    db = cache.MusicIndex(tmp_path / "titles.sqlite")
    db.prepare()
    return db


def test_rotation_and_space_limits(index, monkeypatch):
    monkeypatch.setattr(cache, "MAX_POSTS", 3)
    for i in range(4):
        row = source().model_copy(update={"channel": f"test{i}", "channel_id": -10 - i})
        index.save(row.channel, 1, 0, [row])
    assert len(index._lookup("Ауру")) == 3
    assert index.claim(12345)
    index.prepare()
    assert not index.claim(12345)
    monkeypatch.setattr(cache, "MIN_FREE", 10**20)
    assert not index.claim(12346)


async def test_history_cursor_and_skipped_busy_steps(index, monkeypatch):
    now = datetime(2026, 12, 22, tzinfo=night.TZ)
    name = night.rotation(now.toordinal())[0]
    worker = tg.LiveSearch()
    reader = AsyncMock(side_effect=[([], 900), ([], 820), ([], 950)])
    monkeypatch.setattr(night, "read_page", reader)
    args = index, worker, AsyncMock(), AsyncMock()
    async with worker.lock:
        await night.night_step(*args, now)
    reader.assert_not_called()
    await night.night_step(*args, now)
    await night.night_step(*args, now)
    await night.night_step(*args, now.replace(minute=1))
    assert [c.args[2] for c in reader.await_args_list] == [0, 900]
    assert index.progress()[name][1] == 820
    # Следующая свежая страница не затирает позицию истории.
    monkeypatch.setattr(night, "rotation", lambda day: (name,) * 70)
    await night.night_step(*args, now.replace(minute=2))
    assert index.progress()[name][1] == 820
    await worker.budget.flood(1)
    await night.night_step(*args, now.replace(hour=3))
    args[-1].step.assert_not_called()


async def test_audit_only_purges_confirmed_removals(index):
    now = datetime(2026, 12, 22, 2, 20, tzinfo=night.TZ)
    name = night.rotation(now.toordinal())[0]
    rows = [source().model_copy(update={"channel": name, "post_id": i}) for i in range(3)]
    index.save(name, 1, 0, rows)
    with closing(cache.sqlite3.connect(index.path)) as db, db:
        db.execute("UPDATE posts SET seen=seen-90000")
    a, b, _ = index.oldest(name)
    verifier = AsyncMock()
    verifier.check.return_value = [a], [b]
    await night.night_step(index, tg.LiveSearch(), verifier, AsyncMock(), now)
    assert {r.post_id for r in index.oldest(name)} == {2}
    assert {r.post_id for r in await index.lookup("Ауру")} == {0, 2}


def test_rank_requests_before_charts_then_themes():
    request = source().model_copy(update={"indexed": True})
    chart = request.model_copy(update={"performer": "Other", "title": "Single"})
    theme = request.model_copy(update={"performer": "BTS", "title": "New"})
    unrelated = request.model_copy(update={"performer": "Unrelated", "title": "Unknown"})
    rows = [theme, unrelated, chart, request, source()]
    assert refill.rank(rows, [request.key], [chart.key], [], -555) == [request, chart, theme]
    assert not refill.rank(rows, [request.key], [chart.key], [-123], -555)
    assert not refill.rank(rows, [request.key], [chart.key], [], request.channel_id)


async def test_import_does_not_change_personal_library_or_send_messages():
    catalog, tracks, library, requests, events = _catalog()
    now = datetime.now(UTC)
    requests.voters = [99]
    for i in range(2):
        await catalog.ingest(_upload(str(i)), 0, now, archive_id=30 + i)
    assert len(tracks.rows) == 1 and requests.fulfilled
    assert not library.saved and not events.added
    assert not catalog._notifier.sent


async def test_night_import_to_digest_and_repeat(session, index, monkeypatch):
    now = datetime(2026, 12, 22, 3, 0, tzinfo=UTC)
    worker = tg.LiveSearch()
    config = AppConfig()
    config.bot.music_channel_id = -100555
    config.bot.music_source_ids = []
    config.bot.music_nightly_limit = 2
    row = source().model_copy(update={"performer": "BTS", "title": "Single"})
    index.save(row.channel, 1, 0, [row, row.model_copy(update={"post_id": 50})])
    requests = PgMusicRequestRepository(session)
    await requests.vote(55, row.key, "BTS Single", now)
    repo = PgTrackRepository(session)
    catalog = MusicCatalogService(repo, AsyncMock(), requests, AsyncMock(), AsyncMock(),
                                  AsyncMock(), AsyncMock())
    services = {
        MusicRequestRepository: requests, MusicCatalogService: catalog, Lock: AsyncMock(),
        AsyncSession: session, AppConfig: config, Bot: AsyncMock(),
    }

    class Container:
        async def get(self, key):
            return services[key]

        @asynccontextmanager
        async def __call__(self):
            yield self

    runner = refill.NightRefill(Container(), index, worker)
    copy = AsyncMock(return_value=(AudioUpload("file", "uid", 200, "Single", "BTS"), 456))
    monkeypatch.setattr(refill, "import_post", copy)
    for day, slot in [(1, 0), (1, 1), (2, 0)]:
        await runner.step(day, slot, (row.channel,))
    copy.assert_awaited_once()
    assert copy.await_args.args[2].indexed
    track = await repo.by_unique_id("uid")
    assert track.archive_message_id == 456 and not track.saves_count
    assert not await requests.list_open(10)
    store = PgWaveStore(session)
    assert await store.refresh(now, {"spotify_kz": [row.key]})
    digest = await store.digest()
    for slug in ("new", "k_pop", "spotify_kz", "top_kz"):
        assert track.id in digest[slug]
    assert track.id not in digest["rap"]


async def test_recent_search_preempts_background_and_disabled_import(index):
    worker = tg.LiveSearch()
    assert worker.budget.take()
    job = AsyncMock()
    now = datetime(2026, 12, 22, 3, tzinfo=night.TZ)
    await night.night_step(index, worker, AsyncMock(), job, now)
    job.step.assert_not_called()
    config = AppConfig()
    config.bot.music_nightly_limit = 0
    container = AsyncMock()
    container.get.return_value = config
    runner = refill.NightRefill(container, index, tg.LiveSearch())
    await runner.step(1, 0, night.CHANNELS)
    assert runner.day == 0


async def test_hidden_or_existing_song_cannot_be_reintroduced_by_nightly_copy(session):
    from app.domain.music.track import Track

    repo = PgTrackRepository(session)
    original = await repo.add(Track("Song", "BTS", 190, "file1", "unique1", 42))
    assert original.id
    await repo.hide(original.id)
    other = await repo.add(Track("Song", "BTS", 199, "file2", "unique2", 0))
    assert other.id == original.id and other.is_hidden
    assert not await repo.by_unique_id("unique2")
