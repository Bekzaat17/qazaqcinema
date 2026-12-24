"""SEO-шаблоны музыки собираются и экранируют пользовательские названия."""

from __future__ import annotations

from app.api.routers.music_seo import _TEMPLATES, _Block, _nav, _Tile, _view
from app.application.ports.music import TrackStats
from app.domain.music.track import Track
from app.domain.seo.pagination import paginate


def _track(track_id: int, title: str, performer: str) -> Track:
    return Track(
        id=track_id, title=title, performer=performer, duration_sec=214,
        telegram_file_id="f", file_unique_id=f"u{track_id}", uploader_id=1,
    )


def _base() -> dict[str, object]:
    return {"site_url": "https://qazaqcinema.kz", "bot_username": "qazaqcinema_bot"}


def test_track_page_renders_cta_stats_and_escapes_titles() -> None:
    html = _TEMPLATES.get_template("music_track.html").render(
        **_base(),
        meta={
            "title": "t", "description": "d", "canonical": "https://x/music/1",
            "telegram_url": "https://t.me/qazaqcinema_bot?start=seo-t_1", "jsonld": "{}",
        },
        track=_view(_track(1, "<script>Ауру</script>", "Қайрат Нұртас")),
        stats=TrackStats(listeners=37, playlists=5, saves=12),
        by_artist=[_view(_track(2, "Сен", "Қайрат Нұртас"))],
        similar=[],
        playlists=[{"title": "Той", "count": 4, "path": "/music/playlist/abc12345"}],
    )
    assert "&lt;script&gt;Ауру" in html and "<script>Ауру" not in html
    assert "37 адам тыңдады" in html and "start=seo-t_1" in html
    assert "/music/artist/kairat-nurtas" in html and "/music/playlist/abc12345" in html


def test_list_page_renders_blocks_and_links() -> None:
    html = _TEMPLATES.get_template("music_list.html").render(
        **_base(),
        meta={
            "title": "t", "description": "d", "canonical": "c", "og_type": "website",
            "heading": "Қазақша әндер", "subtitle": "s", "telegram_url": "https://t.me/x",
            "gradient": "red", "initials": "♪", "crumbs": [("Музыка", None)], "jsonld": "{}",
        },
        blocks=[
            _Block("Танымал", [_view(_track(3, "Ауру", "Қайрат Нұртас"))], []),
            _Block("Орындаушылар", [], [("Қайрат Нұртас · 2", "/music/artist/kairat-nurtas")]),
        ],
    )
    assert "/music/3-qairat-nurtas-auru" in html and "Орындаушылар" in html


def test_music_pages_get_music_header_and_song_search() -> None:
    meta = {
        "title": "t", "description": "d", "canonical": "c", "og_type": "website",
        "heading": "h", "subtitle": "s", "telegram_url": "https://t.me/x",
        "gradient": "red", "initials": "♪", "crumbs": [], "jsonld": "{}",
        "robots": "noindex, follow", "empty_hint": "Бұл ән каталогта әзірге жоқ.",
    }
    html = _TEMPLATES.get_template("music_list.html").render(
        **_base(), section="music", meta=meta, blocks=[], query="кайрат"
    )
    assert 'action="/music/search"' in html and "Qazaq<i>Music</i>" in html
    assert 'value="кайрат"' in html and 'content="noindex, follow"' in html
    assert "Бұл ән каталогта әзірге жоқ." in html
    assert 'action="/catalog"' not in html


