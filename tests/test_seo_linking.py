"""Тесты перелинковки публичных SEO-страниц: ссылки на разделы и `lastmod` хабов.

Зачем это отдельным файлом: до появления разделов на весь сайт приходилась ОДНА хаб-страница,
а карточка фильма была тупиком (единственная ссылка вела назад в каталог). Проверяем именно
структуру связей.

Счётчики разделов роутер получает готовыми (один `GROUP BY` в БД → каноничный порядок в
`CatalogService.category_counts`), поэтому здесь проверяется только то, что делает сам
роутер: строит путь и не ведёт туда, где страницы нет. Подбор похожих ушёл в SQL — он
проверяется на живой базе (`test_repositories`).
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.api.routers.public_seo import _TEMPLATES, _CatalogItem, _category_links, _newest
from app.application.services.seo_service import SeoBuilder
from app.domain.catalog.categories import CATEGORIES
from app.domain.entities.movie import Movie
from app.domain.seo.hubs import category_hub
from app.domain.seo.pagination import paginate


def _dated(movie_id: int, created_at: datetime | None) -> Movie:
    movie = _movie(movie_id, ["disney"])
    movie.created_at = created_at
    return movie


def _movie(movie_id: int, categories: list[str], title: str = "Фильм") -> Movie:
    return Movie(
        title_kk=title,
        description="",
        categories=categories,
        poster_url=f"/posters/{movie_id}.jpg",
        telegram_file_id="FILEID",
        id=movie_id,
        created_at=datetime(2026, 8, 1, tzinfo=UTC),
    )


# ── навигация по разделам ─────────────────────────────────────────────────────
def test_category_link_path_points_to_landing_page() -> None:
    (link,) = _category_links([("fairytale", 3)])

    assert link.path == "/catalog/fairytale"
    assert link.count == 3
    assert link.category.title_kk == "Ертегілер"


def test_category_links_keep_the_order_they_came_in() -> None:
    """Каноничный порядок задаёт справочник (в сервисе) — роутер его не переставляет."""
    links = _category_links([("disney", 2), ("anime", 1), ("kids", 1)])

    assert [link.category.slug for link in links] == ["disney", "anime", "kids"]


def test_category_links_ignore_unknown_slug() -> None:
    """Категория, которой нет в справочнике, ссылки не получает — её некуда вести."""
    links = _category_links([("disney", 1), ("no-such-category", 5)])

    assert [link.category.slug for link in links] == ["disney"]


def test_category_links_are_empty_without_counts() -> None:
    """Пустых разделов в счётчиках не бывает: их отдаёт `GROUP BY` по живым строкам."""
    assert _category_links([]) == []


# ── lastmod страниц-хабов ─────────────────────────────────────────────────────
def test_newest_picks_latest_creation_date() -> None:
    """Хаб «изменился» тогда, когда в нём появился новый фильм."""
    movies = [
        _dated(1, datetime(2026, 7, 1, tzinfo=UTC)),
        _dated(2, datetime(2026, 8, 14, tzinfo=UTC)),
        _dated(3, datetime(2026, 8, 2, tzinfo=UTC)),
    ]

    assert _newest(movies) == "2026-08-14"


def test_newest_is_none_for_empty_set() -> None:
    """Без даты `_url_entry` просто не пишет <lastmod> — пустой тег был бы невалиден."""
    assert _newest([]) is None


def test_newest_ignores_movies_without_date() -> None:
    """created_at проставляет БД; до вставки он None и датой хаба быть не может."""
    movies = [_dated(1, None), _dated(2, datetime(2026, 8, 5, tzinfo=UTC))]

    assert _newest(movies) == "2026-08-05"


def test_newest_is_none_when_no_movie_has_date() -> None:
    assert _newest([_dated(1, None)]) is None


def test_hub_html_exposes_local_names_and_first_page_answers() -> None:
    builder = SeoBuilder("https://qazaqcinema.kz", "qazaqcinema_bot")
    movie = _movie(214, ["disney"], "Мұзды өлке 2")
    movie.title_ru = "Холодное сердце 2"
    item = _CatalogItem(movie, builder.movie_seo(movie))
    hub = category_hub(CATEGORIES["disney"])
    for page in (1, 2):
        pager = paginate(path=hub.path, page=page, total=50, size=48)
        meta = builder.hub_seo(hub, count=50, page_suffix=pager.title_suffix, movies=[movie])
        html = _TEMPLATES.get_template("hub.html").render(
            seo=meta, total=50, items=[item], pager=pager, disney=[item] if page == 1 else [],
            site_url="https://qazaqcinema.kz", bot_username="qazaqcinema_bot",
            site_jsonld=builder.site_jsonld(), jsonld="{}",
        )
        assert 'href="' + item.seo.path + '"' in html
        assert "Мұзды өлке 2</span>" in html
        assert ("FAQPage" in html) == (page == 1)
        assert (meta.faq[0].answer in html) == (page == 1)
        assert ("Disney мультфильмдері қазақша</h2>" in html) == (page == 1)


def test_catalog_page_description_and_year_navigation() -> None:
    builder = SeoBuilder("https://example.org", "test_bot")
    movie = _movie(42, ["disney"], "Мұзды өлке")
    pager = paginate(path="/catalog", page=2, total=60, size=48)
    html = _TEMPLATES.get_template("catalog.html").render(
        site_url="https://example.org", bot_username="test_bot", site_jsonld=builder.site_jsonld(),
        items=[_CatalogItem(movie, builder.movie_seo(movie))], pager=pager,
        years=[("2025", "/catalog/2025")], query="", robots="index, follow",
    )
    assert 'name="description" content="Қазақша кино, 2-бет. Мұзды өлке.' in html
    assert 'href="/catalog/2025">2025</a>' in html
    assert 'rel="canonical" href="https://example.org/catalog?page=2"' in html
    hub = builder.hub_seo(category_hub(CATEGORIES["disney"]), page_suffix=pager.title_suffix,
                          movies=[movie])
    assert "2-бет" in hub.description and "Мұзды өлке" in hub.description


async def test_search_placeholder_redirects_but_real_search_exposes_noindex() -> None:
    from unittest.mock import AsyncMock, Mock

    from app.api.routers.public_seo import catalog_page, robots
    from app.config.settings import AppConfig
    from fastapi import Request

    config = AppConfig(public_origin="https://example.org")
    request = Request({"type": "http", "method": "GET", "path": "/catalog"})
    catalog, seo = AsyncMock(), Mock()
    catalog.search_movies.return_value = []
    seo.site_jsonld.return_value = "{}"
    rules = bytes((await robots(config)).body).decode()
    assert "Disallow: /catalog" not in rules
    assert "Disallow: /api/" in rules and "Disallow: /tg/" in rules
    old = await catalog_page(request, catalog, seo, config, 1, "{search_term_string}")
    assert old.status_code == 301 and old.headers["location"] == "/catalog"
    catalog.search_movies.assert_not_awaited()
    result = await catalog_page(request, catalog, seo, config, 1, "Шрек")
    assert 'name="robots" content="noindex, follow"' in bytes(result.body).decode()


def test_movie_html_uses_one_poster_and_preserves_the_viewing_link() -> None:
    builder = SeoBuilder("https://example.org", "test_bot")
    movie = _movie(212, ["disney"], "Аңдар шаһары 2")
    movie.title_ru = "Зверополис 2"
    movie.year = 2025
    movie.description = "Джуди мен Ник <бірге>."
    meta = builder.movie_seo(movie)
    html = _TEMPLATES.get_template("movie.html").render(
        seo=meta, movie=movie, site_url="https://example.org",
        bot_username="test_bot", site_jsonld=builder.site_jsonld(),
    )
    assert html.count('property="og:image"') == 1
    assert 'property="og:image" content="https://example.org/posters/212.jpg"' in html
    assert 'href="https://t.me/test_bot?start=seo-m_212"' in html
    assert meta.note and meta.note.question in html
    assert "Джуди мен Ник &lt;бірге&gt;" in html
    assert "aggregateRating" not in html


def test_movie_page_shows_long_description_by_paragraphs() -> None:
    builder = SeoBuilder("https://example.org", "test_bot")
    movie = _movie(500, ["disney"], "Сынақ")
    movie.description = "Қысқа."
    movie.long_description = "Бірінші <b>.\n\nВторой абзац."
    html = _TEMPLATES.get_template("movie.html").render(
        seo=builder.movie_seo(movie), movie=movie, site_url="https://example.org",
        bot_username="test_bot", site_jsonld=builder.site_jsonld(),
    )
    assert "<p>Бірінші &lt;b&gt;.</p>" in html
    assert "<p>Второй абзац.</p>" in html
    assert "<p>Қысқа.</p>" not in html


async def test_home_block_links_to_newest_movies_and_stays_out_of_index() -> None:
    from unittest.mock import AsyncMock

    from app.api.routers.public_seo import home_new
    from fastapi import Request

    movie = _movie(247, ["disney"], "Барби <3 {{x}}")
    catalog = AsyncMock()
    catalog.seo_shelf.return_value = [movie]
    request = Request({"type": "http", "method": "GET", "path": "/home-new.html"})
    seo = SeoBuilder("https://example.org", "test_bot")
    page = await home_new(request, catalog, seo)
    html = bytes(page.body).decode()
    assert f'href="{seo.movie_seo(movie).path}"' in html
    assert 'href="/catalog/new"' in html
    assert "Барби &lt;3 &#123;&#123;x" in html
    assert "{{" not in html  # Caddy исполнил бы это как шаблон и уронил главную
    assert page.headers["X-Robots-Tag"] == "noindex"

    catalog.seo_shelf.return_value = []
    assert "<h2>" not in bytes((await home_new(request, catalog, seo)).body).decode()
