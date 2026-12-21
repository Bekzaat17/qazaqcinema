"""Допуск к тематическим подборкам и ранжирование уже подходящих песен."""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from functools import lru_cache
from typing import Protocol

from app.domain.music.collections import MIXES, Collection
from app.domain.music.mix_data import MIX_DATA
from app.domain.music.search import fold
from app.domain.music.track import Track

# Для настроения, языка и эпохи подтверждаем конкретную запись, а не все
# песни исполнителя. Дополнения не меняют исходные подборки импортёра.
_RESERVE = {
    "qazaq": (
        "Sadraddin — Aiga qarap", "Sadraddin — Basqa adam", "Sadraddin — Ne sebep?",
        "Ernar Aidar — Сен маған ұнадың", "Қуандық Рахым — Қош, Махаббат",
        "Kairat Nurtas — Не істедің", "Ayree — Мен Сені Сүйем",
    ),
    "toi": (
        "Төреғали Төреәлі — Қазақ қызға үйленем", "Жандос Қаржаубай — Көктемде Үйленем",
        "Жандос Қаржаубай — Жүзігің дайын", "Рахымжан Жақайым — Достарым Менің Золотой",
        "Amre — Жылтыр Көйлек",
    ),
    "night": (
        "Joji — SLOW DANCING IN THE DARK", "The Weeknd — Call Out My Name",
        "The Weeknd — After Hours", "Kairat Nurtas — Алматы Түні (feat. Nyusha)",
        "Rauf & Faik — Vechera", "Billie Eilish — lovely", "Lana Del Rey — West Coast",
        "Arctic Monkeys — 505", "The Neighbourhood — Stargazing",
    ),
    "love": (
        "Ayree — Мен Сені Сүйем", "Ernar Aidar — Ғашықпын", "Adele — Lovesong",
        "Ernar Aidar — Сен маған ұнадың", "Мәлік Жамбылұлы — Махаббат",
        "Kairat Nurtas — Көздерің Сенің Сондай Әп Әдемі",
        "Рахымжан Жақайым — Сен үшін махаббатым шоқ жалын",
    ),
    "dance": (
        "Jennifer Lopez — On The Floor", "Sia — Cheap Thrills", "La Bouche — Be My Lover",
        "USHER — Yeah! (feat. Lil Jon & Ludacris)", "Justin Bieber — Beauty and a Beat "
        "(feat. Nicki Minaj)", "Timbaland — The Way I Are (feat. Keri Hilson & D.O.E.)",
        "Dua Lipa — Levitating", "Lady Gaga — Just Dance", "Avicii — Levels",
    ),
    "nostalgia": (
        "Jennifer Lopez — On The Floor", "Sia — Cheap Thrills", "Lady Gaga — Bad Romance",
        "USHER — Yeah! (feat. Lil Jon & Ludacris)", "Timbaland — The Way I Are "
        "(feat. Keri Hilson & D.O.E.)", "Armin van Buuren — In and out of Love "
        "(feat. Sharon den Adel)", "DJ Snake — Let Me Love You (feat. Justin Bieber)",
    ),
}
# Жанровые списки допускают новинки основных исполнителей. Не используем
# подстроки, упоминания в заголовке, гостевые партии и одиночные имена вроде V.
_GENRES = {
    "k_pop": (
        "BLACKPINK", "BABYMONSTER", "BTS", "Jung Kook", "Jungkook", "Stray Kids", "TWICE",
        "NewJeans", "aespa", "LE SSERAFIM", "ITZY", "Red Velvet", "EXO", "ENHYPEN",
        "IVE", "HUNTR/X", "Saja Boys", "BIGBANG", "JENNIE", "NCT 127", "SEVENTEEN",
    ),
    "global": (
        "The Weeknd", "Billie Eilish", "Lady Gaga", "Ed Sheeran", "Rihanna", "Shakira",
        "Bruno Mars", "Imagine Dragons", "Lana Del Rey", "Dua Lipa", "Taylor Swift",
        "Ariana Grande", "Adele", "Justin Bieber", "Sia", "Sabrina Carpenter", "Coldplay",
    ),
    "rap": (
        "Miyagi", "Эндшпиль", "Andy Panda", "Скриптонит", "Skryptonite", "MACAN",
        "Баста", "Basta", "OG BUDA", "Xcho", "Guf", "Каста", "Oxxxymiron", "ATL",
    ),
    "kz_rap": (
        "Ирина Кайратовна", "Shiza", "V $ X V PRiNCE", "Skryptonite", "Скриптонит",
        "Qarakesek", "Қаракесек", "Yenlik", "De Lacure", "Truwer", "104", "Кисло-Сладкий",
    ),
}
THEMES = frozenset(_RESERVE) | frozenset(_GENRES)
RESERVE_KEYS = {slug: frozenset(map(fold, songs)) for slug, songs in _RESERVE.items()}
_ARTISTS = {slug: frozenset(map(fold, names)) for slug, names in _GENRES.items()}
_SONGS = {
    mix.key: frozenset(mix.keys) | RESERVE_KEYS.get(mix.key, frozenset())
    for mix in MIXES if mix.key in THEMES
}


