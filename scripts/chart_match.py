"""Сверка полного состава исполнителей и названия без удаления версии трека."""
import re
import unicodedata

from app.domain.music.discovery import AUDIO_MIMES, clean_label
from app.domain.music.search import fold, match_text

_SUFFIX = re.compile(
    r"(?i)\s*(?:[|/–—-]\s*)?(?:[\[(]?(?:@[a-z0-9_]{4,}|(?:https?://)?t\.me/[a-z0-9_]+|"
    r"(?:www\.)?[\w.-]+\.(?:kz|net|ru|com|uz))[\])]?|"
    r"[\[(](?:official audio|official (?:music )?video|lyrics?(?: video)?|"
    r"аудио|премьера песни|\d{3}\s*kbps)[\])])\s*$"
)
_FEATURE = re.compile(r"(?i)\s+[\[(]?(?:feat(?:uring)?|ft)\.?\s+([^()\[\]]+)[\])]?$")
_SPLIT = re.compile(r"(?i)\s*(?:&|,|;|\s+[xх×+]\s+|\bfeat(?:uring)?\.?\s+|\bft\.?\s+)\s*")
_VERSION = re.compile(
    r"(?i)\b(?:remix|ремикс|cover|кавер|live|лайв|acoustic|instrumental|karaoke|"
    r"slowed|sped[ _-]?up|speed[ _-]?up|mashup|reverb|edit|snippet|тизер|минус)\b"
)


def clean(text):
    value = unicodedata.normalize("NFKC", text).strip()
    for _ in range(3):
        value = _SUFFIX.sub("", value).strip()
    return value


# В чартах встречаются другие варианты транслитерации имени.
_ALIASES = {
    fold(alias).replace(" ", ""): fold(canonical).replace(" ", "")
    for alias, canonical in (
        ("Нұржан Керменбаев", "Nurzhan Kermenbayev"),
        ("Қамшат Жолдыбаева", "Kamshat Zholdybayeva"),
        ("Айқын Төлепберген", "Aikyn Tolepbergen"),
        ("Әбдіжаппар Әлқожа", "Abdijappar Alkozha"),
        ("Скриптонит", "Skryptonite"),
        ("Эндшпиль", "Endshpil"),
        ("Энди Панда", "Andy Panda"),
        ("Мияги", "Miyagi"),
    )
}


def artist_key(text):
    value = match_text(text).replace(" ", "")
    return _ALIASES.get(value, value)


def key(artist, title):
    # В чарте встречаются сценические имена, целиком похожие на домен (speedup.kz).
    artist, title = clean(artist) or artist.strip(), clean_label(clean(title))
    title = re.sub(
        r'(?i)\s*[\[(](?:from\s+"[^"]+"|original soundtrack к фильму "[^"]+")[\])]$', "", title,
    )
    feature = _FEATURE.search(title)
    if feature:
        artist += " & " + feature[1]
        title = title[:feature.start()]
    # X внутри сценического имени V $ X V PRiNCE не разделяет исполнителей.
    artist = re.sub(r"(?i)\bV\s*\$\s*X\s*V\s+PRiNCE\b", "V$XV PRiNCE", artist)
    names = tuple(sorted(artist_key(a) for a in _SPLIT.split(artist)))
    song = fold(title).replace(" ", "")
    if not song or not all(names):
        return None
    return names, song


def build_index(tracks):
    index = {}
    for name, (track, _) in tracks.items():
        k = key(*track)
        if k:
            index[k] = None if k in index else name
    return index


def match(post, index):
    if (not post.audio or post.noforwards or post.audio.mime_type not in AUDIO_MIMES
            or not 0 < post.audio.size <= 50_000_000 or (post.file.duration or 0) < 10):
        return None
    artist, title = post.file.performer, post.file.title
    filename = getattr(post.file, "name", None) or ""
    if not artist and title and re.search(r"\s+[-–—]\s+", title):
        artist, title = re.split(r"\s+[-–—]\s+", clean(title), maxsplit=1)
    if not artist or not title:
        stem = re.sub(r"(?i)\.(?:mp3|m4a|mp4)$", "", filename).replace("_", " ")
        parts = re.split(r"\s+[-–—]\s+", clean(stem), maxsplit=1)
        if len(parts) != 2:
            return None
        if artist and fold(clean(artist)) != fold(clean(parts[0])):
            return None
        if title and fold(clean(title)) != fold(clean(parts[1])):
            return None
        artist, title = parts
    versions = {fold(s) for s in _VERSION.findall(filename.replace("_", " "))}
    if versions - {fold(s) for s in _VERSION.findall(title + " " + artist)}:
        return None
    k = key(artist, title)
    # В Telegram нередко меняют местами исполнителя и название.
    reverse = key(title, artist)
    if k in index:
        if reverse in index and index[reverse] != index[k]:
            return None
        return index[k]
    if reverse in index:
        return index[reverse]
    # Иногда название в ID3 целиком повторяет «Артист — Песня».
    parts = re.split(r"\s+[-–—]\s+", clean(title), maxsplit=1)
    if len(parts) == 2 and artist_key(parts[0]) == artist_key(clean(artist)):
        return index.get(key(artist, parts[1]))
    return None
