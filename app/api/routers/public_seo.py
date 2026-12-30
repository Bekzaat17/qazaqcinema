"""Публичные SSR-страницы для поисковой индексации (SEO). БЕЗ авторизации и без /api-префикса.

Google не индексирует SPA Mini App (контент рисует JS после initData-гейта → краулер видит
пустую оболочку). Поэтому по человекочитаемым URL мы отдаём НАСТОЯЩИЙ, отрендеренный на
сервере HTML с мета-тегами, Open Graph и микроразметкой schema.org — из тех же данных БД.

Маршруты (Caddy проксирует их на api ДО SPA-фолбэка):
  GET /m/<id>-<slug>   — страница фильма (canonical-редирект, если хвост slug не совпал)
  GET /catalog         — хаб-каталог: разделы + страница карточек (`?page=N`)
  GET /catalog?q=…     — результаты поиска: та же страница под `noindex, follow`
  GET /catalog/<slug>  — страница-хаб: раздел (`kids`), подборка (`new`, `popular`)
                         или год (`2024`) — широкие запросы + 2-й уровень связей
  GET /sitemap.xml     — индекс карт кино и музыки
  GET /home-new.html   — фрагмент «Жаңа түскен»: Caddy вставляет его в статическую главную
  GET /indexnow.txt    — ключ IndexNow: подтверждает, что адреса шлёт сам сайт
  GET /robots.txt      — разрешение обхода + ссылка на sitemap
  GET /llms.txt        — то же для языковых моделей: что за сайт и куда смотреть (Markdown)

Перелинковка устроена в три уровня: каталог → раздел → фильм → похожие фильмы. Раньше
карточка фильма была тупиком (единственная ссылка вела назад в каталог), а на весь сайт
приходилась одна хаб-страница — по широким запросам ранжироваться было нечему.

⚠️ **Хабы листаются, а не растут.** Страница отдаёт `SEO_PAGE_SIZE` карточек: каждая тянет
свой постер, и один документ на весь каталог тяжелел с каждым залитым фильмом — на сотне
карточек это уже мегабайты картинок, которые краулер бросает не догрузив. Правила самой
пагинации (canonical, `?page=1`, номера) — в `domain/seo/pagination`.

⚠️ **Ни одна страница не читает каталог целиком.** Свой срез страница берёт запросом с
`LIMIT`, счётчики разделов — одним `GROUP BY`, похожие — отдельным запросом. Единственное
исключение — sitemap: он обязан перечислить каждый URL.

«Автогенерация при загрузке» — это и есть рендер из БД на лету: как только `/add` сохранил
фильм, его страница и строка sitemap появляются сразу и всегда свежие (без файлов на диске).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.api.paging import page_gate
from app.application.ports.storage import thumb_url
from app.application.services.catalog_service import SEO_PAGE_SIZE, CatalogService
from app.application.services.music_catalog_service import MusicCatalogService
from app.application.services.playlist_service import PlaylistService
from app.application.services.seo_service import HubSeo, MovieSeo, SeoBuilder
from app.config.music import ALL_MIXES
from app.config.settings import AppConfig
from app.domain.catalog.categories import Category, get_category
from app.domain.catalog.search import suggestion
from app.domain.entities.movie import Movie
from app.domain.music import seo as music_seo
from app.domain.music.seo import (
    ARTISTS_PAGE_SIZE,
    ARTISTS_PATH,
    MIXES_PATH,
    MUSIC_PATH,
    PLAYLISTS_PAGE_SIZE,
    PLAYLISTS_PATH,
    SONGS_PAGE_SIZE,
    SONGS_PATH,
    artist_key,
    artist_path,
    canonical_artists,
    mix_path,
    playlist_path,
    track_path,
)
from app.domain.music.track import track_key
from app.domain.seo.hubs import (
    COLLECTIONS,
    Hub,
    category_hub,
    collection_hub,
    indexable_years,
    parse_year,
    resolve_hub,
)
from app.domain.seo.keywords import BRAND
from app.domain.seo.llms import OPTIONAL_SECTION, LlmsLink, LlmsSection, render_llms_txt
from app.domain.seo.pagination import Pagination, page_count, paginate


@dataclass(frozen=True, slots=True)
class _CatalogItem:
    """Карточка каталога для шаблона: фильм + его SEO-мета (шаблон читает `it.movie`/`it.seo`)."""

    movie: Movie
    seo: MovieSeo


@dataclass(frozen=True, slots=True)
class _CategoryLink:
    """Ссылка на раздел в навигации каталога: подписи + путь + счётчик."""

    category: Category
    path: str
    count: int


_TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))
# Фильтр `thumb`: в сетках страниц постер показывается в 120–200 px, и грузить туда
# крупную копию (вдвое тяжелее) незачем — на странице их несколько десятков. Правило
# имени берём из контракта хранилища, чтобы шаблон не сочинял пути сам.
_TEMPLATES.env.filters["thumb"] = thumb_url
_LEADING_ID = re.compile(r"^(\d+)")

# Сколько «похожих» показываем в подвале карточки фильма. Смысл блока — не рекомендации,
# а перелинковка: без него каждая страница фильма была тупиком, из которого краулер
# уходил только назад в каталог.
_RELATED_LIMIT = 6
# Сколько результатов поиска рисуем. Страница поиска не индексируется, листать её незачем —
# но и бесконечной она быть не должна: у неё те же постеры, что у каталога.
_SEARCH_LIMIT = SEO_PAGE_SIZE
# Ниже этой длины поиск не запускаем: одна буква совпадает почти со всем каталогом.
_SEARCH_MIN_LEN = 2

# Новинок на главной: полные ряды и в шесть колонок (десктоп), и в три (телефон).
_HOME_NEW_LIMIT = 12

_CATALOG_PATH = "/catalog"
_CINEMA_MAP = "/sitemap-cinema.xml"
_MUSIC_MAP = "/sitemap-music.xml"
_SITEMAP_PLAYLISTS = 2000

# Сколько популярных фильмов перечисляем в llms.txt. Файл — оглавление, а не каталог:
# модели нужен образец того, что здесь есть, а полный список лежит в sitemap.
_LLMS_TOP_MOVIES = 30


def _category_links(counts: Sequence[tuple[str, int]]) -> list[_CategoryLink]:
    """Непустые разделы со счётчиками. Порядок задаёт сервис (каноничный по справочнику).

    Слаг, которого нет в справочнике, ссылки не получает — вести его некуда (страницы
    такого раздела не существует, `hub_page` отдаст 404).
    """
    return [
        _CategoryLink(category, f"{_CATALOG_PATH}/{slug}", count)
        for slug, count in counts
        if (category := get_category(slug)) is not None
    ]


@dataclass(frozen=True, slots=True)
class _Shelf:
    """Врезка подборки на чужой странице: подпись, ссылка «все» и несколько карточек."""

    title: str
    path: str
    items: list[_CatalogItem]


async def _shelves(
    catalog: CatalogService, seo: SeoBuilder, *, exclude: str | None = None
) -> list[_Shelf]:
    """Врезки «Жаңа түскен» и «Танымал» для перелинковки.

    Смысл — ссылки, а не витрина: врезка короткая и ведёт на страницу подборки, откуда
    краулер уходит дальше по её пагинации. Текущую страницу из врезок исключаем — на
    `/catalog/new` блок «новинки» был бы тем же списком дважды.
    """
    shelves: list[_Shelf] = []
    for collection in COLLECTIONS.values():
        if collection.slug == exclude:
            continue
        hub = collection_hub(collection)
        items = [
            _CatalogItem(m, seo.movie_seo(m))
            for m in await catalog.seo_shelf(hub)
            if m.id is not None
        ]
        if items:
            shelves.append(_Shelf(title=collection.shelf_kk, path=hub.path, items=items))
    return shelves


def _year_links(year_counts: dict[int, int]) -> list[tuple[str, str]]:
    """Ссылки на страницы годов: (подпись, путь). Только годы, у которых страница есть."""
    return [(str(year), f"{_CATALOG_PATH}/{year}") for year in indexable_years(year_counts)]


@dataclass(frozen=True, slots=True)
class _Nav:
    """Навигация страницы: то, что шаблон рисует одинаково везде.

    `active` — слаг текущего хаба. Из него шаблон выводит, какой чип подсветить, а два
    производных флага отвечают на вопрос «задан ли фильтр в этом измерении»: без них
    шаблону пришлось бы самому знать, что `new` — это сортировка, а `kids` — раздел.
    """

    categories: list[_CategoryLink]
    orders: list[tuple[str, str]]
    years: list[tuple[str, str]]
    shelves: list[_Shelf]
    active: str | None

    @property
    def context(self) -> dict[str, object]:
        """Разложить в контекст шаблона (в Jinja эти имена лежат на верхнем уровне)."""
        return {
            "categories": self.categories,
            "orders": self.orders,
            "years": self.years,
            "shelves": self.shelves,
            "active": self.active,
            "active_category": any(c.category.slug == self.active for c in self.categories),
            "active_order": self.active in COLLECTIONS,
            # Куда ведёт сброс сортировки: с раздела — назад в раздел, из подборки — в каталог.
            "base_path": (
                f"{_CATALOG_PATH}/{self.active}"
                if any(c.category.slug == self.active for c in self.categories)
                else _CATALOG_PATH
            ),
        }


async def _nav(
    catalog: CatalogService, seo: SeoBuilder, *, active: str | None, shelves: bool = False
) -> _Nav:
    """Навигация страницы: панель фильтров, а для карточек фильмов — ещё и полки подборок.

    `shelves` включается только там, где полки уместны. На хабах их нет намеренно: хаб
    сам является списком, и «новинки» под ним — это второй список на той же странице.
    Карточке фильма, наоборот, нужен выход дальше, и полки там на месте.

    `active` — слаг текущего хаба: он подставляется в подписи фильтров, а своя подборка
    из полок убирается (иначе тот же список дважды).
    """
    return _Nav(
        categories=_category_links(await catalog.category_counts()),
        orders=[(c.slug, c.shelf_kk) for c in COLLECTIONS.values()],
        years=_year_links(await catalog.year_counts()),
        shelves=await _shelves(catalog, seo, exclude=active) if shelves else [],
        active=active,
    )


def _newest(movies: list[Movie]) -> str | None:
    """Дата самого свежего фильма набора для lastmod страницы раздела."""
    dates = [m.created_at.date() for m in movies if m.created_at is not None]
    return max(dates).isoformat() if dates else None


async def _paged(
    catalog: CatalogService,
    seo: SeoBuilder,
    *,
    hub: Hub | None,
    path: str,
    page: int,
) -> tuple[list[_CatalogItem], Pagination, int]:
    """Срез хаба + пагинация + total. Страница за последней — 404 (пустых не отдаём)."""
    slice_ = await catalog.seo_page(hub=hub, page=page)
    pager = paginate(path=path, page=page, total=slice_.total, size=slice_.limit)
    if page > pager.pages:
        raise HTTPException(status_code=404, detail="page out of range")
    items = [_CatalogItem(m, seo.movie_seo(m)) for m in slice_.items if m.id is not None]
    return items, pager, slice_.total


router = APIRouter(tags=["seo"], route_class=DishkaRoute, include_in_schema=False)


@router.get("/games")
async def games_page() -> Response:
    """Раздела игр больше нет; проиндексированный адрес ведёт в каталог, а не в 404."""
    return RedirectResponse(url=_CATALOG_PATH, status_code=301)


# Привязка по названию и году защищает от случайного совпадения id в другой базе.
_PAIRS = (
    ((209, "Ойжұмбақ", 2015), (210, "Ойжұмбақ 2", 2024)),
    ((211, "Аңдар шаһары", 2016), (212, "Аңдар шаһары 2", 2025)),
    ((215, "Моана", 2016), (216, "Моана 2", 2024)),
    ((78, "Арктика сақшылары", 2019), (174, "Арктика қорғаушылары", 2019)),
)


async def _companion(movie: Movie, catalog: CatalogService, seo: SeoBuilder) -> _CatalogItem | None:
    key = (movie.id, movie.title_kk, movie.year)
    for pair in _PAIRS:
        if key in pair:
            target = pair[1] if key == pair[0] else pair[0]
            other = await catalog.get_movie(target[0])
            if other and (other.id, other.title_kk, other.year) == target:
                return _CatalogItem(other, seo.movie_seo(other))
    return None


@router.get("/m/{slug}", response_class=HTMLResponse)
async def movie_page(
    slug: str,
    request: Request,
    catalog: FromDishka[CatalogService],
    seo: FromDishka[SeoBuilder],
    config: FromDishka[AppConfig],
) -> Response:
    """Страница фильма. id берём из ведущего числа slug'а; хвост — только для людей/URL."""
    match = _LEADING_ID.match(slug)
    if match is None:
        raise HTTPException(status_code=404, detail="not found")
    movie = await catalog.get_movie(int(match.group(1)))
    if movie is None:
        raise HTTPException(status_code=404, detail="movie not found")

    meta = seo.movie_seo(movie)
    # Канонизация: `/m/42` или `/m/42-старый-хвост` → 301 на актуальный `/m/42-<slug>`
    # (одна страница = один URL, без дублей для поисковика).
    if slug != meta.slug:
        return RedirectResponse(url=meta.path, status_code=301)

    companion = await _companion(movie, catalog, seo)
    related = [
        _CatalogItem(m, seo.movie_seo(m))
        for m in await catalog.related(movie, _RELATED_LIMIT)
        if m.id is not None
    ]

    nav = await _nav(catalog, seo, active=None, shelves=True)
    # Год выпуска становится ссылкой только если его страница существует (порог
    # `hubs.YEAR_MIN_MOVIES`): ссылка на 404 хуже отсутствия ссылки. Список
    # индексируемых годов уже собран навигацией — второй запрос за ним не нужен.
    year_labels = {label for label, _ in nav.years}
    year_path = (
        f"{_CATALOG_PATH}/{movie.year}"
        if movie.year is not None and str(movie.year) in year_labels
        else None
    )

    return _TEMPLATES.TemplateResponse(
        request,
        "movie.html",
        {
            **nav.context,
            "movie": movie,
            "seo": meta,
            "related": related,
            "companion": companion,
            "year_path": year_path,
            "site_url": config.public_origin.rstrip("/"),
            "bot_username": config.bot.username.lstrip("@"),
            "site_jsonld": seo.site_jsonld(),
        },
    )


