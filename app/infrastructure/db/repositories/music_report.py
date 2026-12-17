"""Сводка для администраторов. Считается в Postgres раз в сутки по журналу событий."""

from datetime import datetime, timedelta

from sqlalchemy import String, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import AppConfig
from app.domain.analytics.events import EventKind
from app.domain.analytics.music_report import MusicReport
from app.domain.catalog.daily import TZ
from app.domain.music.chart import ChartEntry
from app.infrastructure.db.models import UserEventModel as Event
from app.infrastructure.db.music_models import TrackModel


class PgMusicReports:
    def __init__(self, session: AsyncSession, config: AppConfig) -> None:
        self._session = session
        self._admins = config.bot.admin_user_ids

    async def daily(self, until: datetime) -> MusicReport:
        day = timedelta(days=1)
        since = until - day
        yesterday = since - day
        week = until - 7 * day
        fortnight = until - 14 * day
        ts = Event.created_at
        opened = (
            Event.kind == EventKind.MUSIC_OPEN.value,
            Event.user_id.not_in(self._admins),
            ts < until,
        )
        # До первого отдельного события входы в музыку неотличимы от входов в кино.
        first = await self._session.scalar(select(func.min(ts)).where(*opened))
        visitors = (
            select(
                Event.user_id,
                func.count().filter(ts >= since).label("today"),
                func.count().filter(ts >= yesterday, ts < since).label("yesterday"),
                func.count().filter(ts >= week).label("week"),
                func.count().filter(ts < week).label("previous_week"),
                func.count().filter(ts >= since - 7 * day, ts < since).label("earlier"),
            )
            .where(*opened, ts >= fortnight)
            .group_by(Event.user_id)
            .subquery()
        )
        v = visitors.c
        stats = (await self._session.execute(select(
            func.count().filter(v.today > 0).label("visitors"),
            func.coalesce(func.sum(v.today), 0).label("opens"),
            func.count().filter(v.yesterday > 0).label("previous_visitors"),
            func.coalesce(func.sum(v.yesterday), 0).label("previous_opens"),
            func.count().filter(v.week > 0).label("week"),
            func.count().filter(v.previous_week > 0).label("previous_week"),
            func.count().filter(v.today > 0, v.earlier > 0).label("returning"),
        ))).one()
        delivered = (
            Event.kind == EventKind.TRACK_PLAY.value, ts >= since, ts < until,
            Event.user_id.not_in(self._admins),
        )
        recipients = func.count(func.distinct(Event.user_id))
        sent = (await self._session.execute(select(
            func.count().label("tracks"), recipients.label("recipients"),
        ).where(*delivered))).one()
        # meta бывает строкой (например, источник открытия). Не приводим её к int.
        top = await self._session.execute(
            select(TrackModel.title, TrackModel.performer, recipients)
            .join(Event, Event.meta == TrackModel.id.cast(String))
            .where(*delivered, TrackModel.is_hidden.is_(False))
            .group_by(TrackModel.id)
            .order_by(recipients.desc(), func.count().desc(), TrackModel.id.desc())
            .limit(3)
        )
        # Импорт с Mac увеличивает каталог, но не пользовательскую активность.
        catalog = (await self._session.execute(select(
            func.count().label("total"),
            func.count().filter(TrackModel.created_at >= since).label("added"),
            func.count().filter(
                TrackModel.created_at >= since, TrackModel.uploader_id.not_in(self._admins),
            ).label("uploads"),
        ).where(TrackModel.is_hidden.is_(False), TrackModel.created_at < until))).one()
        return MusicReport(
            until=until.astimezone(TZ),
            visitors=stats.visitors, opens=int(stats.opens),
            previous_visitors=stats.previous_visitors, previous_opens=int(stats.previous_opens),
            week=stats.week, previous_week=stats.previous_week, returning=stats.returning,
            recipients=sent.recipients, sent=sent.tracks,
            uploads=catalog.uploads, added=catalog.added, catalog=catalog.total,
            history_days=(until - first).days if first else 0,
            top=tuple(ChartEntry(title, artist, n) for title, artist, n in top),
        )
