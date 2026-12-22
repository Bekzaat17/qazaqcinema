"""«Сообщим, когда появится»: подходит ли новинка под ненайденный запрос.

Пустой поиск — человек прямо назвал, за чем пришёл. Когда фильм появляется, ему стоит
написать лично: это возврат ровно того, кто ушёл ни с чем.

Совпадение — по словам: каждое значимое слово запроса должно быть началом какого-то
слова в одном из названий. Префиксом, а не равенством: поиск пишется на лету, и
«гринч» и «грин» — один и тот же спрос. Служебные слова («қазақша», «мультфильм»)
выбрасываем: они есть почти в каждом запросе и совпали бы с чем угодно.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

# Слова, которые не называют фильм, а уточняют язык или жанр.
STOP_WORDS: frozenset[str] = frozenset({
    "қазақша", "казакша", "казахша", "kazaksha", "qazaqsha", "на", "казахском",
    "қазақ", "казак", "казах", "тілінде", "языке", "смотреть", "көру", "онлайн",
    "мультфильм", "мультфильмы", "мультик", "мультики", "мульт", "фильм", "фильмы",
    "фильмдер", "аниме", "кино", "сериал", "толық", "нұсқа",
})
# Короче — слишком общий префикс («ле» совпадёт с половиной каталога).
MIN_WORD = 3

_WORD = re.compile(r"\w+")


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.casefold()) if w not in STOP_WORDS]


def wish_matches(query: str, titles: Iterable[str | None]) -> bool:
    """Подходит ли фильм с этими названиями под запрос."""
    wanted = _words(query)
    if not wanted or sum(len(w) for w in wanted) < MIN_WORD + 1:
        return False
    if any(len(w) < MIN_WORD and not w.isdigit() for w in wanted):
        return False
    for title in titles:
        if not title:
            continue
        have = _words(title)
        if all(any(h.startswith(w) for h in have) for w in wanted):
            return True
    return False
