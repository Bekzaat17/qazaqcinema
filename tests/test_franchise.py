"""Части одной истории узнаются по названию."""

from __future__ import annotations

import pytest
from app.domain.catalog.franchise import other_parts, title_prefixes
from app.domain.entities.movie import Movie


def _movie(mid: int, title: str, year: int = 2000) -> Movie:
    return Movie(
        id=mid, title_kk="Атауы", title_ru=title, year=year, description="d",
        categories=[], poster_url="/p.jpg", telegram_file_id="f",
    )


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Зверополис", "Зверополис 2"),
        ("Ледниковый период", "Ледниковый период 3: Эра динозавров"),
        ("Гарри Поттер и узник Азкабана (часть 3)", "Гарри Поттер и Кубок огня (часть 4)"),
        ("Король лев 2", "Муфаса: Король лев"),
        ("Феи: Тайна зимнего леса", "Феи пиратского острова"),
    ],
)
def test_parts_of_one_story_share_prefixes(left: str, right: str) -> None:
    assert title_prefixes(_movie(1, left)) == title_prefixes(_movie(2, right))


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Планета 51", "Планета сокровищ"),
        ("Маугли", "Маугли дикой планеты"),
        ("Дом", "Домовой"),
        ("Король лев", "Король слон"),
    ],
)
def test_similar_titles_are_not_one_story(left: str, right: str) -> None:
    assert title_prefixes(_movie(1, left)) != title_prefixes(_movie(2, right))


def test_nearest_parts_are_kept_and_shown_by_year() -> None:
    movies = [_movie(n, f"Шрек {n}", 2000 + n) for n in range(1, 7)]
    assert [m.id for m in other_parts(movies[5], movies, 3)] == [3, 4, 5]
