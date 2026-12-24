"""Адреса и тексты SEO-страниц музыки — данные и чистые функции, без шаблонов.

Песни ищут в Google по-казахски, по-русски и латиницей («Қайрат Нұртас Ауру текст»,
«кайрат нуртас ауру слушать», «kairat nurtas auru mp3»), поэтому формулировки спроса —
строки здесь, а не в шаблоне. Ведущий id трека — источник правды URL, хвост — для людей.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

from app.domain.music.discovery import ARTIST_FORMS
from app.domain.music.search import fold
from app.domain.seo.slug import slugify

# Один переключатель для индексируемых страниц и карты музыки.
# ⚠️ Выключено: страниц музыки втрое больше, чем страниц кино, своего текста на них почти
# нет, и поиск их не показывает — массив таких страниц тянет вниз оценку всего домена.
# Включать вместе с собственным текстом на страницах.
IN_SEARCH = False
ROBOTS_HIDDEN = "noindex, follow"

MUSIC_PATH = "/music"
TRACK_PREFIX = "/music/"
ARTIST_PREFIX = "/music/artist/"
PLAYLIST_PREFIX = "/music/playlist/"
# Списки раздела. ⚠️ Ни один не начинается с цифры: `/music/<id>-<slug>` — трек, и роутер
# различает их только этим (страницы списков объявлены раньше трека).
SONGS_PATH = "/music/songs"
ARTISTS_PATH = "/music/artists"
PLAYLISTS_PATH = "/music/playlists"
MIXES_PATH = "/music/mixes"

# Сколько позиций на странице списка. Строка трека — текст без картинки, поэтому их
# больше, чем карточек фильмов: страница остаётся лёгкой, а глубина обхода — меньше.
SONGS_PAGE_SIZE = 50
ARTISTS_PAGE_SIZE = 120
PLAYLISTS_PAGE_SIZE = 48

_LEADING_ID = re.compile(r"^(\d+)(?:-|$)")

_ARTIST_ALIASES = {
    name.casefold(): other
    for pair in ARTIST_FORMS
    for name, other in (pair, pair[::-1])
}


def artist_alias(name: str) -> str:
    """Только известное второе написание, без догадок по поисковому ключу."""
    return _ARTIST_ALIASES.get(name.strip().casefold(), "")


def music_keywords(*phrases: str) -> str:
    """Короткий набор фраз без повторов и пустых значений."""
    unique: dict[str, str] = {}
    for phrase in phrases:
        clean = " ".join(phrase.replace(",", " ").split())
        if clean and len(clean) <= 128:
            unique.setdefault(clean.casefold(), clean)
    return ", ".join(list(unique.values())[:8])


def track_keywords(performer: str, title: str) -> str:
    return music_keywords(
        f"{performer} {title}", f"{title} тыңдау", f"{performer} {title} слушать",
        slugify(f"{performer} {title}").replace("-", " "),
        performer, artist_alias(performer), title, "QazaqMusic",
    )


def collection_keywords(name: str, performers: Iterable[str]) -> str:
    names = list(dict.fromkeys(performers))[:4]
    return music_keywords(name, f"{name} әндері", f"плейлист {name}", *names, "QazaqMusic")


def track_path(track_id: int, performer: str, title: str) -> str:
    tail = slugify(f"{performer} {title}")
    return f"{TRACK_PREFIX}{track_id}-{tail}" if tail else f"{TRACK_PREFIX}{track_id}"


def track_id_from_slug(slug: str) -> int | None:
    match = _LEADING_ID.match(slug)
    return int(match.group(1)) if match else None


@lru_cache(maxsize=4096)
def artist_key(performer: str) -> str:
    """Ключ исполнителя — тот же `fold`, что и в поиске: «Қайрат» = «Кайрат»."""
    return fold(performer)


def canonical_artists(rows: Iterable[tuple[str, int]]) -> list[tuple[str, int]]:
    """Один адрес на исполнителя. Имя берём из самого частого варианта написания."""
    totals: dict[str, int] = {}
    preferred: dict[str, tuple[int, str]] = {}
    for name, count in rows:
        key = artist_key(name)
        if not key:
            continue
        totals[key] = totals.get(key, 0) + count
        if key not in preferred or (-count, name) < preferred[key]:
            preferred[key] = (-count, name)
    return sorted(
        ((preferred[key][1], total) for key, total in totals.items()),
        key=lambda row: (-row[1], row[0]),
    )


def artist_slug(performer: str) -> str:
    return artist_key(performer).replace(" ", "-")


def artist_path(performer: str) -> str:
    return f"{ARTIST_PREFIX}{artist_slug(performer)}"


def artist_key_from_slug(slug: str) -> str:
    """Слаг из адреса → ключ. Через `fold`: «qairat-nurtas» и «kairat-nurtas» — один
    исполнитель, а страница сама ответит 301 на канонический адрес."""
    return fold(slug.replace("-", " "))


def mix_path(key: str) -> str:
    return f"{MUSIC_PATH}/mix/{key}"


def playlist_path(share_code: str) -> str:
    return f"{PLAYLIST_PREFIX}{share_code}"


def music_title(subject: str, extra: str) -> str:
    full = f"{subject}{extra} | QazaqMusic"
    return full if len(full) <= 70 else f"{subject} | QazaqMusic"


def _description(main: str, more: str) -> str:
    full = f"{main} {more}"
    return full if len(full) <= 160 else main


def track_title_tag(performer: str, title: str) -> str:
    return music_title(f"{performer} — {title}", " тыңдау, слушать")


def track_description(performer: str, title: str, listeners: int, seconds: int = 0) -> str:
    duration = f" ({clock(seconds)})" if seconds else ""
    heard = f" {listeners} адам тыңдады." if listeners else ""
    return _description(
        f"{performer} — «{title}»{duration}. Telegram-да тегін тыңдаңыз.{heard}",
        "Слушайте трек в QazaqMusic.",
    )


def artist_title_tag(name: str, count: int) -> str:
    return music_title(f"{name} — әндері ({count})", " · слушать песни")


def artist_description(name: str, count: int, titles: Iterable[str] = ()) -> str:
    sample = ", ".join(f"«{t}»" for t in list(dict.fromkeys(titles))[:3])
    examples = f" — {sample}" if sample else ""
    main = f"{name} әндері. QazaqMusic каталогында {count} ән"
    if len(main + examples) > 159:
        examples = ""
    return _description(f"{main}{examples}.", f"Слушайте песни {name} бесплатно в Telegram.")


def iso_duration(seconds: int) -> str:
    """Длительность для schema.org (`PT3M34S`)."""
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    return f"PT{minutes}M{secs}S"


def clock(seconds: int) -> str:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def cover_gradient(seed: str) -> str:
    """Тот же цвет плитки, что в Mini App (`web/src/music/format.coverGradient`)."""
    value = 0
    for char in seed:
        value = (value * 31 + ord(char)) & 0xFFFFFFFF
    signed = value - (1 << 32) if value >= 1 << 31 else value
    hue = abs(signed) % 360
    second = (hue + 48) % 360
    return f"linear-gradient(135deg, hsl({hue} 70% 46%), hsl({second} 75% 30%))"


def initials(text: str) -> str:
    letters = [word[0].upper() for word in text.split()[:2] if word]
    return "".join(letters) or "♪"
