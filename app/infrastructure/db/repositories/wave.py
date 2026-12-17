"""Одна общая подборка и одна строка настроек на активного пользователя."""

from dataclasses import asdict
from datetime import datetime, timedelta

from pydantic import TypeAdapter
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.music import ALL_MIXES
from app.domain.analytics.events import EventKind
from app.domain.catalog.daily import TZ
from app.domain.music.wave import Taste, trending
from app.infrastructure.db.models import UserEventModel
from app.infrastructure.db.music_models import MusicDigestModel, MusicPreferencesModel, TrackModel
from app.infrastructure.db.repositories.music import PgTrackRepository

_TASTE = TypeAdapter(Taste)
_COUNTS = text("""
    SELECT t.id, count(DISTINCT e.user_id) FILTER (WHERE e.created_at >= :day),
           count(DISTINCT e.user_id) FILTER (WHERE e.created_at >= :week),
           count(DISTINCT e.user_id) FILTER (WHERE e.created_at < :week)
    FROM user_events e JOIN tracks t ON e.meta = t.id::text
    WHERE e.kind = 'track_play' AND NOT t.is_hidden
      AND e.created_at >= :start AND e.created_at < :finish
    GROUP BY t.id
""")
# Ограничиваем граф последними 500 публичными плейлистами и 20 песнями в каждом.
_PAIRS = text("""
    WITH songs AS MATERIALIZED (
      SELECT p.owner_id, p.id, s.track_id FROM
        (SELECT id, owner_id FROM playlists WHERE is_public AND track_count > 1
         ORDER BY id DESC LIMIT 500) p
      CROSS JOIN LATERAL (
        SELECT pt.track_id FROM playlist_tracks pt JOIN tracks t ON t.id = pt.track_id
        WHERE pt.playlist_id = p.id AND NOT t.is_hidden ORDER BY pt.position LIMIT 20
      ) s
    )
    SELECT a.track_id, b.track_id FROM songs a JOIN songs b ON a.id = b.id
    WHERE a.track_id <> b.track_id GROUP BY a.track_id, b.track_id
    HAVING count(DISTINCT a.owner_id) >= 2
    ORDER BY count(DISTINCT a.owner_id) DESC, a.track_id, b.track_id LIMIT 3000
""")
_SIGNALS = text("""
    SELECT id, max(weight) AS score FROM (
      (SELECT track_id AS id, 6 AS weight FROM user_tracks
       WHERE user_id=:uid AND added_at>=:since ORDER BY added_at DESC LIMIT 60)
      UNION ALL
      (SELECT pt.track_id, 5 FROM playlist_tracks pt JOIN playlists p ON p.id=pt.playlist_id
       WHERE p.owner_id=:uid AND pt.added_at>=:since ORDER BY pt.added_at DESC LIMIT 60)
      UNION ALL
      (SELECT meta::int, CASE WHEN created_at>=:week THEN 2 ELSE 1 END FROM user_events
       WHERE user_id=:uid AND kind='track_play' AND created_at>=:since
       AND meta ~ '^[0-9]{1,9}$' ORDER BY created_at DESC LIMIT 50)
    ) s GROUP BY id ORDER BY score DESC, id DESC LIMIT 100
""")


class PgWaveStore:
    def __init__(self, session: AsyncSession) -> None:
        self.db = session

    async def refresh(self, now: datetime) -> bool:
        if not await self.db.scalar(select(func.pg_try_advisory_xact_lock(-8172401))):
            return False
        day = now.astimezone(TZ).date()
        old = await self.db.get(MusicDigestModel, 1)
        if old and old.day >= day:
            await self.db.commit()
            return False
        await self.db.execute(text("SET LOCAL statement_timeout = '15s'"))
        await self.db.execute(text("SET LOCAL work_mem = '2MB'"))
        rows = await self.db.execute(_COUNTS, {
            "finish": now, "day": now - timedelta(days=1),
            "week": now - timedelta(days=7), "start": now - timedelta(days=14),
        })
        data = trending([(a, b, c, d) for a, b, c, d in rows])
        for left, right in await self.db.execute(_PAIRS):
            similar = data.setdefault(f"pair:{left}", [])
            if len(similar) < 5:
                similar.append(right)
        repo = PgTrackRepository(self.db)
        data["new"] = [t.id for t in await repo.list_recent(100) if t.id is not None]
        data["best"] = [t.id for t in await repo.list_popular(100) if t.id is not None]
        keys = sorted({k for mix in ALL_MIXES for k in mix.keys})
        catalog = await repo.by_keys(keys)
        for mix in ALL_MIXES:
            data[mix.key] = [i for k in mix.keys if k in catalog and (i := catalog[k].id)]
        await self.db.merge(MusicDigestModel(id=1, day=day, payload=data))
        await self.db.commit()
        return True

    async def visible(self, ids: list[int]) -> set[int]:
        stmt = select(TrackModel.id).where(TrackModel.id.in_(ids), TrackModel.is_hidden.is_(False))
        return set(await self.db.scalars(stmt))

    async def digest(self) -> dict[str, list[int]]:
        row = await self.db.get(MusicDigestModel, 1)
        return {k: v for k, v in row.payload.items() if isinstance(v, list)} if row else {}

    async def load(self, uid: int) -> Taste:
        await self.db.execute(insert(MusicPreferencesModel).values(
            user_id=uid, settings={},
        ).on_conflict_do_nothing())
        stmt = select(MusicPreferencesModel.settings).where(
            MusicPreferencesModel.user_id == uid,
        ).with_for_update()
        return _TASTE.validate_python((await self.db.execute(stmt)).scalar_one())

    async def signals(self, uid: int, since: datetime, now: datetime) -> dict[int, int]:
        rows = await self.db.execute(_SIGNALS, {
            "uid": uid, "since": since, "week": now - timedelta(days=7),
        })
        return {int(i): int(weight) for i, weight in rows}

    async def suggestions(self, artists: list[str]) -> list[int]:
        stmt = select(TrackModel.id).where(
            TrackModel.performer.in_(artists[:20]), TrackModel.is_hidden.is_(False),
        ).order_by(TrackModel.play_count.desc(), TrackModel.id.desc()).limit(80)
        return list(await self.db.scalars(stmt)) if artists else []

    async def stats(self, uid: int, since: datetime) -> list[tuple[str, int]]:
        rows = await self.db.execute(text("""
            SELECT t.performer, count(*) FROM user_events e JOIN tracks t ON e.meta=t.id::text
            WHERE e.user_id=:uid AND e.kind='track_play' AND e.created_at>=:since
              AND NOT t.is_hidden GROUP BY t.performer ORDER BY count(*) DESC, t.performer LIMIT 5
        """), {"uid": uid, "since": since})
        return [(name, count) for name, count in rows]

    async def save(
        self, uid: int, taste: Taste, event: EventKind | None, now: datetime, meta: str | None,
    ) -> None:
        row = await self.db.get(MusicPreferencesModel, uid)
        assert row is not None
        row.settings = asdict(taste)
        if event:
            self.db.add(UserEventModel(user_id=uid, kind=event.value, meta=meta, created_at=now))
        await self.db.commit()
