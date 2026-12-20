from datetime import UTC, date, datetime, timedelta

import pytest
from app.application.services.wave_service import WaveService
from app.config.music import ALL_MIXES
from app.domain.music.rankings import FEEDS, Feed, combined, replace_slots
from app.domain.music.track import track_key
from app.infrastructure.db.music_models import TrackModel
from app.infrastructure.db.repositories.music import PgTrackRepository
from app.infrastructure.db.repositories.wave import PgWaveStore
from app.infrastructure.music_charts import parse_chart

TODAY = date(2026, 12, 20)
FEED = Feed("test", "test", "Chart Kazakhstan", length=2, max_age=4)
HTML = """<title>Chart Kazakhstan</title><span class="pagetitle">2026/12/19 | </span>
<table><tr><td>1</td><td>+</td><td><a>Artist</a> - Song A</td></tr>
<tr><td>2</td><td>=</td><td><div>Artist - Song B</div></td></tr></table>"""


def test_chart_metadata_and_positions():
    assert parse_chart(FEED, HTML, TODAY) == ["artist song a", "artist song b"]
    assert combined({"a": ["x", "y"], "b": ["z", "y"]})[0] == "y"


@pytest.mark.parametrize("broken", [
    HTML.split("<tr><td>2")[0], HTML.replace("Song B", "Song A"),
    HTML.replace(">2<", ">3<"), HTML.replace("Kazakhstan", "Other"),
    HTML.replace("12/19", "11/19"), HTML.replace("12/19", "12/21"),
    HTML.replace("Artist - ", ""), "<html>Service unavailable</html>",
])
def test_bad_snapshot_is_rejected(broken):
    with pytest.raises(ValueError):
        parse_chart(FEED, broken, TODAY)


def test_only_displace_as_many_as_replaced():
    assert replace_slots([3, 4, 4], [1, 2, 3], 3) == [3, 4, 1]
    assert replace_slots([], [1, 2, 3], 3) == [1, 2, 3]
    assert replace_slots([5, 4, 3, 2, 1], [1, 2, 3], 3) == [5, 4, 3]


async def test_daily_reconciliation_without_deleting_tracks(session):
    def song(i: int) -> TrackModel:
        return TrackModel(
            id=i, performer="Kendrick Lamar", title=f"Song {i}", duration_sec=100,
            search_key=track_key("Kendrick Lamar", f"Song {i}"), uploader_id=1,
            file_unique_id=f"file{i}", telegram_file_id="test",
        )

    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    session.add_all([song(i) for i in (1, 2, 3)])
    await session.commit()
    store = PgWaveStore(session)
    service = WaveService(store, PgTrackRepository(session))
    first = [song(i).search_key for i in (1, 2)]
    assert await store.refresh(now, {f.key: first for f in FEEDS})
    assert not await store.refresh(now, {"apple_kz": [song(3).search_key]})
    assert (await store.digest())["top_kz"] == [1, 2]
    assert (await store.digest())["hip_hop"] == [1, 2]
    detail = (await service.charts(ALL_MIXES, "spotify_kz"))[0]
    assert [t.id for t in detail.tracks] == [1, 2]
    previews = await service.charts(ALL_MIXES)
    assert next(v for v in previews if v.collection.key == "spotify_kz").total == 2
    # Только одна доступная замена, второй слот сохраняется.
    next_chart = [song(i).search_key for i in (3, 4)]
    assert await store.refresh(now + timedelta(days=1), {"apple_kz": next_chart})
    assert (await store.digest())["apple_kz"] == [3, 1]
    assert (await store.digest())["spotify_kz"] == [1, 2]
    session.add(song(4))
    await session.commit()
    # Источник недоступен, но новый трек появился в каталоге.
    assert await store.refresh(now + timedelta(days=2), {})
    assert (await store.digest())["apple_kz"] == [3, 4]
    assert await store.refresh(now + timedelta(days=3), {"apple_kz": ["missing"]})
    assert (await store.digest())["apple_kz"] == [3, 4]
    assert len(await PgTrackRepository(session).list_by_ids([1, 2, 3, 4])) == 4


async def test_failed_refresh_keeps_last_committed_snapshot(session, monkeypatch):
    store = PgWaveStore(session)
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    assert await store.refresh(now, {"apple_kz": ["first"]})
    before = await store.digest()
    with monkeypatch.context() as patch:
        async def fail() -> None:
            await session.flush()
            raise RuntimeError("commit failed")

        patch.setattr(session, "commit", fail)
        with pytest.raises(RuntimeError, match="commit failed"):
            await store.refresh(now + timedelta(days=1), {"apple_kz": ["second"]})
    await session.rollback()
    assert await store.digest() == before
    assert await store.refresh(now + timedelta(days=1))