@router.get("/catalog", response_class=HTMLResponse)
async def catalog_page(
    request: Request,
    catalog: FromDishka[CatalogService],
    seo: FromDishka[SeoBuilder],
    config: FromDishka[AppConfig],
    page: int = Query(1),
    q: str = Query("", max_length=100),
) -> Response:
    """Хаб-каталог: разделы + страница карточек. С `?q=` — результаты серверного поиска.

    Поиск живёт здесь, а не на своём пути: страницу результатов Google индексировать не
    рекомендует (`noindex`), поэтому отдельный адрес ей ничего не даёт, а `/catalog` уже
    проксируется на api.
    """
    site = config.public_origin.rstrip("/")
    query = " ".join(q.split())
    # Буквальный шаблон старого SearchAction остался в обходе Google.
    if query == "{search_term_string}":
        return RedirectResponse(url=_CATALOG_PATH, status_code=301)
    common = {
        "site_url": site,
        "bot_username": config.bot.username.lstrip("@"),
        "site_jsonld": seo.site_jsonld(),
        "query": query,
    }

    if query:
        found = await catalog.search_movies(query) if len(query) >= _SEARCH_MIN_LEN else []
        items = [
            _CatalogItem(m, seo.movie_seo(m)) for m in found[:_SEARCH_LIMIT] if m.id is not None
        ]
        hint = suggestion(query, [it.movie for it in items])
        hint_path = None
        if hint:
            if hint.category:
                hint_path = f"/catalog/{hint.category}"
            else:
                hint_path = next(it.seo.path for it in items if it.movie.id == hint.movie_id)
        # `noindex, follow`: страницу в индекс не пускаем, но ссылки с неё краулер
        # обходит — карточки фильмов от этого только выигрывают. Фильтров тут нет: они
        # относятся к каталогу, а не к выборке по запросу, и сбрасывали бы сам запрос.
        return _TEMPLATES.TemplateResponse(
            request,
            "catalog.html",
            {
                **common,
                "items": items,
                "pager": None,
                "hint": hint,
                "hint_path": hint_path,
                "total": 0,
                "robots": "noindex, follow",
                "jsonld": "",
                "shelves": [],
                "categories": [],
                "orders": [],
                "years": [],
                "active": None,
            },
        )

    if (redirect := page_gate(request, _CATALOG_PATH, page)) is not None:
        return redirect
    items, pager, total = await _paged(catalog, seo, hub=None, path=_CATALOG_PATH, page=page)

    return _TEMPLATES.TemplateResponse(
        request,
        "catalog.html",
        {
            **common,
            **(await _nav(catalog, seo, active=None)).context,
            "items": items,
            "pager": pager,
            "total": total,
            "robots": "index, follow, max-image-preview:large",
            "jsonld": _catalog_jsonld(site, items, pager),
        },
    )


