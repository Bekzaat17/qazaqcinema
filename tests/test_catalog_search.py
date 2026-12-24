from unittest.mock import AsyncMock, Mock

import pytest
from app.api.routers.catalog import search_movies
from app.api.schemas.movie import MovieSearchOut
from app.application.services.catalog_service import CatalogService
from app.domain.catalog.search import suggestion
from app.domain.entities.movie import Movie
from app.domain.music.seo import track_title_tag
from app.domain.music.track import AudioUpload, track_name

FIRST = Movie("Аңдар шаһары", "", [], "/p", "private", title_ru="Зверополис", id=211)
SECOND = Movie("Аңдар шаһары 2", "", [], "/p", "private", title_ru="Зверополис 2", id=212)


@pytest.mark.parametrize("query", ["андар шахары 2", "andar shahary 2", "зверполис 2"])
def test_right_sequel(query: str) -> None:
    hint = suggestion(query, [FIRST, SECOND])
    assert hint and hint.movie_id == 212
    assert suggestion(query, [FIRST]) is None


def test_no_false_hint() -> None:
    for query in ("зверополис", "Зверо", "Аңдар шаһары 2", "машина", "зверополис 3"):
        assert suggestion(query, [FIRST, SECOND]) is None


async def test_section() -> None:
    repo = AsyncMock()
    repo.list_page.return_value = ([FIRST], 1)
    catalog = CatalogService(repo, Mock())
    for query in ("казакша аниме", "qazaqsha anime", "анимэ"):
        items = await catalog.search_movies(query)
        assert repo.list_page.call_args.kwargs["categories"] == ["anime"]
        hint = suggestion(query, items)
        assert hint and hint.category == "anime"
    assert suggestion("аниме", items) is None
    assert suggestion("анимэ", []) is None


async def test_search_response() -> None:
    catalog = AsyncMock()
    catalog.search_movies.return_value = [FIRST, SECOND]
    legacy = await search_movies(catalog, "андар шахары", Mock())
    assert isinstance(legacy, list)
    result = await search_movies(catalog, "андар шахары", Mock(), True)
    assert isinstance(result, MovieSearchOut)
    assert result.suggestion == FIRST.title_kk and result.items == legacy
    assert "private" not in result.model_dump_json()


def test_import_and_long_title() -> None:
    name = track_name(AudioUpload("a", "b", 200, "Гүл ап барам [agugai.kz]", "Artist"))
    assert name.title == "Гүл ап барам"
    assert track_title_tag("Long Artist " * 5, "Song").endswith("Song | QazaqMusic")
