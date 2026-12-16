"""Сверка полного состава исполнителей и названия без удаления версии трека."""
import re
import unicodedata

from app.domain.music.search import fold

_SUFFIX = re.compile(
    r"(?i)\s*(?:[|/–—-]\s*)?(?:[\[(]?(?:@[a-z0-9_]{4,}|(?:https?://)?t\.me/[a-z0-9_]+|"
    r"(?:www\.)?[\w.-]+\.(?:kz|net|ru|com|uz))[\])]?|"
    r"[\[(](?:official audio|official video|lyrics?|\d{3}\s*kbps)[\])])\s*$"
)
_FEATURE = re.compile(r"(?i)\s+[\[(]?(?:feat(?:uring)?|ft)\.?\s+([^()\[\]]+)[\])]?$")
_SPLIT = re.compile(r"(?i)\s*(?:&|,|;|\bfeat(?:uring)?\.?\s+|\bft\.?\s+)\s*")
_VERSION = re.compile(
    r"(?i)\b(?:remix|ремикс|cover|кавер|live|лайв|acoustic|instrumental|karaoke|"
    r"slowed|sped[ _-]?up|speed[ _-]?up|mashup|reverb|edit|snippet|тизер|минус)\b"
)


def clean(text):
    value = unicodedata.normalize("NFKC", text).strip()
    for _ in range(3):
        value = _SUFFIX.sub("", value).strip()
    return value


def key(artist, title):
    artist, title = clean(artist), clean(title)
    feature = _FEATURE.search(title)
    if feature:
        artist += " & " + feature[1]
        title = title[:feature.start()]
    names = tuple(sorted(fold(a).replace(" ", "") for a in _SPLIT.split(artist)))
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
    if (not post.audio or post.noforwards or post.audio.mime_type != "audio/mpeg"
            or not 0 < post.audio.size <= 50_000_000 or (post.file.duration or 0) < 10):
        return None
    artist, title = post.file.performer, post.file.title
    filename = getattr(post.file, "name", None) or ""
    if not artist or not title:
        parts = re.split(r"\s+[-–—]\s+", clean(re.sub(r"(?i)\.mp3$", "", filename)), maxsplit=1)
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
    return index.get(key(artist, title))