@router.get("/catalog/{slug}", response_class=HTMLResponse)
async def hub_page(
    slug: str,
    request: Request,
    catalog: FromDishka[CatalogService],
    seo: FromDishka[SeoBuilder],
    config: FromDishka[AppConfig],
    page: int = Query(1),
) -> Response:
    """Страница-хаб: раздел, подборка или год — один обработчик на все три.

    Существует ради широких запросов («мультики для детей на казахском», «новинки на
    казахском», «мультфильмы 2024»): по ним карточка отдельного фильма ранжироваться не
    может — нужна страница, которая целиком про эту тему. Побочно даёт второй уровень
    перелинковки: каталог → хаб → фильм.

    Какой именно хаб живёт по слагу, решает `domain/seo/hubs.resolve_hub` — там же порог,
    ниже которого год страницы не получает. Счётчики годов запрашиваем ТОЛЬКО когда слаг
    похож на год: разделам и подборкам этот запрос ни к чему.
    """
    year_counts = await catalog.year_counts() if parse_year(slug) is not None else {}
    hub = resolve_hub(slug, year_counts=year_counts)
    if hub is None:
        raise HTTPException(status_code=404, detail="hub not found")

    if (redirect := page_gate(request, hub.path, page)) is not None:
        return redirect

    items, pager, total = await _paged(catalog, seo, hub=hub, path=hub.path, page=page)
    # Пустой хаб страницы не получает: тонкая страница без контента только вредит
    # (и в sitemap она тоже не попадёт — там тот же фильтр по непустым).
    if not total:
        raise HTTPException(status_code=404, detail="hub is empty")

    meta = seo.hub_seo(
        hub, count=total, page_suffix=pager.title_suffix, movies=[it.movie for it in items]
    )
    # В разделе есть и другие студии. Отбираем только проверенные мультфильмы.
    disney: list[_CatalogItem] = []
    if slug == "disney" and page == 1:
        disney = [
            it for it in items
            if (it.movie.title_ru, it.movie.year) in {
                ("Моана", 2016), ("Моана 2", 2024), ("Зверополис", 2016),
                ("Зверополис 2", 2025), ("Холодное сердце", 2013),
                ("Холодное сердце 2", 2019), ("Рапунцель", 2010), ("Энканто", 2021),
            }
        ]
    site = config.public_origin.rstrip("/")

    return _TEMPLATES.TemplateResponse(
        request,
        "hub.html",
        {
            **(await _nav(catalog, seo, active=slug)).context,
            "items": items,
            "pager": pager,
            "disney": disney,
            # Счётчик в подписи — по ВСЕМУ хабу, а не по видимым карточкам: иначе
            # на второй странице «186 фильм» превратилось бы в «48 фильм».
            "total": total,
            "seo": meta,
            "site_url": site,
            "bot_username": config.bot.username.lstrip("@"),
            "jsonld": _hub_jsonld(site, meta, items, pager),
            "site_jsonld": seo.site_jsonld(),
        },
    )