async def test_public_mix_and_sitemap_match_visible_catalog() -> None:
    import json
    import re
    from unittest.mock import AsyncMock

    import pytest
    from app.api.routers.music_seo import mix_page
    from app.api.routers.public_seo import _music_entries
    from app.application.services.music_catalog_service import CollectionView
    from app.config.settings import AppConfig
    from app.domain.music.collections import MIXES
    from fastapi import HTTPException, Request

    request = Request({"type": "http", "method": "GET", "path": "/music/mix/vip_qazaq"})
    config = AppConfig(public_origin="https://example.org")
    track = _track(71, "Аэропорт", "Sadraddin")
    music = AsyncMock()
    music.all_tracks.return_value = [track]
    music.performers.return_value = []
    music.mixes.return_value = [CollectionView(MIXES[0], [track])]
    playlists = AsyncMock()
    playlists.list_public.return_value = []
    xml = "".join(await _music_entries("https://example.org", music, playlists))
    assert "/music/mix/vip_qazaq" in xml and "/music/mix/rap" not in xml
    page = await mix_page("vip_qazaq", request, music, config)
    html = bytes(page.body).decode()
    assert 'rel="canonical" href="https://example.org/music/mix/vip_qazaq"' in html
    assert "start=seo-t_71" in html and "/music/71-sadraddin-aeroport" in html
    data = json.loads(re.search(r'application/ld\+json">(.+?)</script>', html)[1])
    assert data["@type"] == "MusicPlaylist" and data["numTracks"] == 1
    assert data["track"][0]["name"] == "Аэропорт"
    crumbs = json.loads(re.findall(r'application/ld\+json">(.+?)</script>', html, re.S)[1])
    assert crumbs["@type"] == "BreadcrumbList"
    assert crumbs["itemListElement"][0]["item"] == "https://example.org/music"
    assert crumbs["itemListElement"][1]["name"] == "VIP Қазақ"
    music.mixes.return_value = [CollectionView(MIXES[0], [])]
    with pytest.raises(HTTPException) as error:
        await mix_page("vip_qazaq", request, music, config)
    assert error.value.status_code == 404


def test_list_page_renders_section_nav_genre_tiles_more_link_and_pager() -> None:
    meta = {
        "title": "t", "description": "d", "canonical": "c", "og_type": "website",
        "heading": "Барлық әндер", "subtitle": "s", "telegram_url": "https://t.me/x",
        "gradient": "red", "initials": "♪", "crumbs": [], "jsonld": "{}",
        "nav": _nav("songs"),
    }
    tile = _Tile("Рэп", "Miyagi", "/music/mix/rap", "red", 20)
    html = _TEMPLATES.get_template("music_list.html").render(
        **_base(), section="music", meta=meta,
        blocks=[
            _Block("Жанрлар", [], [], (tile,), ("Барлық жанрлар", "/music/mixes")),
            _Block("Әндер", [_view(_track(5, "Ауру", "Қайрат Нұртас"))], []),
        ],
        pager=paginate(path="/music/songs", page=2, total=120, size=50),
    )
    assert 'href="/music/songs" aria-current="page"' in html
    assert 'href="/music/artists"' in html and 'href="/music/playlists"' in html
    assert 'href="/music/mix/rap"' in html and "20 ән" in html
    assert 'href="/music/mixes">Барлық жанрлар →' in html
    assert 'href="/music/songs?page=3" rel="next"' in html
    assert 'href="/music/songs" rel="prev"' in html


def test_footer_groups_links_by_section_and_puts_current_section_first() -> None:
    meta = {
        "title": "t", "description": "d", "canonical": "c", "og_type": "website",
        "heading": "h", "subtitle": "s", "telegram_url": "https://t.me/x",
        "gradient": "red", "initials": "♪", "crumbs": [], "jsonld": "{}",
    }
    template = _TEMPLATES.get_template("music_list.html")
    music = template.render(**_base(), section="music", meta=meta, blocks=[])
    cinema = template.render(**_base(), section="", meta=meta, blocks=[])
    footer = music[music.index('<footer class="site">'):]
    assert footer.index("/music/songs") < footer.index("/catalog/new")
    assert "© QazaqMusic" in footer and "start=seo-music" in footer
    footer = cinema[cinema.index('<footer class="site">'):]
    assert footer.index("/catalog/new") < footer.index("/music/songs")
    assert "© QazaqCinema" in footer


async def test_artist_aliases_merge_before_pagination_and_sitemap() -> None:
    from unittest.mock import AsyncMock
    from xml.etree import ElementTree

    from app.api.routers.public_seo import _music_entries
    from app.application.services.music_catalog_service import MusicCatalogService

    repo = AsyncMock()
    repo.performers.return_value = [
        ("MOT", 1), ("Sadraddin", 2), ("Мот", 2), ("!!!", 1),
    ]
    music = MusicCatalogService(repo, *(AsyncMock() for _ in range(6)))
    assert await music.performers(1) == [("Мот", 3)]
    second = await music.performers_page(2, 1)
    assert second.total == 2
    assert second.items == [("Sadraddin", 2)]

    repo.list_all.return_value = [
        _track(1, "One", "Мот"), _track(2, "Two", "MOT"), _track(3, "Three", "!!!"),
    ]
    playlists = AsyncMock()
    playlists.list_public.return_value = []
    entries = await _music_entries("https://example.org", music, playlists)
    urls = [ElementTree.fromstring(entry).findtext("loc") for entry in entries]
    assert len(urls) == len(set(urls))
    assert urls.count("https://example.org/music/artist/mot") == 1
    assert "https://example.org/music/artist/" not in urls
    assert any(url and "/music/2-" in url for url in urls)


