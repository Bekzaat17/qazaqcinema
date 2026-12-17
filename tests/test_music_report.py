from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.api.routers.auth import authenticate
from app.application.ports.telegram import TelegramNotifier
from app.config.settings import AppConfig
from app.domain.analytics.events import EventKind
from app.domain.analytics.music_report import render_music_report
from app.domain.entities.user import User
from app.infrastructure.db.models import UserEventModel, UserModel
from app.infrastructure.db.music_models import TrackModel
from app.infrastructure.db.repositories.music_report import PgMusicReports
from app.infrastructure.scheduler import _music_report_job, build_scheduler
from sqlalchemy.ext.asyncio import AsyncSession

END = datetime(2026, 12, 17, 17, tzinfo=UTC)
DAY = timedelta(days=1)


def config() -> AppConfig:
    return SimpleNamespace(  # type: ignore[return-value]
        bot=SimpleNamespace(admin_user_ids=[99], public_channel_username="qazaqcinema")
    )


async def test_auth_sections():
    auth = AsyncMock()
    auth.bootstrap.return_value = auth.authenticate.return_value = User(42)
    sessions = AsyncMock()
    sessions.create.return_value = "ok"
    await authenticate(auth, sessions, config(), "signed", "music")
    await authenticate(auth, sessions, config(), "signed", "refresh")
    auth.bootstrap.assert_awaited_once_with("signed", music=True)
    auth.authenticate.assert_awaited_once_with("signed")


def test_daily_music_schedule():
    scheduler = build_scheduler(AsyncMock())
    job = scheduler.get_job("music_daily_report")
    assert job.trigger.get_next_fire_time(None, END) == END + timedelta(minutes=2)
    assert job.max_instances == 1 and job.coalesce
    assert scheduler.get_job("daily_report") is not None


async def test_report(session: AsyncSession):
    reports = PgMusicReports(session, config())
    empty = await reports.daily(END)
    assert empty.visitors == empty.sent == empty.catalog == 0
    assert "дерек" in render_music_report(empty)
    partial = replace(empty, history_days=1, visitors=4, previous_visitors=1)
    assert "+300%" not in render_music_report(partial)
    falling = replace(empty, history_days=2, visitors=3, previous_visitors=4, opens=6)
    assert "-25%" in render_music_report(falling)
    assert "(+6)" in render_music_report(falling)
    session.add_all(UserModel(telegram_id=i) for i in [1, 2, 3, 4, 99])
    await session.flush()

    def event(uid, days, kind=EventKind.MUSIC_OPEN, meta=None):
        session.add(UserEventModel(
            user_id=uid, kind=kind.value, created_at=END - days * DAY, meta=meta,
        ))

    event(1, 15)
    event(1, 14)
    event(1, 8)
    event(2, 7)
    event(2, 2)
    event(2, 1)
    event(2, 0.5)
    event(3, 0.2)
    event(4, 0)
    event(4, 0.3, EventKind.OPEN, "ch")
    event(99, 0.1)
    for days in (2, 1.1, 1.2, 1.3, 0, 2.1):
        event(2, days, EventKind.TRACK_PLAY, "1")
    event(99, 1.4, EventKind.TRACK_PLAY, "1")
    for uid in (2, 2, 3, 99):
        event(uid, 0.3, EventKind.TRACK_PLAY, "1")
    event(99, 0.1, EventKind.TRACK_PLAY, "2")
    for i, uid in enumerate((99, 2, 3), 1):
        session.add(TrackModel(
            id=i, uploader_id=uid, title="A & B", performer="<test>", duration_sec=180,
            file_unique_id=str(i), telegram_file_id="file", created_at=END - DAY, is_hidden=i == 3,
        ))
    await session.flush()
    report = await reports.daily(END)
    assert (report.visitors, report.opens, report.returning) == (2, 3, 1)
    assert (report.previous_visitors, report.previous_opens) == (1, 1)
    assert (report.week, report.previous_week) == (2, 1)
    assert (report.sent, report.recipients) == (3, 2)
    assert (report.catalog, report.added, report.uploads) == (2, 2, 1)
    assert (report.previous_recipients, report.previous_sent) == (1, 4)
    message = render_music_report(report)
    assert "22:00" in message and "+100%" in message and "+200%" in message
    assert "Ән алғандар — <b>2</b> адам (+1, +100%)" in message
    assert "Жіберілген әндер — <b>3</b> (-1, -25%)" in message
    assert "сұратқан әндер" not in message and "A &amp; B" not in message

    notifier = AsyncMock(spec=TelegramNotifier)
    repo = AsyncMock()
    repo.daily.return_value = report
    scope = AsyncMock()
    scope.__aenter__.return_value = scope
    scope.get.side_effect = lambda cls: {PgMusicReports: repo, TelegramNotifier: notifier}[cls]
    await _music_report_job(lambda: scope)
    notifier.notify_admins.assert_awaited_once_with(message)


async def test_wave_report_counts_unique_non_admins(session: AsyncSession):
    session.add_all(UserModel(telegram_id=i) for i in [1, 2, 99])
    await session.flush()
    for uid, days, kind in (
        (1, 7.5, EventKind.WAVE_OPEN), (2, 7.5, EventKind.WAVE_OPEN),
        (1, 0.5, EventKind.WAVE_OPEN), (1, 0.5, EventKind.WAVE_RADIO),
        (1, 0.5, EventKind.WAVE_SAVE), (1, 0.5, EventKind.WAVE_SAVE),
        (1, 0.5, EventKind.WAVE_REQUEST), (99, 0.5, EventKind.WAVE_BONUS),
    ):
        session.add(UserEventModel(user_id=uid, kind=kind.value, created_at=END - days * DAY))
    await session.flush()
    r = await PgMusicReports(session, config()).daily(END)
    assert r.wave_requests == r.wave_savers == r.radio == r.recommendations == 1
    assert (r.wave_returned, r.wave_cohort, r.wave_week, r.wave_prev) == (1, 2, 1, 2)
    assert r.bonuses == r.sent == 0