@router.get("/sitemap.xml", include_in_schema=False)
async def sitemap(config: FromDishka[AppConfig]) -> Response:
    """Сохраняем адрес из robots.txt и Search Console. Индекс не читает БД."""
    site = xml_escape(config.public_origin.rstrip("/"))
    maps = [_CINEMA_MAP]
    if music_seo.IN_SEARCH:
        maps.append(_MUSIC_MAP)
    entries = "".join(f"  <sitemap><loc>{site}{path}</loc></sitemap>\n" for path in maps)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}"
        "</sitemapindex>\n"
    )
    return Response(content=body, media_type="application/xml")


@router.get(_MUSIC_MAP, include_in_schema=False)
async def music_sitemap(
    config: FromDishka[AppConfig],
    music: FromDishka[MusicCatalogService],
    playlists: FromDishka[PlaylistService],
) -> Response:
    if not music_seo.IN_SEARCH:
        raise HTTPException(status_code=404, detail="music sitemap disabled")
    return _urlset(await _music_entries(config.public_origin.rstrip("/"), music, playlists))


@router.get(_CINEMA_MAP, include_in_schema=False)
async def cinema_sitemap(
    catalog: FromDishka[CatalogService],
    seo: FromDishka[SeoBuilder],
    config: FromDishka[AppConfig],
) -> Response:
    """Главная, каталог, разделы и карточки фильмов."""
    site = config.public_origin.rstrip("/")
    movies = await catalog.all_movies()
    urls: list[str] = [
        _url_entry(
            f"{site}{_CATALOG_PATH}", priority="1.0", changefreq="daily", lastmod=_newest(movies)
        ),
        _url_entry(f"{site}/", priority="0.9", changefreq="monthly"),
    ]
    # ⚠️ Страницы пагинации в карте обязательны: карточки, до которых можно дойти только
    # со второй страницы, иначе остаются без единой ссылки в карте — а именно по ней
    # Google узнаёт о новых URL быстрее всего.
    urls += _pagination_entries(f"{site}{_CATALOG_PATH}", len(movies), _newest(movies))

    # Подборки — тот же каталог в другом порядке, поэтому `lastmod` у них общий с ним,
    # и меняются они с каждым новым фильмом (`changefreq` daily, как у каталога).
    for collection in COLLECTIONS.values():
        hub = collection_hub(collection)
        urls.append(
            _url_entry(
                f"{site}{hub.path}", priority="0.9", changefreq="daily", lastmod=_newest(movies)
            )
        )
        urls += _pagination_entries(f"{site}{hub.path}", len(movies), _newest(movies))

    # Разделы идут ВЫШЕ карточек (0.9): по широким запросам ранжируются именно они.
    # Только непустые — ровно те, что реально отдают 200 (см. `hub_page`).
    for slug, count in await catalog.category_counts():
        if get_category(slug) is None:
            continue
        path = f"{_CATALOG_PATH}/{slug}"
        in_category = [m for m in movies if slug in m.categories]
        lastmod = _newest(in_category)
        urls.append(
            _url_entry(f"{site}{path}", priority="0.9", changefreq="weekly", lastmod=lastmod)
        )
        urls += _pagination_entries(f"{site}{path}", count, lastmod)

    # Годы: только те, что прошли порог `hubs.YEAR_MIN_MOVIES` — ровно те, что отдают 200.
    # Приоритет ниже разделов: спрос на «мультфильмы <год>» уже разделов по теме.
    year_counts = await catalog.year_counts()
    for year in indexable_years(year_counts):
        path = f"{_CATALOG_PATH}/{year}"
        lastmod = _newest([m for m in movies if m.year == year])
        urls.append(
            _url_entry(f"{site}{path}", priority="0.8", changefreq="monthly", lastmod=lastmod)
        )
        urls += _pagination_entries(f"{site}{path}", year_counts[year], lastmod)

    for movie in movies:
        if movie.id is None:
            continue
        meta = seo.movie_seo(movie)
        lastmod = movie.created_at.date().isoformat() if movie.created_at is not None else None
        if meta.note:
            # Дата публикации редакционных заметок, а не дата запроса карты.
            lastmod = max(lastmod or "", "2026-12-24")
        urls.append(
            _url_entry(
                meta.canonical_url,
                priority="0.8",
                changefreq="weekly",
                lastmod=lastmod,
                image=f"{site}{movie.poster_url}",
            )
        )

    return _urlset(urls)