async def test_music_index_has_public_discovery_links_and_answers() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.routers.music_seo import music_index
    from app.config.settings import AppConfig
    from fastapi import Request

    music = AsyncMock()
    music.home.return_value = SimpleNamespace(popular=[], recent=[])
    music.performers.return_value = []
    music.mixes.return_value = []
    playlists = AsyncMock()
    playlists.list_public.return_value = []
    response = await music_index(
        Request({"type": "http", "method": "GET", "path": "/music"}),
        music, playlists, AppConfig(public_origin="https://example.org"),
    )
    html = bytes(response.body).decode()
    assert 'rel="canonical" href="https://example.org/music"' in html
    # Индексацию музыки решает один переключатель, и страница обязана ему следовать.
    from app.domain.music import seo as music_seo

    assert ("noindex" in html) is not music_seo.IN_SEARCH
    assert "QazaqMusic қалай жұмыс істейді?" in html
    assert 'href="/music/artists"' in html and 'href="/music/mixes"' in html


async def test_music_metadata_artist_and_track_links(monkeypatch) -> None:
    import json
    import re
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.routers.music_seo import artist_page, track_page
    from app.config.settings import AppConfig
    from app.domain.music import seo
    from app.domain.music.seo import track_path
    from fastapi import Request

    monkeypatch.setattr(seo, "IN_SEARCH", True)
    config = AppConfig(public_origin="https://example.org")
    request = Request({"type": "http", "method": "GET", "path": "/music"})
    song = _track(17, 'Ауру "Live" <demo>', "Қайрат Нұртас")
    other = _track(18, "Сен", song.performer)
    music = AsyncMock()
    music.artist.return_value = SimpleNamespace(name=song.performer, tracks=[song, other])
    music.details.return_value = SimpleNamespace(
        track=song, stats=TrackStats(listeners=10, playlists=0, saves=0),
        by_artist=[other], similar=[], playlists=[],
    )
    slug = track_path(17, song.performer, song.title).split("/")[-1]
    track = bytes((await track_page(slug, request, music, config)).body).decode()
    artist = bytes((await artist_page("kairat-nurtas", request, music, config)).body).decode()
    for html in (track, artist):
        assert html.count('name="keywords"') == 1
        assert 'Ауру &#34;Live&#34; &lt;demo&gt;' in html
        assert "<demo>" not in html and "noindex" not in html
        assert 'href="/music/18-qairat-nurtas-sen"' in html
    assert "3:34" in track and "7:08" in artist
    assert "песни Қайрат Нұртас" in artist
    assert 'href="/music/artist/kairat-nurtas">Қайрат Нұртас</a>' in track
    pattern = r'application/ld\+json">(.+?)</script>'
    recording = json.loads(re.findall(pattern, track)[0])
    group = json.loads(re.findall(pattern, artist)[0])
    assert recording["byArtist"]["@id"] == group["@id"]
    assert group["alternateName"] == recording["byArtist"]["alternateName"] == "Kairat Nurtas"
    assert group["track"][0]["@id"] == recording["@id"]
    assert recording["duration"] == "PT3M34S"


