"""Общий каталог музыки: приём треков от слушателей, витрина, поиск, запросы.

Каталог растёт сам: любой, кто прислал или переслал боту аудио, добавляет его для
всех. Модерации до публикации нет — по решению продукта; жалобу или требование
правообладателя админ закрывает `/trackhide <id>`, и скрытый трек не возвращается
повторной пересылкой.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from app.application.ports.music import (
    LibraryRepository,
    MusicArchive,
    MusicRequest,
    MusicRequestRepository,
    PlaylistRepository,
    RequestNotifier,
    TrackRepository,
    TrackStats,
)
from app.application.ports.repositories import UserEventRepository
from app.domain.analytics.events import EventKind
from app.domain.music.collections import COLLECTIONS, MIXES, Collection, CollectionKind
from app.domain.music.playlist import Playlist
from app.domain.music.search import fold, request_keys
from app.domain.music.seo import canonical_artists
from app.domain.music.track import (
    SYSTEM_UPLOADER,
    AudioUpload,
    Track,
    is_music,
    parse_name,
    search_key,
    track_key,
    track_name,
)
from app.domain.seo.pagination import PageSlice, page_offset

logger = logging.getLogger(__name__)

SHELF_SIZE = 20
REQUESTS_SHOWN = 20
PAGE_MAX = 50
REQUEST_MIN_LEN = 2
# Потолок писем «сіз сұраған ән қосылды» на один трек: приём идёт в обработчике
# сообщения, и сотня отправок подряд задержала бы ответ загрузившему.
NOTIFY_MAX = 50
REQUEST_MAX_LEN = 128


class IngestOutcome(StrEnum):
    ADDED = "added"          # новый трек в общем каталоге
    EXISTING = "existing"    # такой файл уже есть — просто лёг в коллекцию приславшего
    HIDDEN = "hidden"        # файл убран админом — обратно не принимаем
    NOT_MUSIC = "not_music"  # слишком короткий: звонок, звук, обрывок


class RenameOutcome(StrEnum):
    RENAMED = "renamed"
    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    CONFLICT = "conflict"
    BAD_FORMAT = "bad_format"  # нет «Орындаушы — Атауы»


@dataclass(frozen=True, slots=True)
class IngestResult:
    outcome: IngestOutcome
    track: Track | None = None


@dataclass(frozen=True, slots=True)
class CollectionView:
    collection: Collection
    tracks: list[Track]
    total: int | None = None


# Окно «хитов недели» — скользящие 7 суток: подборка не пустеет в понедельник утром.
_HITS_WINDOW = timedelta(days=7)


@dataclass(frozen=True, slots=True)
class TrackDetails:
    track: Track
    stats: TrackStats
    by_artist: list[Track]
    similar: list[Track]
    playlists: list[Playlist]


@dataclass(frozen=True, slots=True)
class ArtistPage:
    name: str
    tracks: list[Track]


# Сколько показывать на странице трека в каждом блоке.
DETAIL_SHELF = 10
ARTIST_PAGE_MAX = 200


@dataclass(frozen=True, slots=True)
class MusicHome:
    recent: list[Track]
    popular: list[Track]
    requests: list[MusicRequest]


class MusicCatalogService:
    def __init__(
        self,
        tracks: TrackRepository,
        library: LibraryRepository,
        requests: MusicRequestRepository,
        archive: MusicArchive,
        events: UserEventRepository,
        playlists: PlaylistRepository,
        notifier: RequestNotifier,
    ) -> None:
        self._playlists = playlists
        self._notifier = notifier
        self._tracks = tracks
        self._library = library
        self._requests = requests
        self._archive = archive
        self._events = events

    async def ingest(
        self, upload: AudioUpload, uploader_id: int, now: datetime,
        *, archive_id: int | None = None,
    ) -> IngestResult:
        if not is_music(upload):
            return IngestResult(IngestOutcome.NOT_MUSIC)
        existing = await self._tracks.by_unique_id(upload.file_unique_id)
        if existing is not None:
            if existing.is_hidden or existing.id is None:
                return IngestResult(IngestOutcome.HIDDEN)
            if uploader_id != SYSTEM_UPLOADER:
                await self._library.add(uploader_id, existing.id, now)
            await self.close_requests(existing, now)
            return IngestResult(IngestOutcome.EXISTING, existing)

        name = track_name(upload)
        # Та же песня другим файлом (другой канал, другой битрейт) — не плодим дубль в
        # поиске: человек получает уже существующий трек к себе.
        duplicate = await self._tracks.find_duplicate(
            track_key(name.performer, name.title), upload.duration_sec
        )
        if duplicate is not None and duplicate.id is not None:
            if uploader_id != SYSTEM_UPLOADER:
                await self._library.add(uploader_id, duplicate.id, now)
            await self.close_requests(duplicate, now)
            return IngestResult(IngestOutcome.EXISTING, duplicate)
        if archive_id is None:
            archive_id = await self._archive.store(
                upload.file_id, f"{name.performer} — {name.title}\n#u{uploader_id}"
            )
        track = await self._tracks.add(Track(
            title=name.title,
            performer=name.performer,
            duration_sec=upload.duration_sec,
            telegram_file_id=upload.file_id,
            file_unique_id=upload.file_unique_id,
            uploader_id=uploader_id,
            file_size=upload.file_size,
            mime_type=upload.mime_type,
            archive_message_id=archive_id,
            needs_retag=upload.needs_retag or (
                (upload.performer, upload.title) != (name.performer, name.title)
            ),
        ))
        if track.id is None or track.is_hidden:
            return IngestResult(IngestOutcome.HIDDEN)
        if uploader_id == SYSTEM_UPLOADER:
            await self.close_requests(track, now)
            added = track.archive_message_id == archive_id
            return IngestResult(IngestOutcome.ADDED if added else IngestOutcome.EXISTING, track)
        await self._library.add(uploader_id, track.id, now)
        if track.uploader_id == SYSTEM_UPLOADER:
            # Ночная копия успела зарегистрироваться за время пересылки пользователя.
            await self.close_requests(track, now)
            return IngestResult(IngestOutcome.EXISTING, track)
        await self._events.add(uploader_id, EventKind.TRACK_UPLOAD, str(track.id))
        voters = await self.close_requests(track, now)
        # Ждавшим песню — личное письмо: человек возвращается сам, а загрузивший помог
        # кому-то конкретному. Себе не пишем: он и так знает, что прислал.
        for voter in [v for v in voters if v != uploader_id][:NOTIFY_MAX]:
            await self._notifier.request_fulfilled(voter, track)
        return IngestResult(IngestOutcome.ADDED, track)

    async def close_requests(self, track: Track, now: datetime) -> list[int]:
        if track.is_hidden or track.id is None:
            return []
        return await self._requests.fulfil(sorted(request_keys(track.performer, track.title)), now)

    async def uploaded_by(self, user_id: int) -> int:
        return await self._tracks.count_uploaded(user_id)

    async def home(self) -> MusicHome:
        return MusicHome(
            recent=await self._tracks.list_recent(SHELF_SIZE),
            popular=await self._tracks.list_popular(SHELF_SIZE),
            requests=await self._requests.list_open(REQUESTS_SHOWN),
        )

    async def mixes(self, mixes: tuple[Collection, ...]) -> list[CollectionView]:
        keys = sorted({key for mix in mixes for key in mix.keys})
        found = await self._tracks.by_keys(keys)
        return [
            CollectionView(mix, [found[key] for key in mix.keys if key in found])
            for mix in mixes
        ]

    async def collection(self, collection: Collection, now: datetime) -> CollectionView:
        if collection.kind is CollectionKind.CURATED:
            return (await self.mixes((collection,)))[0]
        if collection.kind is CollectionKind.WEEK_HITS:
            tracks = await self._tracks.top_tracks(now - _HITS_WINDOW, now, collection.size)
        elif collection.kind is CollectionKind.NEW:
            tracks = await self._tracks.list_recent(collection.size)
        else:
            tracks = await self._tracks.list_popular(collection.size)
        return CollectionView(collection, tracks)

    async def collections(
        self, now: datetime, mixes: tuple[Collection, ...] = MIXES,
    ) -> list[CollectionView]:
        """Все готовые подборки; пустые не показываем — «плейлист из нуля песен» как поломка."""
        views = await self.mixes(mixes)
        for collection in COLLECTIONS:
            if collection.kind is not CollectionKind.CURATED:
                views.append(await self.collection(collection, now))
        return [view for view in views if view.tracks]

    async def details(self, track_id: int) -> TrackDetails | None:
        """Страница трека: цифры, другие песни исполнителя, похожие и плейлисты с ним.

        «Ұқсас» добирается популярными, если совместных плейлистов ещё мало: пустой
        блок на новом треке выглядел бы как поломка, а популярное — честная подсказка.
        """
        track = await self._tracks.get(track_id)
        if track is None or track.id is None:
            return None
        artist = [
            t for t in await self._tracks.by_performer(fold(track.performer), DETAIL_SHELF + 1)
            if t.id != track.id
        ][:DETAIL_SHELF]
        seen = {track.id, *(t.id for t in artist)}
        co_listened = await self._tracks.co_listened(track.id, DETAIL_SHELF)
        similar = [t for t in co_listened if t.id not in seen]
        if len(similar) < DETAIL_SHELF:
            seen.update(t.id for t in similar)
            similar += [
                t for t in await self._tracks.list_popular(DETAIL_SHELF * 2) if t.id not in seen
            ][: DETAIL_SHELF - len(similar)]
        return TrackDetails(
            track=track,
            stats=await self._tracks.stats(track.id),
            by_artist=artist,
            similar=similar,
            playlists=await self._playlists.public_with_track(track.id, DETAIL_SHELF),
        )

    async def artist(self, performer_key: str) -> ArtistPage | None:
        tracks = await self._tracks.by_performer(performer_key, ARTIST_PAGE_MAX)
        if not tracks:
            return None
        return ArtistPage(tracks[0].performer, tracks)

    async def performers(self, limit: int) -> list[tuple[str, int]]:
        return canonical_artists(await self._tracks.performers(None))[:limit]

    async def songs_page(self, page: int, size: int) -> PageSlice[Track]:
        """Страница SEO-каталога песен. Порядок — свежие выше и по id: он не «плывёт»,
        поэтому трек не перескакивает между `?page=2` и `?page=3` между обходами."""
        items = await self._tracks.list_recent(size, page_offset(page, size))
        return PageSlice(items, await self._tracks.count_visible())

    async def performers_page(self, page: int, size: int) -> PageSlice[tuple[str, int]]:
        # Делим после объединения, иначе варианты имени попадут на разные страницы.
        artists = canonical_artists(await self._tracks.performers(None))
        offset = page_offset(page, size)
        return PageSlice(artists[offset : offset + size], len(artists))

    async def all_tracks(self) -> list[Track]:
        """Весь видимый каталог — только для sitemap."""
        return await self._tracks.list_all()

    async def get(self, track_id: int) -> Track | None:
        return await self._tracks.get(track_id)

    async def browse(self, popular: bool, limit: int, offset: int) -> list[Track]:
        limit = min(max(limit, 1), PAGE_MAX)
        offset = max(offset, 0)
        if popular:
            return await self._tracks.list_popular(limit, offset)
        return await self._tracks.list_recent(limit, offset)

    async def search(self, query: str, limit: int, offset: int) -> list[Track]:
        """«каират нуртас», «Qairat», «ауру кайрат» — всё сводится к одному ключу."""
        key = fold(query[:REQUEST_MAX_LEN])
        if not key:
            return []
        return await self._tracks.search(key, min(max(limit, 1), PAGE_MAX), max(offset, 0))

    async def rename(
        self, track_id: int, user_id: int, is_admin: bool, raw: str
    ) -> RenameOutcome:
        """Исправить «Орындаушы — Атауы»: может тот, кто прислал трек, и админ."""
        track = await self._tracks.get(track_id)
        if track is None or track.id is None:
            return RenameOutcome.NOT_FOUND
        if track.uploader_id != user_id and not is_admin:
            return RenameOutcome.FORBIDDEN
        name = parse_name(raw)
        if name is None:
            return RenameOutcome.BAD_FORMAT
        # The label is shared by everyone, but Telegram still serves the original audio.
        # Owners can tidy spelling, case and punctuation, never swap in another song.
        if not is_admin and (
            search_key(name.performer) != search_key(track.performer)
            or search_key(name.title) != search_key(track.title)
            or not search_key(name.title) or not search_key(name.performer)
        ):
            return RenameOutcome.CONFLICT
        await self._tracks.rename(track.id, name.title, name.performer)
        await self._requests.fulfil(
            sorted(request_keys(name.performer, name.title)), datetime.now(UTC)
        )
        logger.info("Music edit track=%d actor=%d admin=%s", track.id, user_id, is_admin)
        return RenameOutcome.RENAMED

    async def request(self, user_id: int, query: str, now: datetime) -> int | None:
        """None — некорректный запрос, 0 — уже есть в каталоге, иначе число голосов."""
        text = " ".join(query.split())
        key = search_key(text)
        if not (REQUEST_MIN_LEN <= len(key) <= REQUEST_MAX_LEN):
            return None
        for track in await self._tracks.search(key, PAGE_MAX):
            if not track.is_hidden and key in request_keys(track.performer, track.title):
                await self.close_requests(track, now)
                return 0
        return await self._requests.vote(user_id, key, text[:REQUEST_MAX_LEN], now)

    async def hide(self, track_id: int) -> bool:
        return await self._tracks.hide(track_id)