def _urlset(urls: list[str]) -> Response:
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
        + "\n".join(urls)
        + "\n</urlset>\n"
    )
    return Response(content=body, media_type="application/xml")


@router.get("/robots.txt", include_in_schema=False)
async def robots(config: FromDishka[AppConfig]) -> PlainTextResponse:
    site = config.public_origin.rstrip("/")
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "Disallow: /tg/\n"
        # Для /catalog?q= краулер должен видеть noindex в HTML.
        f"Sitemap: {site}/sitemap.xml\n"
    )
    return PlainTextResponse(content=body)


@router.get("/home-new.html", response_class=HTMLResponse, include_in_schema=False)
async def home_new(
    request: Request, catalog: FromDishka[CatalogService], seo: FromDishka[SeoBuilder]
) -> Response:
    """Последние фильмы ссылками для главной — самой посещаемой краулером страницы.

    Своей страницей фрагмент не является, поэтому в индекс не просится.
    """
    fresh = COLLECTIONS["new"]
    hub = collection_hub(fresh)
    movies = await catalog.seo_shelf(hub, _HOME_NEW_LIMIT)
    return _TEMPLATES.TemplateResponse(
        request,
        "home_new.html",
        {
            "title": fresh.shelf_kk,
            "path": hub.path,
            "items": [_CatalogItem(m, seo.movie_seo(m)) for m in movies if m.id is not None],
        },
        headers={"X-Robots-Tag": "noindex"},
    )