async def test_split_maps_use_public_urls_and_latest_artist_date(monkeypatch) -> None:
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock
    from xml.etree import ElementTree

    from app.api.routers.public_seo import cinema_sitemap, music_sitemap, robots, sitemap
    from app.config.settings import AppConfig
    from app.domain.music import seo

    monkeypatch.setattr(seo, "IN_SEARCH", True)
    site = "https://example.org"
    config = AppConfig(public_origin=site)
    index = ElementTree.fromstring(bytes((await sitemap(config)).body))
    assert index.tag.endswith("}sitemapindex")
    assert [loc.text for loc in index.findall(".//{*}loc")] == [
        f"{site}/sitemap-cinema.xml", f"{site}/sitemap-music.xml",
    ]
    assert f"Sitemap: {site}/sitemap.xml" in bytes((await robots(config)).body).decode()
    catalog, music, playlists = AsyncMock(), AsyncMock(), AsyncMock()
    catalog.all_movies.return_value = []
    catalog.category_counts.return_value = []
    catalog.year_counts.return_value = {}
    songs = [_track(1, "One", "Мот"), _track(2, "Two", "MOT")]
    songs[0].created_at = datetime(2026, 1, 18, tzinfo=UTC)
    songs[1].created_at = datetime(2026, 1, 10, tzinfo=UTC)
    music.all_tracks.return_value = songs
    playlists.list_public.return_value = []
    cinema = await cinema_sitemap(catalog, AsyncMock(), config)
    songs_map = await music_sitemap(config, music, playlists)
    assert b"/music" not in bytes(cinema.body)
    assert b"/catalog" not in bytes(songs_map.body)
    root = ElementTree.fromstring(bytes(songs_map.body))
    items = {u.findtext("{*}loc"): u.findtext("{*}lastmod") for u in root}
    assert len(items) == len(root)
    assert items[f"{site}/music/artist/mot"] == "2026-01-18"
    assert items[f"{site}/music/2-mot-two"] == "2026-01-10"
    assert f"{site}/music/playlists" not in items


async def test_public_playlist_keywords_are_not_exposed_for_private_links() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import pytest
    from app.api.routers.music_seo import playlist_page
    from app.config.settings import AppConfig
    from app.domain.music.playlist import Playlist
    from fastapi import HTTPException, Request

    playlist = Playlist(owner_id=1, title="Той", share_code="abc12345")
    service = AsyncMock()
    service.shared.return_value = SimpleNamespace(
        playlist=playlist, tracks=[_track(1, "Ауру", "Қайрат Нұртас")],
    )
    config = AppConfig(public_origin="https://example.org")
    request = Request({"type": "http", "method": "GET", "path": "/music/playlist/abc12345"})
    with pytest.raises(HTTPException) as exc:
        await playlist_page(playlist.share_code, request, service, config)
    assert exc.value.status_code == 404
    playlist.is_public = True
    response = await playlist_page(playlist.share_code, request, service, config)
    html = bytes(response.body).decode()
    assert 'name="keywords" content="Той, Той әндері, плейлист Той, Қайрат Нұртас' in html
    assert 'href="/music/artist/kairat-nurtas"' in html


async def test_disabled_music_has_no_sitemap_or_artist_index(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import pytest
    from app.api.routers.music_seo import artist_page
    from app.api.routers.public_seo import music_sitemap, sitemap
    from app.config.settings import AppConfig
    from app.domain.music import seo
    from fastapi import HTTPException, Request

    monkeypatch.setattr(seo, "IN_SEARCH", False)
    config = AppConfig(public_origin="https://example.org")
    assert b"sitemap-music" not in bytes((await sitemap(config)).body)
    music = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await music_sitemap(config, music, AsyncMock())
    assert exc.value.status_code == 404
    music.artist.return_value = SimpleNamespace(name="MOT", tracks=[_track(1, "One", "MOT")])
    request = Request({"type": "http", "method": "GET", "path": "/music/artist/mot"})
    response = await artist_page("mot", request, music, config)
    assert 'name="robots" content="noindex, follow"' in bytes(response.body).decode()


async def test_old_music_links_do_not_send_listeners_to_an_unrelated_track() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.routers.music_seo import artist_page, track_page
    from app.config.settings import AppConfig
    from fastapi import Request

    config = AppConfig(public_origin="https://example.org")
    request = Request({"type": "http", "method": "GET", "path": "/music"})
    music = AsyncMock()
    music.artist.return_value = SimpleNamespace(name="Toregali Toreali")
    artist = await artist_page("toregali-torali", request, music, config)
    music.artist.assert_awaited_once_with("toregali toreali")
    assert artist.status_code == 301
    assert artist.headers["location"] == "/music/artist/toregali-toreali"

    old = await track_page("296-toregali-torali-mening-tolqynym", request, music, config)
    assert old.status_code == 302
    assert old.headers["location"] == "/music/658-toregali-toreali-mening-tolqynym-remix"
    music.details.assert_not_awaited()
    music.details.return_value = SimpleNamespace(track=_track(296, "Here", "Alessia Cara"))
    current = await track_page("296", request, music, config)
    assert current.status_code == 301
    assert current.headers["location"] == "/music/296-alessia-cara-here"
