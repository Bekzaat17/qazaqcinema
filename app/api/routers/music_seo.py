"""Публичные SSR-страницы музыки для Google — как страницы фильмов, основной вход извне.

`/music` — общая, `/music/<id>-<slug>` — трек, `/music/artist/<slug>` — исполнитель,
`/music/playlist/<код>` — открытый всем плейлист. Кнопка ведёт в бота через `start=`
(`seo-t_42`): человек оказывается в чате, бот отвечает кнопкой в Mini App, и присланные
песни лежат ровно там, откуда он слушает (та же причина, что у `movie_start_url`).

Ни одна часть не требует JS: страницы существуют для краулера и человека из поиска.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.api.paging import page_gate
from app.application.services.music_catalog_service import CollectionView, MusicCatalogService
from app.application.services.playlist_service import PlaylistService
from app.config.music import ALL_MIXES
from app.config.settings import AppConfig
from app.domain.music import seo as music_seo
from app.domain.music.playlist import Playlist
from app.domain.music.seo import (
    ARTISTS_PAGE_SIZE,
    ARTISTS_PATH,
    MIXES_PATH,
    MUSIC_PATH,
    PLAYLISTS_PAGE_SIZE,
    PLAYLISTS_PATH,
    SONGS_PAGE_SIZE,
    SONGS_PATH,
    artist_alias,
    artist_description,
    artist_key_from_slug,
    artist_path,
    artist_slug,
    artist_title_tag,
    canonical_artists,
    clock,
    collection_keywords,
    cover_gradient,
    initials,
    iso_duration,
    mix_path,
    music_keywords,
    music_title,
    playlist_path,
    track_description,
    track_id_from_slug,
    track_keywords,
    track_path,
    track_title_tag,
)
from app.domain.music.track import Track, track_key
from app.domain.seo.pagination import Pagination, paginate

_TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))
_INDEX_SHELF = 30
_INDEX_ARTISTS = 60
_INDEX_PLAYLISTS = 24
_CACHE = {"Cache-Control": "public, max-age=600"}
_SEARCH_LIMIT = 50
_SEARCH_MAX = 100

router = APIRouter(tags=["seo"], route_class=DishkaRoute, include_in_schema=False)


@dataclass(frozen=True, slots=True)
class _TrackView:
    """Трек для шаблона: подписи, адреса и цвет плитки посчитаны заранее."""

    id: int
    title: str
    performer: str
    path: str
    artist_path: str
    clock: str
    gradient: str
    initials: str


@dataclass(frozen=True, slots=True)
class _Tile:
    """Плитка подборки: как обложка плейлиста в Mini App, только ссылкой."""

    title: str
    subtitle: str
    path: str
    gradient: str
    count: int


@dataclass(frozen=True, slots=True)
class _Block:
    title: str
    tracks: list[_TrackView]
    links: list[tuple[str, str]]
    tiles: tuple[_Tile, ...] = ()
    # «Барлығы →»: блок на главной — витрина, полный список живёт на своей странице.
    more: tuple[str, str] | None = None


# Разделы музыки — строка навигации под шапкой на каждой списочной странице. Это и путь
# человеку, и перелинковка для краулера: с любой страницы раздела видны все списки.
_SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("home", "Басты", MUSIC_PATH),
    ("songs", "Барлық әндер", SONGS_PATH),
    ("mixes", "Жанрлар", MIXES_PATH),
    ("artists", "Орындаушылар", ARTISTS_PATH),
    ("playlists", "Плейлистер", PLAYLISTS_PATH),
)
_MUSIC_GRADIENT = "linear-gradient(135deg, #7c3aed, #f472b6)"
_TITLE_MAX = 70


def _tile(view: CollectionView) -> _Tile:
    c = view.collection
    return _Tile(c.title, c.subtitle, mix_path(c.key), cover_gradient(c.title),
                 len(view.tracks))


def _nav(active: str) -> list[tuple[str, str, bool]]:
    return [(label, path, key == active) for key, label, path in _SECTIONS]


def _pager(path: str, page: int, total: int, size: int) -> Pagination:
    """Пагинация среза; страница за последней — 404 (пустых не отдаём)."""
    pager = paginate(path=path, page=page, total=total, size=size)
    if page > pager.pages:
        raise HTTPException(status_code=404, detail="page out of range")
    return pager


def _view(track: Track) -> _TrackView:
    assert track.id is not None
    return _TrackView(
        id=track.id,
        title=track.title,
        performer=track.performer,
        path=track_path(track.id, track.performer, track.title),
        artist_path=artist_path(track.performer) if artist_slug(track.performer) else ARTISTS_PATH,
        clock=clock(track.duration_sec),
        gradient=cover_gradient(f"{track.performer}{track.title}"),
        initials=initials(track.performer or track.title),
    )


def _views(tracks: list[Track]) -> list[_TrackView]:
    return [_view(t) for t in tracks if t.id is not None]


def _script(data: Mapping[str, object]) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _bot(config: AppConfig) -> str:
    return config.bot.username.lstrip("@")


def _site(config: AppConfig) -> str:
    return config.public_origin.rstrip("/")


def _recording(site: str, track: Track) -> dict[str, object]:
    assert track.id is not None
    url = f"{site}{track_path(track.id, track.performer, track.title)}"
    artist = {"@type": "MusicGroup", "name": track.performer}
    if alias := artist_alias(track.performer):
        artist["alternateName"] = alias
    if artist_slug(track.performer):
        artist_url = f"{site}{artist_path(track.performer)}"
        artist.update({"url": artist_url, "@id": f"{artist_url}#artist"})
    return {
        "@id": f"{url}#recording",
        "@type": "MusicRecording",
        "name": track.title,
        "url": url,
        "duration": iso_duration(track.duration_sec),
        "byArtist": artist,
    }


def _base_context(request: Request, config: AppConfig) -> dict[str, object]:
    # `section` переключает шапку `base.html` на QazaqMusic и поиск по песням.
    return {
        "request": request,
        "site_url": _site(config),
        "bot_username": _bot(config),
        "section": "music",
        "default_robots": "index, follow" if music_seo.IN_SEARCH else music_seo.ROBOTS_HIDDEN,
    }


def _list_page(
    request: Request,
    config: AppConfig,
    meta: dict[str, object],
    blocks: list[_Block],
    *,
    pager: Pagination | None = None,
    cache: bool = True,
) -> Response:
    """Отрисовать `music_list.html`: пустые блоки выкидываем здесь, а не в каждом роутере."""
    return _TEMPLATES.TemplateResponse(
        request,
        "music_list.html",
        {
            **_base_context(request, config),
            "meta": meta,
            "blocks": [b for b in blocks if b.tracks or b.links or b.tiles],
            "pager": pager,
        },
        headers=_CACHE if cache else None,
    )


def _list_meta(
    config: AppConfig,
    *,
    title: str,
    description: str,
    path: str,
    heading: str,
    subtitle: str,
    crumbs: list[tuple[str, str | None]],
    jsonld: Mapping[str, object],
    nav: str,
    pager: Pagination | None = None,
    robots: str | None = None,
    gradient: str = _MUSIC_GRADIENT,
    initials_: str = "♪",
) -> dict[str, object]:
    """Мета списочной страницы. Номер страницы входит в title и canonical: страница 2+
    канонична сама себе (иначе её песни выпали бы из индекса) — правило `pagination`."""
    suffix = pager.title_suffix if pager else ""
    tail = f"{suffix} | QazaqMusic"
    canonical = f"{_site(config)}{path}{pager.canonical_suffix if pager else ''}"
    meta: dict[str, object] = {
        # Режем саму фразу, а не хвост: номер страницы обязан уцелеть, иначе у всех
        # страниц списка один заголовок — дубли.
        "title": f"{title[: _TITLE_MAX - len(tail)]}{tail}",
        "description": f"{description[:160 - len(suffix)]}{suffix}",
        "keywords": music_keywords(heading, title, "QazaqMusic"),
        "canonical": canonical,
        "og_type": "website",
        "heading": f"{heading}{suffix}",
        "subtitle": subtitle,
        "telegram_url": f"https://t.me/{_bot(config)}?start=seo-music",
        "gradient": gradient,
        "initials": initials_,
        "crumbs": crumbs,
        "jsonld": _script(jsonld),
        "nav": _nav(nav),
    }
    if robots:
        meta["robots"] = robots
    return meta


@router.get(MUSIC_PATH, response_class=HTMLResponse)
async def music_index(
    request: Request,
    music: FromDishka[MusicCatalogService],
    playlists: FromDishka[PlaylistService],
    config: FromDishka[AppConfig],
) -> Response:
    site = _site(config)
    home = await music.home()
    performers = await music.performers(_INDEX_ARTISTS)
    public = await playlists.list_public(_INDEX_PLAYLISTS)
    heading = "Қазақша әндер — Telegram-да тегін тыңдау"
    description = (
        "Қазақша және әлемдік әндер: тыңдаушылар өздері толтыратын каталог. Telegram-да тегін "
        "тыңдаңыз, плейлист жинаңыз. Казахские песни слушать онлайн бесплатно в Telegram."
    )[:160]
    mixes = await music.mixes(ALL_MIXES)
    blocks = [
        _Block("Жанрлар мен подборкалар", [], [], tuple(_tile(v) for v in mixes if v.tracks),
               ("Барлық жанрлар", MIXES_PATH)),
        _Block("Танымал әндер", _views(home.popular[:_INDEX_SHELF]), []),
        _Block("Жаңа қосылған", _views(home.recent[:_INDEX_SHELF]), [],
               more=("Барлық әндер", SONGS_PATH)),
        _Block(
            "Орындаушылар",
            [],
            [(f"{name} · {count}", artist_path(name)) for name, count in performers],
            more=("Барлық орындаушылар", ARTISTS_PATH),
        ),
        _Block(
            "Тыңдаушылардың плейлистері",
            [],
            [(f"{p.title} · {p.track_count} ән", playlist_path(p.share_code)) for p in public],
            more=("Барлық плейлистер", PLAYLISTS_PATH),
        ),
    ]
    jsonld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "QazaqMusic",
        "headline": heading,
        "isPartOf": {"@id": f"{site}/#site"},
        "inLanguage": ["kk", "ru"],
        "url": f"{site}{MUSIC_PATH}",
        "description": description,
        "hasPart": [_recording(site, t) for t in home.popular[:_INDEX_SHELF] if t.id is not None],
    }
    meta = _list_meta(
        config,
        title="Қазақша әндер тыңдау — казахские песни слушать",
        description=description,
        path=MUSIC_PATH,
        heading=heading,
        subtitle="Әнді басыңыз — ол Telegram-да ойнайды. Жоқ әнді ботқа жіберіп, бәріне ашыңыз.",
        crumbs=[("Музыка", None)],
        jsonld=jsonld,
        nav="home",
    )
    meta["music_home"] = True
    return _list_page(request, config, meta, blocks)


@router.get(SONGS_PATH, response_class=HTMLResponse)
async def songs_page(
    request: Request,
    music: FromDishka[MusicCatalogService],
    config: FromDishka[AppConfig],
    page: int = Query(1),
) -> Response:
    """Весь каталог песен постранично — по нему краулер доходит до каждого трека."""
    if (redirect := page_gate(request, SONGS_PATH, page)) is not None:
        return redirect
    found = await music.songs_page(page, SONGS_PAGE_SIZE)
    pager = _pager(SONGS_PATH, page, found.total, SONGS_PAGE_SIZE)
    site = _site(config)
    jsonld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "Барлық әндер",
        "url": f"{site}{SONGS_PATH}{pager.canonical_suffix}",
        "hasPart": [_recording(site, t) for t in found.items if t.id is not None],
    }
    meta = _list_meta(
        config,
        title="Барлық әндер — қазақша әндер тізімі, слушать",
        description=(
            f"QazaqMusic каталогындағы {found.total} ән: қазақша, орысша және шетелдік. "
            "Telegram-да тегін тыңдаңыз. Все песни слушать онлайн."
        ),
        path=SONGS_PATH,
        heading="Барлық әндер",
        subtitle=f"{found.total} ән · жаңа қосылғандары жоғарыда",
        crumbs=[("Музыка", MUSIC_PATH), ("Барлық әндер", None)],
        jsonld=jsonld,
        nav="songs",
        pager=pager,
    )
    return _list_page(request, config, meta, [_Block("Әндер", _views(found.items), [])],
                      pager=pager)


@router.get(MIXES_PATH, response_class=HTMLResponse)
async def mixes_page(
    request: Request,
    music: FromDishka[MusicCatalogService],
    config: FromDishka[AppConfig],
) -> Response:
    """Все жанры и подборки плитками. Пустые (ни одной песни в каталоге) не показываем —
    их страница всё равно отдаёт 404."""
    views = [v for v in await music.mixes(ALL_MIXES) if v.tracks]
    site = _site(config)
    jsonld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "Жанрлар мен подборкалар",
        "url": f"{site}{MIXES_PATH}",
        "hasPart": [
            {"@type": "MusicPlaylist", "name": v.collection.title,
             "url": f"{site}{mix_path(v.collection.key)}", "numTracks": len(v.tracks)}
            for v in views
        ],
    }
    meta = _list_meta(
        config,
        title="Музыка жанрлары: рэп, поп, той әндері, K-Pop",
        description=(
            "Жанр мен көңіл-күй бойынша дайын плейлистер: қазақ хиттері, рэп, хип-хоп, той "
            "әндері, махаббат туралы, K-Pop, Қазақстан чарттары. Музыка по жанрам в Telegram."
        ),
        path=MIXES_PATH,
        heading="Жанрлар мен подборкалар",
        subtitle=f"{len(views)} дайын плейлист · каталогтан өзі жиналады",
        crumbs=[("Музыка", MUSIC_PATH), ("Жанрлар", None)],
        jsonld=jsonld,
        nav="mixes",
    )
    blocks = [_Block("Подборкалар", [], [], tuple(_tile(v) for v in views))]
    return _list_page(request, config, meta, blocks)


@router.get(ARTISTS_PATH, response_class=HTMLResponse)
async def artists_page(
    request: Request,
    music: FromDishka[MusicCatalogService],
    config: FromDishka[AppConfig],
    page: int = Query(1),
) -> Response:
    if (redirect := page_gate(request, ARTISTS_PATH, page)) is not None:
        return redirect
    found = await music.performers_page(page, ARTISTS_PAGE_SIZE)
    pager = _pager(ARTISTS_PATH, page, found.total, ARTISTS_PAGE_SIZE)
    site = _site(config)
    jsonld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "Орындаушылар",
        "url": f"{site}{ARTISTS_PATH}{pager.canonical_suffix}",
        "hasPart": [
            {"@type": "MusicGroup", "name": name, "url": f"{site}{artist_path(name)}"}
            for name, _count in found.items
        ],
    }
    meta = _list_meta(
        config,
        title="Орындаушылар — қазақ әншілері мен шетелдік жұлдыздар",
        description=(
            f"QazaqMusic-тегі {found.total} орындаушы: әр әншінің барлық әндері бір бетте. "
            "Исполнители — все песни слушать в Telegram."
        ),
        path=ARTISTS_PATH,
        heading="Орындаушылар",
        subtitle=f"{found.total} орындаушы · ән саны бойынша",
        crumbs=[("Музыка", MUSIC_PATH), ("Орындаушылар", None)],
        jsonld=jsonld,
        nav="artists",
        pager=pager,
    )
    links = [(f"{name} · {count}", artist_path(name)) for name, count in found.items]
    return _list_page(request, config, meta, [_Block("Орындаушылар", [], links)], pager=pager)


@router.get(PLAYLISTS_PATH, response_class=HTMLResponse)
async def playlists_page(
    request: Request,
    playlists: FromDishka[PlaylistService],
    config: FromDishka[AppConfig],
    page: int = Query(1),
) -> Response:
    """Открытые всем плейлисты слушателей. Пока их нет — страница живёт, но под `noindex`:
    пустой список — тонкая страница, а ссылка на неё из навигации должна вести не в 404."""
    if (redirect := page_gate(request, PLAYLISTS_PATH, page)) is not None:
        return redirect
    found = await playlists.public_page(page, PLAYLISTS_PAGE_SIZE)
    pager = _pager(PLAYLISTS_PATH, page, found.total, PLAYLISTS_PAGE_SIZE)
    site = _site(config)
    jsonld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "Тыңдаушылардың плейлистері",
        "url": f"{site}{PLAYLISTS_PATH}{pager.canonical_suffix}",
        "hasPart": [
            {"@type": "MusicPlaylist", "name": p.title, "numTracks": p.track_count,
             "url": f"{site}{playlist_path(p.share_code)}"}
            for p in found.items
        ],
    }
    meta = _list_meta(
        config,
        title="Тыңдаушылардың плейлистері — плейлисты слушать",
        description=(
            "Тыңдаушылар жинап, бәріне ашқан плейлистер: той, жол, жаттығу, көңіл-күй. "
            "Telegram-да тегін тыңдаңыз. Плейлисты слушать онлайн."
        ),
        path=PLAYLISTS_PATH,
        heading="Тыңдаушылардың плейлистері",
        subtitle=f"{found.total} плейлист" if found.total else "Әзірге ешкім бөліспеді",
        crumbs=[("Музыка", MUSIC_PATH), ("Плейлистер", None)],
        jsonld=jsonld,
        nav="playlists",
        pager=pager,
        robots=None if found.total else "noindex, follow",
    )
    meta["empty_hint"] = (
        "Ботта плейлист жинап, «Бәріне көрсету» батырмасын басыңыз — ол осы бетте шығады."
    )
    links = [(f"{p.title} · {p.track_count} ән", playlist_path(p.share_code)) for p in found.items]
    return _list_page(request, config, meta, [_Block("Плейлистер", [], links)], pager=pager)


@router.get(f"{MUSIC_PATH}/mix/{{key}}", response_class=HTMLResponse)
async def mix_page(
    key: str,
    request: Request,
    music: FromDishka[MusicCatalogService],
    config: FromDishka[AppConfig],
) -> Response:
    mix = next((item for item in ALL_MIXES if item.key == key), None)
    if mix is None:
        raise HTTPException(status_code=404, detail="mix not found")
    tracks = (await music.mixes((mix,)))[0].tracks
    if not tracks:
        raise HTTPException(status_code=404, detail="mix empty")
    site = _site(config)
    canonical = site + mix_path(key)
    names = ", ".join(list(dict.fromkeys(t.performer for t in tracks))[:4])
    description = (
        f"{mix.title} — {mix.subtitle}. {names}. "
        f"Telegram-да тегін тыңдаңыз. Слушать плейлист в Telegram."
    )[:160]
    meta = {
        "keywords": collection_keywords(mix.title, (t.performer for t in tracks)),
        "title": f"{mix.title} — {mix.subtitle} | QazaqMusic",
        "description": description,
        "heading": mix.title,
        "subtitle": f"{mix.subtitle} · {len(tracks)} ән",
        "canonical": canonical,
        "og_type": "music.playlist",
        "gradient": cover_gradient(mix.title),
        "initials": initials(mix.title),
        "telegram_url": f"https://t.me/{_bot(config)}?start=seo-t_{tracks[0].id}",
        "cta": "Бірінші әнді тыңдау",
        "crumbs": [("Музыка", MUSIC_PATH), (mix.title, None)],
        "nav": _nav("mixes"),
        "jsonld": _script({
            "@context": "https://schema.org", "@type": "MusicPlaylist",
            "name": mix.title, "url": canonical, "description": description,
            "numTracks": len(tracks), "track": [_recording(site, t) for t in tracks],
        }),
    }
    artists = canonical_artists((t.performer, 1) for t in tracks)
    links = [(name, artist_path(name)) for name, _ in artists]
    blocks = [_Block("Әндер", _views(tracks), []), _Block("Орындаушылар", [], links)]
    return _TEMPLATES.TemplateResponse(
        request, "music_list.html",
        {**_base_context(request, config), "meta": meta, "blocks": blocks},
        headers=_CACHE,
    )


@router.get(f"{MUSIC_PATH}/artist/{{slug}}", response_class=HTMLResponse)
async def artist_page(
    slug: str,
    request: Request,
    music: FromDishka[MusicCatalogService],
    config: FromDishka[AppConfig],
) -> Response:
    # Старое написание из Search Console. Для остальных имён сохраняем точный поиск.
    lookup = "toregali-toreali" if slug == "toregali-torali" else slug
    page = await music.artist(artist_key_from_slug(lookup))
    if page is None:
        raise HTTPException(status_code=404, detail="artist not found")
    canonical_slug = artist_slug(page.name)
    if slug != canonical_slug:
        return RedirectResponse(url=artist_path(page.name), status_code=301)
    site = _site(config)
    count = len(page.tracks)
    url = f"{site}{artist_path(page.name)}"
    titles = list(dict.fromkeys(t.title for t in page.tracks))[:3]
    alias = artist_alias(page.name)
    description = artist_description(page.name, count, titles)
    jsonld = {
        "@context": "https://schema.org",
        "@type": "MusicGroup",
        "@id": f"{url}#artist",
        "name": page.name,
        **({"alternateName": alias} if alias else {}),
        "url": url,
        "description": description,
        "track": [_recording(site, t) for t in page.tracks],
    }
    meta = {
        "title": artist_title_tag(page.name, count),
        "alias": alias,
        "description": description,
        "keywords": music_keywords(
            page.name, alias, f"{page.name} әндері", f"песни {page.name}",
            *(f"{page.name} {title}" for title in titles), "QazaqMusic",
        ),
        "artist_name": page.name,
        "duration": clock(sum(t.duration_sec for t in page.tracks)),
        "canonical": url,
        "og_type": "music.musician",
        "heading": f"{page.name} — әндері",
        "subtitle": f"{count} ән · Telegram-да тегін тыңдау",
        "telegram_url": f"https://t.me/{_bot(config)}?start=seo-music",
        "gradient": cover_gradient(page.name),
        "initials": initials(page.name),
        "crumbs": [("Музыка", MUSIC_PATH), ("Орындаушылар", ARTISTS_PATH), (page.name, None)],
        "nav": _nav("artists"),
        "jsonld": _script(jsonld),
    }
    blocks = [_Block("Әндері", _views(page.tracks), [])]
    if count == 1 and page.tracks[0].id is not None:
        single = page.tracks[0]
        meta["telegram_url"] = f"https://t.me/{_bot(config)}?start=seo-t_{single.id}"
        meta["cta"] = f"«{single.title}» әнін тыңдау"
        details = await music.details(page.tracks[0].id)
        if details and details.similar:
            blocks.append(_Block("Тағы тыңдаңыз", _views(details.similar), []))
    return _TEMPLATES.TemplateResponse(
        request,
        "music_list.html",
        {**_base_context(request, config), "meta": meta, "blocks": blocks},
        headers=_CACHE,
    )


@router.get(f"{MUSIC_PATH}/playlist/{{code}}", response_class=HTMLResponse)
async def playlist_page(
    code: str,
    request: Request,
    playlists: FromDishka[PlaylistService],
    config: FromDishka[AppConfig],
) -> Response:
    if len(code) > 16:
        raise HTTPException(status_code=404, detail="playlist not found")
    view = await playlists.shared(code)
    # Индексируем только открытые всем: ссылка «для друга» — не публикация.
    if view is None or not view.playlist.is_public or not view.tracks:
        raise HTTPException(status_code=404, detail="playlist not found")
    site = _site(config)
    playlist: Playlist = view.playlist
    count = len(view.tracks)
    jsonld = {
        "@context": "https://schema.org",
        "@type": "MusicPlaylist",
        "name": playlist.title,
        "url": f"{site}{playlist_path(playlist.share_code)}",
        "numTracks": count,
        "track": [_recording(site, t) for t in view.tracks],
    }
    performers = list(dict.fromkeys(t.performer for t in view.tracks))[:4]
    description = (
        f"«{playlist.title}» плейлисі: {count} ән — {', '.join(performers)}. "
        "Telegram-да тегін тыңдаңыз. Плейлист слушать онлайн."
    )[:160]
    meta = {
        "keywords": collection_keywords(playlist.title, performers),
        "title": music_title(f"«{playlist.title}»", f" плейлисі — {count} ән тыңдау"),
        "description": description,
        "canonical": f"{site}{playlist_path(playlist.share_code)}",
        "og_type": "music.playlist",
        "heading": playlist.title,
        "subtitle": f"Тыңдаушы плейлисі · {count} ән",
        "telegram_url": f"https://t.me/{_bot(config)}?start=seo-pl_{playlist.share_code}",
        "gradient": cover_gradient(playlist.title),
        "initials": "♪",
        "crumbs": [("Музыка", MUSIC_PATH), ("Плейлистер", PLAYLISTS_PATH), (playlist.title, None)],
        "nav": _nav("playlists"),
        "jsonld": _script(jsonld),
    }
    links = [(name, artist_path(name)) for name, _ in canonical_artists(
        (t.performer, 1) for t in view.tracks
    )]
    blocks = [_Block("Әндер", _views(view.tracks), []), _Block("Орындаушылар", [], links)]
    return _TEMPLATES.TemplateResponse(
        request,
        "music_list.html",
        {**_base_context(request, config), "meta": meta, "blocks": blocks},
        headers=_CACHE,
    )


@router.get(f"{MUSIC_PATH}/search", response_class=HTMLResponse)
async def search_page(
    request: Request,
    music: FromDishka[MusicCatalogService],
    config: FromDishka[AppConfig],
    q: str = "",
) -> Response:
    """Поиск песен из шапки. `noindex, follow` доступен краулеру: страницы результатов
    Google индексировать не советует, а ссылки с них на треки пусть обходит.

    Ищет тем же ключом, что Mini App: «кайрат», «Qairat» и «Қайрат» — одно и то же.
    """
    query = " ".join(q.split())[:_SEARCH_MAX]
    if not query:
        return RedirectResponse(url=MUSIC_PATH, status_code=302)
    found = await music.search(query, _SEARCH_LIMIT, 0)
    site = _site(config)
    bot = _bot(config)
    meta = {
        "title": music_title(f"«{query}»", " — ән іздеу"),
        "description": f"«{query}» бойынша табылған әндер — Telegram-да тегін тыңдау.",
        "canonical": f"{site}{MUSIC_PATH}",
        "robots": "noindex, follow",
        "og_type": "website",
        "heading": f"«{query}»",
        "subtitle": f"{len(found)} ән табылды" if found else "Әзірге табылмады",
        "telegram_url": f"https://t.me/{bot}?start=seo-music",
        "gradient": "linear-gradient(135deg, #7c3aed, #f472b6)",
        "initials": "🔍",
        "crumbs": [("Музыка", MUSIC_PATH), ("Іздеу", None)],
        "jsonld": _script({"@context": "https://schema.org", "@type": "SearchResultsPage"}),
        "empty_hint": (
            "Бұл ән каталогта әзірге жоқ. Оны Telegram-нан тауып, ботқа қайта жіберіңіз — "
            "ән бірден бәріне ашылады. Немесе ботта сұраныс қалдырыңыз."
        ),
    }
    blocks = [_Block("Табылған әндер", _views(found), [])] if found else []
    return _TEMPLATES.TemplateResponse(
        request,
        "music_list.html",
        {**_base_context(request, config), "meta": meta, "blocks": blocks, "query": query},
    )


@router.get(f"{MUSIC_PATH}/{{slug}}", response_class=HTMLResponse)
async def track_page(
    slug: str,
    request: Request,
    music: FromDishka[MusicCatalogService],
    config: FromDishka[AppConfig],
) -> Response:
    # После переимпорта id 296 принадлежит Alessia Cara. Для прежней ссылки
    # доступен только ремикс, поэтому переход временный и только по полному адресу.
    if slug == "296-toregali-torali-mening-tolqynym":
        return RedirectResponse(
            url="/music/658-toregali-toreali-mening-tolqynym-remix", status_code=302
        )
    track_id = track_id_from_slug(slug)
    details = await music.details(track_id) if track_id is not None else None
    if details is None:
        raise HTTPException(status_code=404, detail="track not found")
    track = details.track
    assert track.id is not None
    canonical = track_path(track.id, track.performer, track.title)
    if f"{MUSIC_PATH}/{slug}" != canonical:
        # Старый хвост (переименовали) или голый id → один адрес на трек.
        return RedirectResponse(url=canonical, status_code=301)
    site = _site(config)
    telegram_url = f"https://t.me/{_bot(config)}?start=seo-t_{track.id}"
    description = track_description(
        track.performer, track.title, details.stats.listeners, track.duration_sec
    )
    jsonld = {
        "@context": "https://schema.org",
        **_recording(site, track),
        "description": description,
        "potentialAction": {"@type": "ListenAction", "target": telegram_url},
    }
    meta = {
        "title": track_title_tag(track.performer, track.title),
        "description": description,
        "keywords": track_keywords(track.performer, track.title),
        "alias": artist_alias(track.performer),
        "canonical": f"{site}{canonical}",
        "telegram_url": telegram_url,
        "jsonld": _script(jsonld),
    }
    song_key = track_key(track.performer, track.title)
    related = [
        (mix.title, mix_path(mix.key)) for mix in ALL_MIXES if song_key in mix.keys
    ]
    playlists = [
        {"title": p.title, "count": p.track_count, "path": playlist_path(p.share_code)}
        for p in details.playlists
    ]
    return _TEMPLATES.TemplateResponse(
        request,
        "music_track.html",
        {
            **_base_context(request, config),
            "meta": meta,
            "track": _view(track),
            "stats": details.stats,
            "by_artist": _views(details.by_artist),
            "similar": _views(details.similar),
            "playlists": playlists,
            "related_mixes": related,
        },
        headers=_CACHE,
    )