@router.get("/indexnow.txt", include_in_schema=False)
async def indexnow_key(config: FromDishka[AppConfig]) -> PlainTextResponse:
    if not config.indexnow_key:
        raise HTTPException(status_code=404, detail="indexnow_disabled")
    return PlainTextResponse(content=config.indexnow_key)


@router.get("/llms.txt", include_in_schema=False)
async def llms_txt(
    catalog: FromDishka[CatalogService],
    seo: FromDishka[SeoBuilder],
    config: FromDishka[AppConfig],
) -> PlainTextResponse:
    """Оглавление сайта для языковых моделей: те же хабы, что в навигации, плюс популярное.

    ⚠️ Без этого роута путь уходил в SPA-фолбэк Caddy и отдавал `index.html` с кодом 200 —
    модель (и Lighthouse) получала HTML вместо Markdown.
    """
    site = config.public_origin.rstrip("/")
    bot = config.bot.username.lstrip("@")
    popular = collection_hub(COLLECTIONS["popular"])
    movies = await catalog.seo_shelf(popular, limit=_LLMS_TOP_MOVIES)

    body = render_llms_txt(
        title=BRAND,
        summary=(
            "Қазақша дубляждалған мультфильмдер, аниме және фильмдер — Telegram ішінде онлайн. "
            "Онлайн-кинотеатр мультфильмов и аниме с казахской озвучкой внутри Telegram."
        ),
        details=[
            "Смотреть можно только в Telegram: сайт показывает каталог, а видео выдаёт бот "
            f"@{bot} (Mini App). Один фильм в день бесплатно. Участники канала могут выбрать "
            "ещё один бесплатный фильм в неделю. Остальные доступны по подписке.",
            "Каждая страница фильма — название на казахском и русском, год, описание и "
            "разделы; страницы разделов собирают фильмы по теме, году и популярности.",
        ],
        sections=[
            LlmsSection(
                "Каталог",
                [
                    LlmsLink("Весь каталог", f"{site}{_CATALOG_PATH}", "все фильмы, поиск"),
                    *(
                        LlmsLink(c.heading_kk, f"{site}{collection_hub(c).path}", c.heading_ru)
                        for c in COLLECTIONS.values()
                    ),
                ],
            ),
            LlmsSection(
                "Разделы",
                [
                    LlmsLink(
                        category_hub(link.category).heading_kk,
                        f"{site}{link.path}",
                        f"{category_hub(link.category).heading_ru}, {link.count} шт.",
                    )
                    for link in _category_links(await catalog.category_counts())
                ],
            ),
            LlmsSection(
                "По годам",
                [
                    LlmsLink(label, f"{site}{path}")
                    for label, path in _year_links(await catalog.year_counts())
                ],
            ),
            LlmsSection(
                "Популярные фильмы",
                [
                    LlmsLink(meta.heading, meta.canonical_url)
                    for m in movies
                    if m.id is not None and (meta := seo.movie_seo(m))
                ],
            ),
            LlmsSection(
                "QazaqMusic",
                [
                    LlmsLink("Қазақша әндер", f"{site}{MUSIC_PATH}", "бесплатно в Telegram"),
                    LlmsLink("Все песни", f"{site}{SONGS_PATH}"),
                    LlmsLink("Исполнители", f"{site}{ARTISTS_PATH}"),
                    LlmsLink("Жанры и подборки", f"{site}{MIXES_PATH}"),
                ],
            ),
            LlmsSection(
                OPTIONAL_SECTION,
                [
                    LlmsLink("Карта сайта", f"{site}/sitemap.xml", "все URL каталога"),
                    LlmsLink("Telegram-бот", f"https://t.me/{bot}", "просмотр и подписка"),
                ],
            ),
        ],
    )
    # text/markdown — тип, который ждут от llms.txt; charset явно, иначе кириллица
    # у части клиентов читается как latin-1.
    return PlainTextResponse(content=body, media_type="text/markdown; charset=utf-8")


