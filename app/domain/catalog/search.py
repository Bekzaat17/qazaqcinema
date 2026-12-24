"""Подсказка по введённому запросу. Ссылки строятся только из реальных результатов."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.domain.entities.movie import Movie
from app.domain.music.search import fold

_LANGUAGE = re.compile(
    r"(?<!\w)(?:[қк]аза[қк]ша|[қк]аза[қк] т[іи]л[іи]нде|на казахском(?: языке)?|"
    r"[qk]aza[qkh]sha|kazakhsha|смотреть онлайн|онлайн к[өо]ру|толы[қк] н[ұу]с[қк]а)(?!\w)",
    re.I,
)
_SECTIONS = {
    "anime": ("Аниме", ("аниме", "анимэ", "анме", "анмие", "анимее", "анимелер", "anime")),
    "disney": ("Мультфильмдер", ("мультики", "мультфильмдер", "мультфильмы", "мультик",
                                  "multfilm", "multik", "мультфильм")),
    "film": ("Фильмдер", ("фильмдер", "фильмы", "фильм", "films", "film")),
    "serial": ("Сериалдар", ("сериалдар", "сериалы", "сериал", "serial")),
}
_DIGRAPHS = {"sh": "ш", "zh": "ж", "kh": "х", "ch": "ч", "ya": "я", "yu": "ю"}
_CYR = str.maketrans("abcdefghijklmnopqrstuvwxyz", "абкдефгхижклмнопкрстуввхыз")


@dataclass(frozen=True, slots=True)
class Suggestion:
    label: str
    category: str | None = None
    movie_id: int | None = None


def search_term(query: str) -> str:
    clean = " ".join(_LANGUAGE.sub(" ", query).split()).strip(" —-")
    return clean or query.strip()


def section_for(term: str) -> Suggestion | None:
    value = term.casefold()
    for slug, (label, variants) in _SECTIONS.items():
        if value in variants:
            return Suggestion(label, category=slug)
    return None


def cyrillic_variant(term: str) -> str | None:
    if not re.search("[a-zA-Z]{3}", term):
        return None
    value = term.casefold()
    for source, target in _DIGRAPHS.items():
        value = value.replace(source, target)
    return value.translate(_CYR)


def suggestion(query: str, movies: list[Movie]) -> Suggestion | None:
    if not movies:
        return None
    term = search_term(query)
    section = section_for(term)
    if section:
        return section if section.label.casefold() != query.casefold() else None
    key = fold(term)
    if len(key) < 3:
        return None
    # Не подменяем точное название или номер части. Обычный недописанный
    # префикс тоже не является опечаткой.
    candidates: list[tuple[float, str, int]] = []
    for movie in movies[:10]:
        if movie.id is None:
            continue
        for title in (movie.title_kk, movie.title_ru, movie.title_original):
            if not title:
                continue
            if title.casefold().startswith(term.casefold()) and term == query:
                return None
            other = fold(title)
            if re.findall(r"\d+", key) != re.findall(r"\d+", other):
                continue
            score = SequenceMatcher(None, key, other).ratio()
            if score >= (0.75 if len(key) == 4 else 0.8):
                candidates.append((score, title, movie.id))
    if not candidates:
        return None
    score, label, movie_id = max(candidates, key=lambda row: row[0])
    if any(s == score and i != movie_id for s, _, i in candidates):
        return None
    return Suggestion(label, movie_id=movie_id)
