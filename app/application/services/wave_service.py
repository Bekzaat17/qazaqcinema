"""Персональная очередь. Песни отправляет только обычный обработчик /send."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.application.ports.music import TrackRepository
from app.application.ports.wave import WaveStore
from app.application.services.music_catalog_service import CollectionView
from app.domain.analytics.events import EventKind
from app.domain.catalog.daily import TZ
from app.domain.entities.user import User
from app.domain.music.collections import COLLECTIONS, Collection, CollectionKind, get_collection
from app.domain.music.search import fold
from app.domain.music.track import Track
from app.domain.music.wave import FILTERS, GENRES, MODES, Station, Taste, rank, remember

EXTRA = (
    Collection(CollectionKind.BEST, "Күн хиттері", "Соңғы 24 сағат", 30, "day_hits"),
    Collection(CollectionKind.BEST, "Танымал болып келе жатыр", "Апталық өсім", 30, "rising"),
)


@dataclass
class Wave:
    tracks: list[Track]
    reasons: list[str]
    station: Station
    saved: list[Station]
    stats: list[tuple[str, int]]
    expires_at: datetime | None


class WaveService:
    def __init__(self, store: WaveStore, tracks: TrackRepository) -> None:
        self.store = store
        self.tracks = tracks

    async def charts(self, mixes: tuple[Collection, ...], key: str = "") -> list[CollectionView]:
        digest = await self.store.digest()
        if not digest:
            return []
        choices = (*EXTRA, *(c for c in COLLECTIONS if c.kind != CollectionKind.CURATED), *mixes)
        groups = [(c, digest.get(c.key, [])[:c.size]) for c in choices if not key or key == c.key]
        # Обложке достаточно нескольких исполнителей, полный список нужен при открытии.
        ids = list(dict.fromkeys(i for _, group in groups for i in group))
        if not key:
            visible = await self.store.visible(ids)
            groups = [(c, [i for i in group if i in visible]) for c, group in groups]
            ids = list(dict.fromkeys(i for _, group in groups for i in group[:6]))
        found = {t.id: t for t in await self.tracks.list_by_ids(ids)}
        return [
            CollectionView(c, [found[i] for i in group if i in found], None if key else len(group))
            for c, group in groups if any(i in found for i in group)
        ]

    async def _fill(self, uid: int, taste: Taste, now: datetime) -> None:
        since = now - timedelta(days=30)
        if taste.reset_at:
            since = max(since, datetime.fromisoformat(taste.reset_at))
        signals = await self.store.signals(uid, since, now)
        signals.update(dict.fromkeys(taste.likes, 9))
        signals.update(dict.fromkeys(taste.station.seeds, 15))
        signals.update(dict.fromkeys(taste.less, -5))
        refs = await self.tracks.list_by_ids(sorted(signals, key=signals.__getitem__, reverse=True))
        digest = await self.store.digest()
        popular = digest.get("best", [])
        if not popular:
            popular = [t.id for t in await self.tracks.list_popular(80) if t.id is not None]
        related = {i for tid, weight in signals.items() if weight > 0
                   for i in digest.get(f"pair:{tid}", [])}
        if taste.station.genre:
            genre = get_collection(taste.station.genre)
            if genre is None:
                raise ValueError("unknown genre")
            ids = digest.get(genre.key)
            if not ids:
                ids = [t.id for t in (await self.tracks.by_keys(genre.keys)).values()
                       if t.id is not None]
        else:
            artists = [t.performer for t in refs if t.id and signals[t.id] > 0]
            similar = await self.store.suggestions(list(dict.fromkeys(artists)))
            latest = digest.get("new", [])
            if not latest:
                latest = [t.id for t in await self.tracks.list_recent(80) if t.id is not None]
            ids = [*popular, *latest, *digest.get("rising", []), *similar, *sorted(related)[:80]]
            if taste.station.mode == "familiar":
                ids.extend(signals)
        pool = await self.tracks.list_by_ids(list(dict.fromkeys(ids)))
        # Наполняем профиль исполнителей даже при фильтре, который исключает исходный трек.
        day = now.astimezone(TZ).date()
        taste.queue, taste.reasons = rank(
            pool, taste, signals, related, day, uid, set(popular), refs,
        )
        taste.day = day.isoformat()

    async def wave(
        self, user: User, now: datetime, action: str, station: Station | None = None,
        track_id: int | None = None, slot: int = 0,
    ) -> Wave:
        uid = user.telegram_id
        active = user.has_active_access(now)
        if station and (station.mode not in MODES or station.genre not in FILTERS | GENRES | {""}):
            raise ValueError("invalid_station")
        bonus = action in {"save", "restore", "stats", "daily"} or bool(station and station.premium)
        if bonus and not active:
            raise PermissionError
        taste = await self.store.load(uid)
        if taste.station.premium and not active:
            # Сохранённые пресеты остаются, выдачу от предыдущей подписки не возвращаем.
            taste.paused = taste.station
            taste.station = Station()
            taste.queue.clear()
        elif active and taste.paused:
            taste.station, taste.paused = taste.paused, None
            taste.queue.clear()
        event = None
        stats: list[tuple[str, int]] = []
        if action == "reset":
            taste = Taste(reset_at=now.isoformat())
        elif action == "configure" and station:
            taste.station = station
            taste.recent.clear()
            taste.queue.clear()
            event = EventKind.WAVE_RADIO
        elif action == "save":
            taste.saved = [taste.station, *(s for s in taste.saved if s != taste.station)][:5]
        elif action == "restore":
            if not 0 <= slot < len(taste.saved):
                raise ValueError("missing_station")
            taste.station = taste.saved[slot]
            taste.recent.clear()
            taste.queue.clear()
        elif action == "stats":
            stats = await self.store.stats(uid, now - timedelta(days=30))
        elif action == "daily":
            taste.station = Station(daily=True)
            taste.queue.clear()
        elif action in {"more", "less", "hide", "block", "next", "request", "favorite"}:
            if track_id is None or track_id not in taste.queue:
                raise ValueError("stale_queue")
            if action == "next":
                pos = taste.queue.index(track_id)
                taste.queue.pop(pos)
                taste.reasons.pop(pos)
                taste.recent = remember(taste.recent, track_id, 40)
                taste.turn += 1
                event = EventKind.WAVE_RADIO
            elif action in {"request", "favorite"}:
                event = EventKind.WAVE_REQUEST if action == "request" else EventKind.WAVE_SAVE
            else:
                if action == "block":
                    row = await self.tracks.get(track_id)
                    if row:
                        taste.blocked = list(dict.fromkeys([fold(row.performer), *taste.blocked]))
                elif action == "hide":
                    if track_id not in taste.hidden:
                        taste.hidden.append(track_id)
                else:
                    taste.likes = [i for i in taste.likes if i != track_id]
                    taste.less = [i for i in taste.less if i != track_id]
                    if action == "more":
                        taste.likes = remember(taste.likes, track_id)
                    else:
                        taste.less = remember(taste.less, track_id)
                taste.recent = remember(taste.recent, track_id, 40)
                taste.queue.clear()
        elif action == "open":
            event = EventKind.WAVE_OPEN
        elif action == "radio":
            event = EventKind.WAVE_RADIO
        elif action == "again":
            taste.recent.clear()
            taste.turn += 1
            taste.queue.clear()
        else:
            raise ValueError("invalid_action")
        if bonus:
            event = EventKind.WAVE_BONUS
        if taste.day != now.astimezone(TZ).date().isoformat() or not taste.queue:
            await self._fill(uid, taste, now)
        tracks = await self.tracks.list_by_ids(taste.queue)
        reasons = dict(zip(taste.queue, taste.reasons, strict=True))
        taste.queue = [t.id for t in tracks if t.id is not None]
        taste.reasons = [reasons[i] for i in taste.queue]
        await self.store.save(uid, taste, event, now, str(track_id) if track_id else None)
        return Wave(tracks, taste.reasons, taste.station, taste.saved if active else [],
                    stats, user.expires_at if active else None)