async def _music_entries(
    site: str, music: MusicCatalogService, playlists: PlaylistService
) -> list[str]:
    """Музыка в карте: общая страница, исполнители, открытые плейлисты и каждый трек.

    Треки — 0.7, ниже фильмов: их сотни, и каждый по одиночке ловит узкий запрос «название
    песни»; исполнители (0.8) собирают широкий «<имя> әндері». Плейлисты — только открытые
    всем: ссылка «для друга» в индекс не уходит.
    """
    tracks = await music.all_tracks()
    newest = max((t.created_at for t in tracks if t.created_at), default=None)
    lastmod = newest.date().isoformat() if newest else None
    entries = [
        _url_entry(f"{site}{MUSIC_PATH}", priority="0.9", changefreq="daily", lastmod=lastmod),
        # Весь каталог песен постранично: по нему краулер доходит до каждого трека.
        _url_entry(f"{site}{SONGS_PATH}", priority="0.9", changefreq="daily", lastmod=lastmod),
        _url_entry(
            f"{site}{MIXES_PATH}", priority="0.8", changefreq="weekly", lastmod=lastmod
        ),
    ]
    entries += _pagination_entries(f"{site}{SONGS_PATH}", len(tracks), lastmod, SONGS_PAGE_SIZE)
    # Подборки-жанры: только те, где есть хоть одна песня каталога, — ровно те, что
    # отдают 200 (`mix_page`).
    available = {track_key(t.performer, t.title) for t in tracks if t.id is not None}
    for mix in ALL_MIXES:
        if not available.isdisjoint(mix.keys):
            entries.append(
                _url_entry(f"{site}{mix_path(mix.key)}", priority="0.8", changefreq="daily")
            )
    # Треки уже загружены. Список и число страниц берём из того же снимка каталога.
    performers = canonical_artists((t.performer, 1) for t in tracks if t.id is not None)
    entries.append(
        _url_entry(f"{site}{ARTISTS_PATH}", priority="0.7", changefreq="weekly", lastmod=lastmod)
    )
    entries += _pagination_entries(
        f"{site}{ARTISTS_PATH}", len(performers), lastmod, ARTISTS_PAGE_SIZE
    )
    public = await playlists.list_public(_SITEMAP_PLAYLISTS)
    if public:  # пустой список плейлистов отдаётся под noindex — в карту его не кладём
        entries.append(_url_entry(f"{site}{PLAYLISTS_PATH}", priority="0.6", changefreq="weekly"))
        entries += _pagination_entries(
            f"{site}{PLAYLISTS_PATH}", len(public), None, PLAYLISTS_PAGE_SIZE
        )
    artist_dates: dict[str, str] = {}
    for track in tracks:
        if track.id is not None and track.created_at:
            key = artist_key(track.performer)
            date_added = track.created_at.date().isoformat()
            artist_dates[key] = max(artist_dates.get(key, ""), date_added)
    for name, _count in performers:
        entries.append(
            _url_entry(
                f"{site}{artist_path(name)}", priority="0.8", changefreq="weekly",
                lastmod=artist_dates.get(artist_key(name)),
            )
        )
    for playlist in public:
        entries.append(
            _url_entry(
                f"{site}{playlist_path(playlist.share_code)}", priority="0.6", changefreq="weekly"
            )
        )
    for track in tracks:
        if track.id is None:
            continue
        added = track.created_at.date().isoformat() if track.created_at else None
        entries.append(
            _url_entry(
                f"{site}{track_path(track.id, track.performer, track.title)}",
                priority="0.7",
                changefreq="monthly",
                lastmod=added,
            )
        )
    return entries