@lru_cache(maxsize=1024)
def primary(performer: str) -> str:
    return fold(performer.split(" & ")[0])


_EXCLUDED = re.compile(
    r"\b(?:karaoke|караоке|cover|кавер|instrumental|podcast|подкаст|interview|интервью)\b", re.I,
)
_KZ_LETTERS = re.compile("[әғқңөұүһі]", re.I)
_KZ_ARTISTS = {
    primary(label.split(" — ")[0])
    for slug, _, _, labels in MIX_DATA if slug == "qazaq" for label in labels
}
_TITLES = {
    "love": {"мен сені сүйем", "мен сені сүйемін", "саған ғашықпын", "сүйем сені", "махаббатым"},
    "toi": {"той жыры", "той құтты болсын", "беташар", "жар-жар", "қыз ұзату", "туған күніңмен"},
}


class SongLabels(Protocol):
    @property
    def performer(self) -> str: ...

    @property
    def title(self) -> str: ...


def matches(slug: str, key: str, track: SongLabels) -> bool:
    if key in _SONGS[slug]:
        return True
    if slug in _ARTISTS:
        return primary(track.performer) in _ARTISTS[slug] and not _EXCLUDED.search(track.title)
    # Не угадываем язык по стране или исполнителю. Для новых песен
    # требуем характерные буквы казахского алфавита и знакомого исполнителя.
    if slug == "qazaq":
        return bool(
            primary(track.performer) in _KZ_ARTISTS
            and _KZ_LETTERS.search(track.title)
            and not _EXCLUDED.search(track.title)
        )
    if slug in _TITLES:
        return track.title.strip().casefold() in _TITLES[slug]
    return False


def theme_scores(
    catalog: Mapping[str, Track], top: Sequence[str], signals: Mapping[str, list[int]],
) -> dict[int, int]:
    """Чарты, аудитория недели, рост, сохранения и новизна. Тема проверяется отдельно."""
    scores: Counter[int] = Counter()
    charts = [catalog[key].id for key in top if key in catalog]
    for rank, tid in enumerate(charts[:100]):
        if tid is not None:
            scores[tid] += 100 - rank
    for key, weight in (("week_hits", 90), ("rising", 50), ("best", 40), ("new", 20)):
        rows = signals.get(key, [])
        for rank, tid in enumerate(rows):
            scores[tid] += weight * (len(rows) - rank) // len(rows)
    return dict(scores)


def theme_order(
    mix: Collection, catalog: Mapping[str, Track], scores: Mapping[int, int], day: date,
) -> list[int]:
    """Только видимые песни из тематического пула. Ротация одного места в сутки."""
    eligible = [
        (track.id, primary(track.performer))
        for key, track in catalog.items()
        if track.id is not None and not track.is_hidden and matches(mix.key, key, track)
    ]
    eligible.sort(key=lambda row: (-scores.get(row[0], 0), row[0]))
    counts: Counter[str] = Counter()
    first: list[int] = []
    rest: list[int] = []
    for tid, artist in eligible:
        counts[artist] += 1
        (first if counts[artist] <= 2 else rest).append(tid)
    ordered = first + rest
    if len(ordered) < 2:
        return ordered
    # Верх выдачи стабилен. Если пул мал, меняется только порядок.
    slot = mix.size - 1 if len(ordered) > mix.size else len(ordered) // 2
    pool = ordered[slot:]
    index = day.toordinal() % len(pool)
    chosen = pool[index]
    return [*ordered[:slot], chosen, *pool[:index], *pool[index + 1:]][:mix.size]
