"""Части одной истории: «Шрек» и «Шрек 2», все «Гарри Поттеры».

Отдельного поля у фильма нет: связь видна из названия, и новая часть встаёт к остальным
сама. Истории, где название её не выдаёт, перечислены данными в `_GROUPS`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.domain.entities.movie import Movie

# Группа — начала названий (строчными). Новая история = строка здесь.
_GROUPS: tuple[tuple[str, ...], ...] = (
    ("гарри поттер",),
    ("феи",),
    ("ральф",),
    ("король лев", "муфаса"),
    ("мадагаскар", "пингвины мадагаскара"),
    ("в поисках немо", "в поисках дори"),
    ("шрек", "кот в сапогах"),
    ("похождение императора", "похождения императора"),
)

# Подзаголовок и пометка в скобках: «Тачки 3: …», «… (часть 1)».
_SUBTITLE = re.compile(r"[:.(]")
# Номер части — одна цифра: «Планета 51» продолжением «Планеты» не является.
_PART_NUMBER = re.compile(r"\s+(?:\d|[ivx]+)$")


def title_prefixes(movie: Movie) -> tuple[str, ...]:
    """С чего начинаются названия частей этой истории. Одинаковы у всех её частей."""
    title = " ".join((movie.title_ru or movie.title_kk).lower().split())
    for group in _GROUPS:
        if any(re.match(rf"{re.escape(prefix)}(?!\w)", title) for prefix in group):
            return group
    stem = _SUBTITLE.split(title, maxsplit=1)[0].strip()
    stem = _PART_NUMBER.sub("", stem)
    return (stem,) if stem else ()


def other_parts(movie: Movie, candidates: Sequence[Movie], limit: int) -> list[Movie]:
    """Остальные части истории по году; не влезают все — ближайшие к этой."""
    prefixes = title_prefixes(movie)
    parts = [m for m in candidates if m.id != movie.id and title_prefixes(m) == prefixes]
    parts.sort(key=lambda m: (abs((m.year or 0) - (movie.year or 0)), m.id or 0))
    return sorted(parts[:limit], key=lambda m: (m.year or 0, m.id or 0))