def _pagination_entries(
    loc: str, total: int, lastmod: str | None, size: int = SEO_PAGE_SIZE
) -> list[str]:
    """Строки карты для страниц 2..N хаба. Первая уже перечислена по чистому URL.

    `loc` — абсолютный адрес хаба: правило «как выглядит URL страницы N» одно на карту
    и на сами страницы, поэтому URL строит та же `Pagination`, а не конкатенация здесь.
    """
    pages = page_count(total, size)
    pager = Pagination(path=loc, page=1, pages=pages)
    return [
        # Приоритет ниже, чем у первой страницы хаба: это тот же раздел, но глубже.
        _url_entry(pager.url(number), priority="0.7", changefreq="weekly", lastmod=lastmod)
        for number in range(2, pages + 1)
    ]


def _url_entry(
    loc: str,
    *,
    priority: str,
    changefreq: str,
    lastmod: str | None = None,
    image: str | None = None,
) -> str:
    parts = [f"  <loc>{xml_escape(loc)}</loc>"]
    if lastmod:
        parts.append(f"  <lastmod>{lastmod}</lastmod>")
    parts.append(f"  <changefreq>{changefreq}</changefreq>")
    parts.append(f"  <priority>{priority}</priority>")
    if image:
        img = [f"    <image:loc>{xml_escape(image)}</image:loc>"]
        parts.append("  <image:image>\n" + "\n".join(img) + "\n  </image:image>")
    return "  <url>\n" + "\n".join(parts) + "\n  </url>"


def _list_elements(
    site: str, items: list[_CatalogItem], pager: Pagination
) -> list[dict[str, object]]:
    """`ListItem`-элементы страницы. `position` продолжает нумерацию предыдущих страниц.

    Сквозная нумерация — не косметика: она говорит поисковику, что страницы пагинации
    части одного списка, а не три независимых списка с позициями 1..48.
    """
    offset = (pager.page - 1) * SEO_PAGE_SIZE
    return [
        {
            "@type": "ListItem",
            "position": offset + i + 1,
            "url": f"{site}{it.seo.path}",
            "name": it.seo.heading,
        }
        for i, it in enumerate(items)
    ]


def _as_script(data: dict[str, object]) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _catalog_jsonld(site: str, items: list[_CatalogItem], pager: Pagination) -> str:
    """ItemList микроразметка каталога — список ссылок на страницы фильмов ЭТОЙ страницы."""
    return _as_script(
        {
            "@context": "https://schema.org",
            "@type": "ItemList",
            "name": "QazaqCinema — қазақша фильмдер каталогы",
            "numberOfItems": len(items),
            "itemListElement": _list_elements(site, items, pager),
        }
    )


def _hub_jsonld(site: str, meta: HubSeo, items: list[_CatalogItem], pager: Pagination) -> str:
    """CollectionPage с вложенным ItemList — «это раздел, и вот что в нём»."""
    return _as_script(
        {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": f"{meta.heading} — {meta.heading_ru}",
            "url": f"{meta.canonical_url}{pager.canonical_suffix}",
            "description": meta.description,
            "inLanguage": "kk",
            "mainEntity": {
                "@type": "ItemList",
                "numberOfItems": len(items),
                "itemListElement": _list_elements(site, items, pager),
            },
        }
    )
