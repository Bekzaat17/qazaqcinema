"""Поисковый ключ музыки: одна форма для казахской, русской кириллицы и латиницы.

Казахскую музыку ищут как попало: «Қайрат Нұртас», «Кайрат Нуртас», «Kairat Nurtas»,
«Qairat». `unaccent` здесь не помогает — Қ, Ұ, Ә для него отдельные буквы, а не буквы с
диакритикой. Поэтому и название трека, и запрос сводятся к одной латинской форме: Қ→k,
Ұ/Ү→u, Ә→a, Ө→o, І/И/Й/Ы→i, Ж→j, Х/Һ→h, латинские kh/zh/q/y/c — туда же; двойные
буквы схлопываются. Ключ хранится у трека и пересчитывается при каждом переименовании.

Правило намеренно грубое: точность добирает ранжирование (совпадение всех слов выше
нечёткого), а потерять находку из-за «қ» вместо «к» хуже, чем показать лишнюю строку.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from app.domain.music.discovery import ARTIST_FORMS, clean_label

_CYRILLIC = {
    "а": "a", "ә": "a", "б": "b", "в": "v", "г": "g", "ғ": "g", "д": "d", "е": "e",
    "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "i", "і": "i", "к": "k", "қ": "k",
    "л": "l", "м": "m", "н": "n", "ң": "n", "о": "o", "ө": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ұ": "u", "ү": "u", "ф": "f", "х": "h", "һ": "h",
    "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e",
    "ю": "iu", "я": "ia",
}
# Казахская латиница (обе редакции алфавита) — до снятия диакритики, иначе ş стала бы s.
_LATIN_SPECIAL = {
    "ş": "sh", "ç": "ch", "ğ": "g", "ñ": "n", "ı": "i", "ä": "a", "ö": "o", "ü": "u",
    "ú": "u", "ý": "i", "á": "a", "ó": "o", "ń": "n", "ǵ": "g",
}
_DIGRAPHS = (("kh", "h"), ("zh", "j"), ("dj", "j"), ("yu", "iu"), ("ya", "ia"), ("ts", "c"))
_SINGLE = str.maketrans({"q": "k", "y": "i", "w": "u"})


def fold(text: str) -> str:
    """Свести строку к поисковому ключу (регистр, алфавит, пунктуация не важны)."""
    lowered = unicodedata.normalize("NFKC", text).casefold()
    chars = [_CYRILLIC.get(ch, _LATIN_SPECIAL.get(ch, ch)) for ch in lowered]
    stripped = unicodedata.normalize("NFKD", "".join(chars))
    latin = "".join(ch for ch in stripped if not unicodedata.combining(ch))
    for source, target in _DIGRAPHS:
        latin = latin.replace(source, target)
    latin = latin.translate(_SINGLE)
    latin = re.sub(r"c(?!h)", "k", latin)       # Scriptonite = Скриптонит
    latin = re.sub(r"([a-z])\1+", r"\1", latin)  # Kairatt, Нұртасс
    return " ".join(re.sub(r"[^a-z0-9]+", " ", latin).split())


def spelling_variant(key: str) -> str | None:
    """Две записи короткого названия в ключах каталога, например auru и a u r u."""
    if re.fullmatch(r"[a-z0-9]{3,8}", key):
        return " ".join(key)
    if re.fullmatch(r"[a-z0-9](?: [a-z0-9]){2,7}", key):
        return key.replace(" ", "")
    return None


def short_title_variant(query: str) -> str | None:
    """Дополнительный буквальный запрос к Telegram. Не меняет ключи каталога."""
    if re.fullmatch(r"[а-яёәғқңөұүһі]{3,8}", query.casefold()):
        latin = "".join(_CYRILLIC[ch] for ch in query.casefold())
        return latin if len(latin) >= 3 else None
    if re.fullmatch(r"[a-z0-9](?:[ .–—-]+[a-z0-9]){2,7}", query.casefold()):
        return "".join(re.findall("[a-z0-9]", query.casefold()))
    return None


def words(key: str, min_len: int = 2) -> list[str]:
    """Слова ключа, достаточно длинные, чтобы искать их по отдельности (любой порядок)."""
    return [word for word in key.split() if len(word) >= min_len]


# Только сравнение при поиске. Ключи БД и дедупликации не меняем.
_CREDIT = re.compile(r"(?i)\b(?:feat(?:uring)?|ft)\.?\s+")
_LABEL = re.compile(
    r"(?i)\s*[\[(](?:official (?:audio|(?:music )?video)|lyrics?(?: video)?|"
    r"\d{3}\s*kbps|(?:www\.)?[\w.-]+\.(?:kz|net|ru|com|uz))[\])]\s*$"
)
_ALIASES = {
    fold(alias): fold(name)
    for alias, name in (
        *ARTIST_FORMS,
        ("Нұржан Керменбаев", "Nurzhan Kermenbayev"),
        ("Қамшат Жолдыбаева", "Kamshat Zholdybayeva"),
        ("Энди Панда", "Andy Panda"),
        ("Scriptonite", "Skryptonite"),
        ("The NBHD", "The Neighbourhood"),
    )
    if fold(alias) != fold(name)
}
_ALIAS_PATTERN = re.compile(r"\b(?:" + "|".join(map(re.escape, _ALIASES)) + r")\b")


@lru_cache(maxsize=1024)
def match_text(text: str) -> str:
    value = _CREDIT.sub(" ", _LABEL.sub("", clean_label(text)))
    return _ALIAS_PATTERN.sub(lambda m: _ALIASES[m[0]], fold(value))


@lru_cache(maxsize=1024)
def song_parts(performer: str, title: str) -> tuple[str, str]:
    artist = match_text(re.sub(r"(?i)\s+[xх×]\s+", " ", performer))
    song = match_text(title)
    parts = re.split(r"\s+[-–—]\s+", title, maxsplit=1)
    if len(parts) == 2 and match_text(parts[0]) == artist:
        song = match_text(parts[1])
    feature = re.search(r"(?i)\s+[\[(](?:feat(?:uring)?|ft)\.?\s+([^()\[\]]+)[\])]$", title)
    if feature and song.endswith(" " + match_text(feature[1])):
        artist += " " + match_text(feature[1])
        song = song.removesuffix(" " + match_text(feature[1]))
    return artist, song


@lru_cache(maxsize=2048)
def exact_song(query: str, performer: str, title: str) -> bool:
    """Знаки и пробелы могут отличаться, но версии и состав должны совпасть."""
    q = match_text(query).replace(" ", "")
    artist, song = (v.replace(" ", "") for v in song_parts(performer, title))
    if not q:
        return False
    # Сохраняем совпадение в исходном порядке, например Artist — Song (feat. Guest).
    original_artist = match_text(performer).replace(" ", "")
    original_song = match_text(title).replace(" ", "")
    # Имя исполнителя не завершает поиск, даже если есть его трек в каталоге.
    if q in (artist, original_artist):
        return False
    if q in (
        song, artist + song, song + artist, original_song,
        original_artist + original_song, original_song + original_artist,
    ):
        return True
    # В запросе x может быть частью названия. Убираем только при совпадении артиста.
    if re.search(r"(?i)\s+[xх×]\s+", query):
        joined = match_text(re.sub(r"(?i)\s+[xх×]\s+", " ", query)).replace(" ", "")
        return joined in (artist + song, song + artist)
    return False


def title_match(query: str, performer: str, title: str) -> bool:
    """Название без исполнителя, в том числе без гостевого участия."""
    q = match_text(query).replace(" ", "")
    return bool(q) and q in (
        song_parts(performer, title)[1].replace(" ", ""),
        match_text(title).replace(" ", ""),
    )


def specific_song(query: str, performer: str, title: str) -> bool:
    """Только исполнитель вместе с названием однозначно задаёт запись."""
    return exact_song(query, performer, title) and not title_match(query, performer, title)


@lru_cache(maxsize=2048)
def related_song(query: str, performer: str, title: str) -> bool:
    """Разрешаем перестановку слов и разные пробелы для выдачи похожих треков."""
    if exact_song(query, performer, title):
        return True
    key = " ".join(song_parts(performer, title))
    terms = match_text(query).split()
    tokens = key.split()
    if len(terms) == 1 and terms[0].isdecimal():
        return terms[0] in tokens
    if len(terms) == 1 and len(terms[0]) == 3:
        # ARO не должен совпадать с Aaron и Dzharo.
        return terms[0] in tokens
    compact = key.replace(" ", "")
    return bool(terms) and all(
        word in compact if len(word) > 1 else word in tokens for word in terms
    )


def artist_hint(query: str, performers: list[str]) -> str:
    """Раскрываем только однозначное имя из локальной выдачи, без сетевых запросов."""
    prefix = match_text(query)
    if not prefix or prefix.isdecimal():
        return ""
    matches: dict[str, str] = {}
    for performer in performers:
        primary = re.split(r"(?i)\s+(?:&|feat\.?|ft\.?|×)\s+|,\s+", performer, maxsplit=1)[0]
        name = match_text(primary)
        if name == prefix or name.startswith(prefix + " ") or (
            len(prefix) >= 4 and name.startswith(prefix)
        ):
            matches.setdefault(name, primary)
    return next(iter(matches.values())) if len(matches) == 1 else ""


def request_keys(performer: str, title: str) -> set[str]:
    """Заявка закрывается по целому названию, имени артиста или их сочетанию."""
    artist, song = fold(performer), fold(title)
    keys: set[str] = set()
    credited, clean = song_parts(performer, title)
    for name, label in {(artist, song), (credited, clean), (artist, clean)}:
        keys.update((name, label, f"{name} {label}", f"{label} {name}"))
        if variant := spelling_variant(label):
            keys.update((variant, f"{name} {variant}", f"{variant} {name}"))
    return {key.strip() for key in keys if key.strip()}


def title_keyword(query: str) -> str:
    """Для фразы без явного исполнителя разрешаем подсказки по полному слову."""
    if re.search(r"\s[-–—]|[-–—]\s", query):
        return ""
    terms = match_text(query).split()
    if len(terms) < 3:
        return ""
    word = max(terms, key=len)
    return word if len(word) >= 5 and word.isalpha() else ""


def telegram_spelling(term: str) -> str | None:
    """Второй буквальный ключ для каналов. Запрос и ключи БД не меняются."""
    word = term.casefold()
    if len(word) < 3:
        return None
    if re.search("[а-яәғқңөұүһі]", word):
        other = word.replace("и", "і").replace("i", "і")
        if other == word:
            other = word.replace("і", "и")
        return other if other != word and match_text(other) == match_text(word) else None
    if not re.fullmatch("[a-z]+", word):
        return None
    # Обратная транслитерация — только для запасной попытки в казахских каналах.
    translit = word.replace("zh", "ж").replace("sh", "ш").replace("ch", "ч")
    other = translit.translate(str.maketrans(
        "abdefghijklmnoprstuvyzq", "абдефгһіжклмнопрстувызқ",
    ))
    if re.search("[a-z]", other) or match_text(other) != match_text(word):
        return None
    return other
