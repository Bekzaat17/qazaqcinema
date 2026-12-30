"""Юнит-тесты CatalogService на фейковом репозитории (без БД, Фаза 13).

Проверяем логику сборки: клампы пагинации, исключение hero из «Жаңа түскен» и обрезку
полки, пропуск пустых полок, каноничный порядок категорий.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from app.application.services.catalog_service import (
    CATALOG_PAGE_MAX,
    HOME_SHELF_LIMIT,
    SEO_PAGE_SIZE,
    SEO_SHELF_LIMIT,
    CatalogService,
)
from app.application.services.daily_service import DailyMovieService
from app.domain.catalog.daily import free_until, local_day
from app.domain.entities.movie import Movie
from app.domain.seo.hubs import Hub, resolve_hub

_NOW = datetime(2026, 8, 6, 12, 0, tzinfo=UTC)


def _hub(slug: str, years: dict[int, int] | None = None) -> Hub:
    """Хаб по слагу — как его получил бы роутер (справочник тот же)."""
    hub = resolve_hub(slug, year_counts=years or {})
    assert hub is not None, slug
    return hub


def _movie(mid: int, *, created_at: datetime | None = None) -> Movie:
    return Movie(
        id=mid,
        title_kk=f"M{mid}",
        description="d",
        categories=["disney"],
        poster_url="/p.jpg",
        telegram_file_id="fid",
        created_at=created_at,
    )


class _FakeMovies:
    """Мини-репозиторий: отдаёт заготовки, запоминает аргументы list_page."""

    def __init__(
        self,
        *,
        hero: Movie | None = None,
        pool: list[Movie] | None = None,
        recent: list[Movie] | None = None,
        popular: list[Movie] | None = None,
        page: tuple[list[Movie], int] = ([], 0),
        counts: dict[str, int] | None = None,
        related: list[Movie] | None = None,
        parts: list[Movie] | None = None,
        years: dict[int, int] | None = None,
    ) -> None:
        self._pool = pool or ([hero] if hero is not None else [])
        self._recent = recent or []
        self._popular = popular or []
        self._page = page
        self._counts = counts or {}
        self._related = related or []
        self._parts = parts or []
        self._years = years or {}
        self.list_page_args: dict[str, object] = {}
        self.related_args: dict[str, object] = {}

    async def list_rotation_ids(self, created_before: datetime | None = None) -> list[int]:
        # Фейк повторяет главное свойство адаптера: с отсечкой в пул попадают только
        # фильмы, добавленные РАНЬШЕ неё (у фикстур `created_at` может быть None —
        # такие считаем «старыми», как и строки до появления колонки).
        return [
            movie.id
            for movie in self._pool
            if movie.id is not None
            and (
                created_before is None
                or movie.created_at is None
                or movie.created_at < created_before
            )
        ]

    async def get(self, movie_id: int) -> Movie | None:
        return next((m for m in self._pool if m.id == movie_id), None)

    async def list_recent(self, limit: int) -> list[Movie]:
        return self._recent[:limit]

    async def list_popular(self, limit: int) -> list[Movie]:
        return self._popular[:limit]

    async def list_page(
        self,
        *,
        categories: list[str],
        sort: str,
        direction: str,
        limit: int,
        offset: int,
        year: int | None = None,
    ) -> tuple[list[Movie], int]:
        self.list_page_args = {
            "categories": categories,
            "sort": sort,
            "direction": direction,
            "limit": limit,
            "offset": offset,
            "year": year,
        }
        return self._page

    async def category_counts(self) -> dict[str, int]:
        return self._counts

    async def year_counts(self) -> dict[int, int]:
        return self._years

    async def list_related(
        self, *, categories: list[str], exclude_id: int, limit: int
    ) -> list[Movie]:
        self.related_args = {
            "categories": categories,
            "exclude_id": exclude_id,
            "limit": limit,
        }
        return self._related[:limit]

    async def list_by_title_prefix(self, prefixes: Sequence[str]) -> list[Movie]:
        return self._parts


class _FakeLog:
    """Журнал фильмов дня в памяти."""

    def __init__(self, days: dict[date, int] | None = None) -> None:
        self.days = dict(days or {})

    async def get(self, day: date) -> int | None:
        return self.days.get(day)

    async def claim(self, day: date, movie_id: int) -> int:
        return self.days.setdefault(day, movie_id)

    async def replace(self, day: date, movie_id: int) -> None:
        self.days[day] = movie_id

    async def last_shown(self) -> dict[int, date]:
        return {movie_id: day for day, movie_id in sorted(self.days.items())}


class _NoCache:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, payload: str, ttl_seconds: int) -> None: ...

    async def invalidate(self) -> None: ...


def _daily(repo: _FakeMovies, log: _FakeLog | None = None) -> DailyMovieService:
    return DailyMovieService(repo, log or _FakeLog(), _NoCache())  # type: ignore[arg-type]


def _service(repo: _FakeMovies) -> CatalogService:
    """Каталог с настоящим `DailyMovieService` поверх того же фейка репозитория.

    Подменять выбор фильма дня заглушкой нельзя: витрина и выдача обязаны сходиться,
    и тест должен ломаться ровно тогда, когда они разъедутся.
    """
    return CatalogService(repo, _daily(repo))  # type: ignore[arg-type]


async def test_browse_clamps_page_and_limit() -> None:
    repo = _FakeMovies(page=([_movie(1)], 100))
    result = await _service(repo).browse(
        categories=["anime"], sort="rating", direction="asc", page=0, limit=999
    )

    assert result.page == 1                       # page ≥ 1
    assert result.limit == CATALOG_PAGE_MAX        # limit ≤ MAX (48)
    assert repo.list_page_args["offset"] == 0
    assert repo.list_page_args["limit"] == CATALOG_PAGE_MAX
    assert repo.list_page_args["categories"] == ["anime"]
    assert result.total == 100
    assert result.has_more is True                 # 1*48 < 100


async def test_browse_last_page_has_no_more() -> None:
    repo = _FakeMovies(page=([_movie(1)], 30))
    result = await _service(repo).browse(
        categories=[], sort="year", direction="desc", page=2, limit=24
    )

    assert repo.list_page_args["offset"] == 24     # (2-1)*24
    assert result.has_more is False                # 2*24=48 ≥ 30


async def test_home_excludes_hero_from_fresh_and_caps() -> None:
    recent = [_movie(mid) for mid in range(20, 0, -1)]  # id 20..1 (20 фильмов), новейший — hero
    repo = _FakeMovies(
        hero=_movie(20, created_at=_NOW - timedelta(hours=1)),  # свежий → закреплён
        recent=recent,
        popular=[_movie(5), _movie(6)],
    )

    home = await _service(repo).home(_NOW)

    assert home.hero is not None and home.hero.id == 20
    fresh, popular = home.shelves
    assert fresh.key == "fresh"
    assert len(fresh.movies) == HOME_SHELF_LIMIT           # обрезано до 14
    assert all(m.id != 20 for m in fresh.movies)           # hero исключён из «Жаңа түскен»
    assert popular.key == "popular"


async def test_home_skips_empty_shelves() -> None:
    home = await _service(_FakeMovies()).home(_NOW)
    assert home.hero is None
    assert home.shelves == []                               # пустые полки не добавляем


# --- hero = фильм дня ----------------------------------------------------

async def test_hero_is_the_daily_movie_from_the_whole_catalog() -> None:
    """Пул — весь каталог, а не только фильмы с баннером: hero живёт и на постере."""
    pool = [_movie(mid) for mid in (1, 2, 3, 4)]
    service = _service(_FakeMovies(pool=pool))
    start = _NOW

    picks = [await service.get_hero(start + timedelta(days=offset)) for offset in range(4)]
    ids = [movie.id for movie in picks if movie is not None]

    assert set(ids) == {1, 2, 3, 4}  # за круг каждый фильм выходит ровно раз
    # тот же день → тот же выбор (главная кэшируется и одна на всех)
    again = await service.get_hero(start)
    assert again is not None and again.id == ids[0]


async def test_home_reports_until_when_the_free_film_changes() -> None:
    """Витрина отдаёт срок бесплатности — фронту незачем считать часовой пояс самому."""
    home = await _service(_FakeMovies(pool=[_movie(1)])).home(_NOW)

    assert home.hero is not None
    assert home.free_until == free_until(_NOW)


async def test_empty_catalog_has_no_hero_and_no_deadline() -> None:
    home = await _service(_FakeMovies()).home(_NOW)

    assert home.hero is None
    assert home.free_until is None  # нечего показывать → нечему и истекать


async def test_category_counts_orders_canonically() -> None:
    repo = _FakeMovies(counts={"anime": 3, "disney": 5, "zzz_unknown": 2})
    result = await _service(repo).category_counts()

    # disney раньше anime в справочнике; незнакомая категория — в конец.
    assert result == [("disney", 5), ("anime", 3), ("zzz_unknown", 2)]


async def test_pinned_movie_replaces_todays_choice_even_if_it_is_new() -> None:
    """`/daily <id>` — осознанный жест админа: перебивает выбор и отсечку новинок."""
    old = _movie(1, created_at=_NOW - timedelta(days=90))
    service = _daily(_FakeMovies(pool=[old, _movie(2, created_at=_NOW)]))
    assert await service.today_id(_NOW) == 1

    assert await service.pin_today(2, _NOW) is not None

    assert await service.today_id(_NOW) == 2
    assert await service.today_id(_NOW + timedelta(days=1)) == 1  # дальше — ротация


async def test_pinning_a_missing_movie_changes_nothing() -> None:
    """Опечатка в ID не должна оставлять главную без фильма дня."""
    log = _FakeLog()

    assert await _daily(_FakeMovies(pool=[_movie(1)]), log).pin_today(999, _NOW) is None
    assert log.days == {}


async def test_changing_the_catalog_does_not_change_todays_free_film() -> None:
    """Пул вырос посреди дня — зритель, видевший «Тегін көру», не должен получить пэйволл."""
    long_ago = _NOW - timedelta(days=60)
    repo = _FakeMovies(pool=[_movie(mid, created_at=long_ago) for mid in (1, 2, 3, 4)])
    service = _daily(repo)
    before = await service.today_id(_NOW)

    repo._pool.extend(_movie(mid, created_at=long_ago) for mid in range(5, 30))

    assert await service.today_id(_NOW) == before


async def test_new_releases_stay_out_of_the_rotation_for_30_days() -> None:
    """Новинка 30 суток не раздаётся бесплатно, а потом выходит как ещё не показанная."""
    old = [_movie(mid, created_at=_NOW - timedelta(days=90)) for mid in (1, 2, 3)]
    service = _daily(_FakeMovies(pool=[*old, _movie(4, created_at=_NOW)]))

    picks = [await service.today_id(_NOW + timedelta(days=day)) for day in range(32)]

    assert 4 not in picks[:31]
    assert picks[31] == 4


async def test_movies_do_not_repeat_while_the_catalog_grows() -> None:
    """Прежняя ротация пересобирала порядок при каждой заливке — и фильмы повторялись."""
    repo = _FakeMovies(
        pool=[_movie(mid, created_at=_NOW - timedelta(days=90)) for mid in range(1, 21)]
    )
    service = _daily(repo)
    picks = []
    for day in range(20):
        repo._pool.append(_movie(100 + day, created_at=_NOW - timedelta(days=60)))
        picks.append(await service.today_id(_NOW + timedelta(days=day)))

    assert len(set(picks)) == 20


async def test_brand_new_catalog_still_has_a_film_of_the_day() -> None:
    """Все фильмы — новинки → отсечка оставила бы пустой пул и пустую главную."""
    repo = _FakeMovies(pool=[_movie(mid, created_at=_NOW) for mid in (1, 2)])
    log = _FakeLog()

    assert await _daily(repo, log).today_id(_NOW) in (1, 2)
    assert local_day(_NOW) in log.days


# ── публичные SEO-страницы ────────────────────────────────────────────────────
async def test_seo_page_asks_for_a_bounded_slice_not_the_whole_catalog() -> None:
    """Страница-хаб читает СВОЙ срез: иначе её вес растёт с каждым залитым фильмом."""
    repo = _FakeMovies(page=([_movie(1)], 500))

    await _service(repo).seo_page(hub=None, page=3)

    assert repo.list_page_args["limit"] == SEO_PAGE_SIZE
    assert repo.list_page_args["offset"] == 2 * SEO_PAGE_SIZE
    assert repo.list_page_args["categories"] == []


async def test_seo_page_of_a_category_hub_filters_by_it() -> None:
    repo = _FakeMovies(page=([_movie(1)], 1))

    await _service(repo).seo_page(hub=_hub("kids"), page=1)

    assert repo.list_page_args["categories"] == ["kids"]
    assert repo.list_page_args["year"] is None


async def test_seo_page_of_a_year_hub_filters_by_year() -> None:
    repo = _FakeMovies(page=([_movie(1)], 1), years={2024: 10})

    await _service(repo).seo_page(hub=_hub("2024", years={2024: 10}), page=1)

    assert repo.list_page_args["year"] == 2024
    assert repo.list_page_args["categories"] == []


async def test_popular_hub_asks_for_the_popularity_order() -> None:
    """«Популярное» осмысленно только в своём порядке — иначе это просто каталог."""
    repo = _FakeMovies(page=([_movie(1)], 1))

    await _service(repo).seo_page(hub=_hub("popular"), page=1)

    assert repo.list_page_args["sort"] == "popular"


async def test_new_hub_keeps_the_catalog_order() -> None:
    repo = _FakeMovies(page=([_movie(1)], 1))

    await _service(repo).seo_page(hub=_hub("new"), page=1)

    assert repo.list_page_args["sort"] == "newest"


async def test_seo_shelf_is_short_and_starts_from_the_top() -> None:
    """Врезка — перелинковка, а не вторая витрина: несколько карточек с первой страницы."""
    repo = _FakeMovies(page=([_movie(1), _movie(2)], 200))

    await _service(repo).seo_shelf(_hub("new"))

    assert repo.list_page_args["limit"] == SEO_SHELF_LIMIT
    assert repo.list_page_args["offset"] == 0


async def test_seo_page_order_is_stable_across_pages() -> None:
    """Порядок «плывёт» → фильм перекладывается между ?page=2 и ?page=3 между обходами."""
    repo = _FakeMovies(page=([], 0))

    await _service(repo).seo_page(hub=None, page=1)

    assert repo.list_page_args["sort"] == "newest"
    assert repo.list_page_args["direction"] == "desc"


async def test_related_passes_own_categories_to_the_repository() -> None:
    repo = _FakeMovies(related=[_movie(2), _movie(3)])
    current = _movie(1)

    found = await _service(repo).related(current, 6)

    assert [m.id for m in found] == [2, 3]
    assert repo.related_args == {"categories": ["disney"], "exclude_id": 1, "limit": 6}


async def test_related_puts_other_parts_first_without_repeats() -> None:
    first, second, other = _movie(1), _movie(2), _movie(3)
    first.title_ru, second.title_ru = "Зверополис", "Зверополис 2"
    repo = _FakeMovies(parts=[first, second], related=[other, first])

    found = await _service(repo).related(second, 6)

    assert [m.id for m in found] == [1, 3]


async def test_related_is_empty_for_movie_without_categories() -> None:
    """Без категорий похожих не бывает — и запрос в БД не нужен вовсе."""
    repo = _FakeMovies(related=[_movie(2)])
    current = _movie(1)
    current.categories = []

    assert await _service(repo).related(current, 6) == []
    assert repo.related_args == {}  # до репозитория дело не дошло
