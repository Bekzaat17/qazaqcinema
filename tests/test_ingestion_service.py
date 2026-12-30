"""Юнит-тест MovieIngestionService на фейковых портах (без БД и aiogram)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from app.application.ports.images import POSTER, POSTER_THUMB, ImageSpec
from app.application.services.ingestion_service import MovieIngestionService
from app.application.services.poster_service import PosterService
from app.application.services.seo_service import SeoBuilder
from app.domain.catalog.notifications import NotificationMode
from app.domain.entities.movie import Movie
from app.domain.entities.season import Season


class _FakeMovies:
    def __init__(self) -> None:
        self.added: list[Movie] = []

    async def add(self, movie: Movie) -> Movie:
        movie.id = len(self.added) + 1
        self.added.append(movie)
        return movie

    async def list_by_season(self, season_id: int) -> list[Movie]:
        return [m for m in self.added if m.season_id == season_id]


class _FakeSeasons:
    def __init__(self, seasons: list[Season] | None = None) -> None:
        self._seasons = {s.id: s for s in (seasons or [])}

    async def get(self, season_id: int) -> Season | None:
        return self._seasons.get(season_id)


class _FakePosters:
    def __init__(self) -> None:
        self.saved: list[bytes] = []
        self.thumbs: list[bytes] = []

    async def save(self, data: bytes, *, thumb: bytes) -> str:
        self.saved.append(data)
        self.thumbs.append(thumb)
        return f"/posters/fake{len(self.saved)}.jpg"


class _FakeImages:
    def __init__(self) -> None:
        self.calls: list[tuple[bytes, ImageSpec]] = []

    async def normalize(self, data: bytes, spec: ImageSpec) -> bytes:
        self.calls.append((data, spec))
        return data  # в тесте пиксели не трогаем — важен факт вызова и spec


class _FakeNotifier:
    def __init__(self) -> None:
        self.messages: list[str] = []

    async def notify_admins(self, text: str) -> None:
        self.messages.append(text)


class _FakeCache:
    def __init__(self) -> None:
        self.invalidated = 0

    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, payload: str, ttl: int) -> None:
        pass

    async def invalidate(self) -> None:
        self.invalidated += 1


_NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
_SEO = SeoBuilder("https://qazaqcinema.kz", "qazaqcinema_bot")


class _FakeSearchPing:
    def __init__(self, *, broken: bool = False) -> None:
        self.urls: list[str] = []
        self._broken = broken

    async def submit(self, urls: Sequence[str]) -> bool:
        if self._broken:
            raise RuntimeError("search ping is down")
        self.urls.extend(urls)
        return True


class _FakeBroadcast:
    def __init__(self) -> None:
        self.notified: list[Movie] = []
        self.excluded: list[set[int]] = []

    async def notify_new_movie(self, movie: Movie, exclude: object = ()) -> int:
        self.notified.append(movie)
        self.excluded.append(set(exclude))  # type: ignore[call-overload]
        return 0


class _FakeReengagement:
    """Фейк «сообщим, когда появится»: кто искал — задаётся в тесте."""

    def __init__(self, wishers: set[int] | None = None) -> None:
        self.wishers = wishers or set()
        self.movies: list[Movie] = []

    async def notify_wishers(self, movie: Movie, now: datetime) -> set[int]:
        self.movies.append(movie)
        return self.wishers


class _FakeChannel:
    """Фейк `ChannelService`: помнит, что ушло в публичный канал."""

    def __init__(self, published: bool = True) -> None:
        self.posted: list[Movie] = []
        self._published = published

    async def publish_new_movie(self, movie: Movie) -> bool:
        self.posted.append(movie)
        return self._published


async def test_ingest_saves_poster_persists_and_notifies() -> None:
    movies = _FakeMovies()
    posters = _FakePosters()
    images = _FakeImages()
    notifier = _FakeNotifier()
    cache = _FakeCache()
    broadcast = _FakeBroadcast()
    channel = _FakeChannel()
    service = MovieIngestionService(
        movies, _FakeSeasons(), notifier, PosterService(images, posters), cache,
        broadcast, channel, _FakeReengagement(), _SEO, _FakeSearchPing(),
    )

    movie = await service.ingest(
        now=_NOW,
        title_kk="Арыстан Патша",
        title_ru="Король Лев",
        title_original="The Lion King",
        categories=["disney"],
        description="сипаттама",
        long_description="сайтқа ұзақ мәтін",
        year=1994,
        rating=8.5,
        notify=True,
        video_file_id="archive-file-id",
        poster_bytes=b"image-bytes",
    )

    assert movie.id == 1
    assert movie.telegram_file_id == "archive-file-id"
    assert movie.hero_image_url is None                # без баннера hero пуст
    assert posters.saved == [b"image-bytes"]           # только постер
    assert posters.thumbs == [b"image-bytes"]          # и его мелкая копия — вместе с ним
    # Обе копии режутся из ОРИГИНАЛА, а не мелкая из крупной (иначе двойное сжатие).
    assert images.calls == [(b"image-bytes", POSTER), (b"image-bytes", POSTER_THUMB)]
    assert movies.added[0].title_ru == "Король Лев"
    assert any("Арыстан Патша" in message for message in notifier.messages)
    assert cache.invalidated == 1                       # кэш главной сброшен → новинка видна
    assert broadcast.notified == [movie]                # админ выбрал «хабарла» → рассылка
    assert movie.long_description == "сайтқа ұзақ мәтін"
    assert channel.posted == [movie]                    # и афиша ушла в публичный канал


async def test_ingest_stores_exactly_one_image() -> None:
    """У фильма ровно одна картинка — постер (решение 2026-08-19).

    Широкий баннер больше не запрашивается: hero главной делает широкую поверхность из
    этого же постера, а вторая картинка к каждому из сотен фильмов — работа, которая
    ничего не добавляла.
    """
    movies, posters, images = _FakeMovies(), _FakePosters(), _FakeImages()
    service = MovieIngestionService(
        movies, _FakeSeasons(), _FakeNotifier(), PosterService(images, posters), _FakeCache(),
        _FakeBroadcast(), _FakeChannel(), _FakeReengagement(), _SEO, _FakeSearchPing(),
    )

    movie = await service.ingest(
        now=_NOW,
        title_kk="Наруто",
        title_ru=None,
        title_original="Naruto",
        categories=["anime"],
        description="сипаттама",
        year=2002,
        rating=8.3,
        notify=True,
        video_file_id="vid",
        poster_bytes=b"poster",
    )

    assert movie.hero_image_url is None            # баннера нет и взяться неоткуда
    assert posters.saved == [b"poster"]            # в хранилище ушла одна картинка…
    assert posters.thumbs == [b"poster"]           # …в двух размерах
    assert images.calls == [(b"poster", POSTER), (b"poster", POSTER_THUMB)]


async def test_ingest_without_notify_keeps_the_queue_silent_but_posts_to_channel() -> None:
    """Админ выбрал «🔕 Жоқ» → рассылки в личку нет, а пост в канале ЕСТЬ.

    Ради этого шаг и заведён: каталог заливают пачками, и безусловная рассылка давала
    десятки пушей за вечер каждому подписчику — прямой путь в блокировку бота. Канал
    к этому выбору не относится: там витрина, и лента обязана повторять каталог.
    """
    movies, broadcast, cache = _FakeMovies(), _FakeBroadcast(), _FakeCache()
    channel = _FakeChannel()
    service = MovieIngestionService(
        movies, _FakeSeasons(), _FakeNotifier(),
        PosterService(_FakeImages(), _FakePosters()), cache, broadcast, channel,
        _FakeReengagement(), _SEO, _FakeSearchPing(),
    )

    movie = await service.ingest(
        now=_NOW,
        title_kk="Тыныш фильм",
        title_ru=None,
        title_original=None,
        categories=["anime"],
        description="сипаттама",
        year=None,
        rating=None,
        notify=False,
        video_file_id="vid",
        poster_bytes=b"poster",
    )

    assert movie.id == 1              # фильм в каталоге
    assert cache.invalidated == 1     # и виден сразу (кэш сброшен)
    assert broadcast.notified == []   # в личку никого не разбудили
    assert channel.posted == [movie]  # а в канале пост есть — тумблер его не касается


async def test_ingest_episode_of_existing_season_reuses_its_fields() -> None:
    """Серия УЖЕ СУЩЕСТВУЮЩЕГО сезона: постер/категории/описание
    берутся с сезона (визард их не спрашивал), номер серии — следующий по счёту, название
    авто-генерируется «<сезон> — N-бөлім»; постер повторно не нормализуется/не сохраняется.
    """
    season = Season(
        id=9,
        series_id=1,
        season_number=2,
        poster_url="/posters/season2.jpg",
        title_kk="Көліктер",
        description="Мультсериал туралы сипаттама",
        categories=["disney", "adventure"],
    )
    movies, posters, images = _FakeMovies(), _FakePosters(), _FakeImages()
    seasons = _FakeSeasons([season])
    service = MovieIngestionService(
        movies, seasons, _FakeNotifier(), PosterService(images, posters), _FakeCache(),
        _FakeBroadcast(), _FakeChannel(), _FakeReengagement(), _SEO, _FakeSearchPing(),
    )

    first = await service.ingest(
        now=_NOW,
        year=None, rating=None, notify=False, video_file_id="ep1", season_id=9
    )
    second = await service.ingest(
        now=_NOW,
        year=None, rating=None, notify=False, video_file_id="ep2", season_id=9
    )

    assert first.title_kk == "Көліктер — 1-бөлім"
    assert second.title_kk == "Көліктер — 2-бөлім"   # счёт продолжается по существующим сериям
    assert first.episode_number == 1
    assert second.episode_number == 2
    assert first.categories == ["disney", "adventure"]
    assert first.description == "Мультсериал туралы сипаттама"
    assert first.poster_url == "/posters/season2.jpg"
    assert posters.saved == []       # постер сезона уже сохранён — повторно не грузим
    assert images.calls == []        # и не нормализуем заново


async def test_explicit_notification_mode_controls_all_announcements() -> None:
    """Явный выбор имеет приоритет над старым флагом; «нигде» глушит всё."""
    for mode in NotificationMode:
        movies, notifier, cache = _FakeMovies(), _FakeNotifier(), _FakeCache()
        broadcast, channel, posters = _FakeBroadcast(), _FakeChannel(), _FakePosters()
        service = MovieIngestionService(
            movies, _FakeSeasons(), notifier, PosterService(_FakeImages(), posters),
            cache, broadcast, channel, _FakeReengagement(), _SEO, _FakeSearchPing(),
        )
        movie = await service.ingest(
            now=_NOW,
            title_kk="Тыныш фильм", categories=["anime"], description="сипаттама",
            year=None, rating=None, notify=mode is not NotificationMode.ALL,
            notification_mode=mode, video_file_id="vid", poster_bytes=b"poster",
        )
        assert movies.added == [movie]
        assert posters.saved == [b"poster"]
        assert cache.invalidated == 1
        assert broadcast.notified == ([movie] if mode is NotificationMode.ALL else [])
        assert channel.posted == ([] if mode is NotificationMode.NONE else [movie])
        assert bool(notifier.messages) is (mode is not NotificationMode.NONE)


async def test_silent_episode_is_saved_without_any_announcements() -> None:
    season = Season(
        id=9, series_id=1, season_number=2, poster_url="/posters/season2.jpg",
        title_kk="Көліктер", description="сипаттама", categories=["disney"],
    )
    movies, notifier, cache = _FakeMovies(), _FakeNotifier(), _FakeCache()
    broadcast, channel = _FakeBroadcast(), _FakeChannel()
    service = MovieIngestionService(
        movies, _FakeSeasons([season]), notifier, PosterService(_FakeImages(), _FakePosters()),
        cache, broadcast, channel, _FakeReengagement(), _SEO, _FakeSearchPing(),
    )
    movie = await service.ingest(
        now=_NOW,
        year=None, rating=None, notify=False, notification_mode=NotificationMode.NONE,
        video_file_id="ep1", season_id=9,
    )
    assert movies.added == [movie]
    assert movie.title_kk == "Көліктер — 1-бөлім"
    assert cache.invalidated == 1
    assert notifier.messages == []
    assert broadcast.notified == []
    assert channel.posted == []


async def test_ingest_writes_to_wishers_and_skips_them_in_broadcast() -> None:
    """Искавшие фильм получают личное письмо и не получают общее — второе было бы дублем."""
    broadcast, reengagement = _FakeBroadcast(), _FakeReengagement({5, 6})
    service = MovieIngestionService(
        _FakeMovies(), _FakeSeasons(), _FakeNotifier(),
        PosterService(_FakeImages(), _FakePosters()), _FakeCache(), broadcast, _FakeChannel(),
        reengagement, _SEO, _FakeSearchPing(),
    )

    movie = await service.ingest(
        now=_NOW, title_kk="Гринч", categories=["kids"], description="d", year=None,
        rating=None, notify=True, video_file_id="v", poster_bytes=b"p",
    )

    assert reengagement.movies == [movie]
    assert broadcast.excluded == [{5, 6}]


async def test_every_new_movie_is_sent_to_search_engines_even_without_announcements() -> None:
    """Режим «нигде» глушит объявления людям, но страница фильма всё равно публична."""
    for mode in NotificationMode:
        ping = _FakeSearchPing()
        service = MovieIngestionService(
            _FakeMovies(), _FakeSeasons(), _FakeNotifier(),
            PosterService(_FakeImages(), _FakePosters()), _FakeCache(), _FakeBroadcast(),
            _FakeChannel(), _FakeReengagement(), _SEO, ping,
        )
        movie = await service.ingest(
            now=_NOW, title_kk="Барби", title_ru="Барби", categories=["kids"], description="d",
            year=None, rating=None, notify=False, notification_mode=mode,
            video_file_id="v", poster_bytes=b"p",
        )
        assert ping.urls == [f"https://qazaqcinema.kz/m/{movie.id}-barbi"]


async def test_search_ping_failure_does_not_break_adding_a_movie() -> None:
    movies, channel = _FakeMovies(), _FakeChannel()
    service = MovieIngestionService(
        movies, _FakeSeasons(), _FakeNotifier(),
        PosterService(_FakeImages(), _FakePosters()), _FakeCache(), _FakeBroadcast(),
        channel, _FakeReengagement(), _SEO, _FakeSearchPing(broken=True),
    )
    movie = await service.ingest(
        now=_NOW, title_kk="Барби", categories=["kids"], description="d", year=None,
        rating=None, notify=False, video_file_id="v", poster_bytes=b"p",
    )
    assert movies.added == [movie]
    assert channel.posted == [movie]
