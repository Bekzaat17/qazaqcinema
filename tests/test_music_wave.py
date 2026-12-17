from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from app.application.services.wave_service import WaveService
from app.domain.analytics.events import EventKind
from app.domain.entities.enums import UserStatus
from app.domain.entities.user import User
from app.domain.music.wave import Station, trending
from app.infrastructure.db.models import UserEventModel, UserModel
from app.infrastructure.db.music_models import TrackModel
from app.infrastructure.db.repositories.music import PgTrackRepository
from app.infrastructure.db.repositories.wave import PgWaveStore
from app.infrastructure.scheduler import build_scheduler

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


def test_digest_schedule_and_ranking():
    job = build_scheduler(AsyncMock()).get_job("music_digest")
    assert job.trigger.get_next_fire_time(None, NOW) == NOW.replace(hour=22, minute=30)
    assert job.max_instances == 1 and job.coalesce
    assert trending([(1, 2, 2, 0), (2, 1, 6, 1), (3, 0, 3, 3)]) == {
        "day_hits": [1, 2], "week_hits": [2, 3, 1], "rising": [2],
    }


async def setup_wave(session):
    session.add_all([UserModel(telegram_id=i) for i in (1, 2, 3)])
    for i in range(1, 36):
        session.add(TrackModel(
            id=i, performer=f"Band {i % 10}", title=f"Song {i}", duration_sec=100,
            file_unique_id=f"file{i}", telegram_file_id="test", uploader_id=1, is_hidden=i == 35,
        ))
    await session.flush()
    for uid in (1, 1, 2, 3):
        session.add(UserEventModel(user_id=uid, kind=EventKind.TRACK_PLAY.value, meta="1",
                                   created_at=NOW - timedelta(hours=1)))
    await session.commit()
    store = PgWaveStore(session)
    return store, WaveService(store, PgTrackRepository(session))


async def test_refresh_keeps_snapshot_and_hides_removed_tracks(session):
    store, service = await setup_wave(session)
    assert await store.refresh(NOW)
    assert not await store.refresh(NOW)
    chart = await store.digest()
    assert chart["day_hits"] == chart["rising"] == [1]
    assert 35 not in chart["new"]
    assert (await service.charts((), "day_hits"))[0].tracks[0].id == 1
    previews = await service.charts(())
    newest = next(v for v in previews if v.collection.key == "new")
    assert newest.total == 30 and len(newest.tracks) == 6
    await PgTrackRepository(session).hide(1)
    assert not await service.charts((), "day_hits")


async def test_personal_queue_and_access(session):
    _, service = await setup_wave(session)
    user = User(1)
    for action in ("open", "next", "radio", "save", "restore", "daily", "stats", "reset",
                   "again", "hide", "block", "more", "less", "favorite", "request"):
        with pytest.raises(PermissionError):
            await service.wave(user, NOW, action)
    with pytest.raises(PermissionError):
        await service.wave(user, NOW, "configure", Station(seeds=[1]))
    user.status = UserStatus.ACTIVE
    user.expires_at = NOW + timedelta(hours=1)
    first = await service.wave(user, NOW, "open")
    assert len(first.tracks) == len(first.reasons) == 20
    assert 35 not in [t.id for t in first.tracks]
    assert first == await service.wave(user, NOW, "open")
    top = first.tracks[0]
    after = await service.wave(user, NOW, "next", track_id=top.id)
    assert after.tracks == first.tracks[1:]
    blocked = after.tracks[0]
    after = await service.wave(user, NOW, "block", track_id=blocked.id)
    assert not any(t.performer == blocked.performer for t in after.tracks)
    await service.wave(user, NOW, "configure", Station(discovery=60))
    saved = await service.wave(user, NOW, "save")
    assert len(saved.saved) == 1
    assert (await service.wave(user, NOW, "stats")).stats == [("Band 1", 2)]
    expiry = user.expires_at
    for action in ("open", "next", "reset"):
        with pytest.raises(PermissionError):
            await service.wave(user, expiry, action)
    other = User(2, status=UserStatus.ACTIVE, expires_at=expiry)
    assert not (await service.wave(other, NOW, "open")).saved
    user.expires_at += timedelta(days=1)
    renewed = await service.wave(user, expiry, "open")
    assert renewed.station.discovery == 60
    assert renewed.tracks == saved.tracks and renewed.saved == saved.saved
    assert (await service.wave(user, NOW, "restore")).station.discovery == 60
    assert not (await service.wave(user, NOW, "reset")).saved


async def test_wave_api_and_empty_catalog(session):
    from app.api.routers.music import StationIn, WaveIn, wave_action
    from fastapi import HTTPException
    from pydantic import ValidationError

    session.add(UserModel(telegram_id=1))
    await session.commit()
    service = WaveService(PgWaveStore(session), PgTrackRepository(session))
    active = User(1, status=UserStatus.ACTIVE, expires_at=datetime.now(UTC) + timedelta(days=1))
    assert not (await wave_action(WaveIn(), service, active)).tracks
    with pytest.raises(HTTPException) as denied:
        await wave_action(WaveIn(), service, User(1))
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as error:
        await wave_action(WaveIn(action="configure", station=StationIn(daily=True)),
                          service, User(1))
    assert error.value.status_code == 403
    with pytest.raises(ValidationError):
        StationIn(seeds=[2**40])
