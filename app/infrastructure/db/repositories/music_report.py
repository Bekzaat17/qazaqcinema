"""Сводка для администраторов. Считается в Postgres раз в сутки по журналу событий."""

from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import AppConfig
from app.domain.analytics.events import EventKind
from app.domain.analytics.music_report import MusicReport
from app.domain.catalog.daily import TZ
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
        # Получателей считаем отдельно в каждом окне, даже при выдаче плейлиста.
        recipients = func.count(func.distinct(Event.user_id))
        sent = (await self._session.execute(select(
            func.count().filter(ts >= since).label("tracks"),
            recipients.filter(ts >= since).label("recipients"),
            func.count().filter(ts < since).label("previous_tracks"),
            recipients.filter(ts < since).label("previous_recipients"),
        ).where(
            Event.kind == EventKind.TRACK_PLAY.value, ts >= yesterday, ts < until,
            Event.user_id.not_in(self._admins),
        ))).one()
        # Импорт с Mac увеличивает каталог, но не пользовательскую активность.
        catalog = (await self._session.execute(select(
            func.count().label("total"),
            func.count().filter(TrackModel.created_at >= since).label("added"),
            func.count().filter(
                TrackModel.created_at >= since, TrackModel.uploader_id > 0,
                TrackModel.uploader_id.not_in(self._admins),
            ).label("uploads"),
        ).where(TrackModel.is_hidden.is_(False), TrackModel.created_at < until))).one()
        # Срезы по пользователю за 14 дней, без списков треков в сообщении админу.
        wave_events = [e.value for e in EventKind if e.name.startswith("WAVE_")]

        def seen(kind: EventKind) -> ColumnElement[bool]:
            return func.bool_or((ts >= since) & (Event.kind == kind.value))
        waves = select(
            Event.user_id, func.bool_or(ts >= since).label("today"),
            seen(EventKind.WAVE_RADIO).label("radio"), seen(EventKind.WAVE_BONUS).label("bonus"),
            seen(EventKind.WAVE_SAVE).label("saved"),
            func.count().filter(ts >= since, Event.kind == EventKind.WAVE_REQUEST.value)
            .label("requests"),
            func.bool_or((ts >= since - 7 * day) & (ts < week)).label("cohort"),
            func.bool_or(ts >= week).label("week"), func.bool_or(ts < week).label("prev"),
        ).where(
            Event.kind.in_(wave_events), Event.user_id.not_in(self._admins),
            ts >= fortnight, ts < until,
        ).group_by(Event.user_id).subquery().c
        w = (await self._session.execute(select(
            func.count().filter(waves.today).label("audience"),
            func.count().filter(waves.radio).label("radio"),
            func.count().filter(waves.bonus).label("bonus"),
            func.count().filter(waves.saved).label("saved"),
            func.sum(waves.requests).label("requests"),
            func.count().filter(waves.cohort).label("cohort"),
            func.count().filter(waves.cohort, waves.today).label("returned"),
            func.count().filter(waves.week).label("week"),
            func.count().filter(waves.prev).label("prev"),
        ))).one()
        return MusicReport(
            recommendations=w.audience, radio=w.radio, bonuses=w.bonus, wave_savers=w.saved,
            wave_requests=int(w.requests or 0), wave_cohort=w.cohort, wave_returned=w.returned,
            wave_week=w.week, wave_prev=w.prev,
            until=until.astimezone(TZ),
            visitors=stats.visitors, opens=int(stats.opens),
            previous_visitors=stats.previous_visitors, previous_opens=int(stats.previous_opens),
            week=stats.week, previous_week=stats.previous_week, returning=stats.returning,
            recipients=sent.recipients, sent=sent.tracks,
            previous_recipients=sent.previous_recipients, previous_sent=sent.previous_tracks,
            uploads=catalog.uploads, added=catalog.added, catalog=catalog.total,
            history_days=(until - first).days if first else 0,
        )
