"""Обновление ограниченных по размеру плейлистов без удаления аудиозаписей."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.domain.music.collections import Collection, CollectionKind
from app.domain.music.mix_data import MIX_DATA
from app.domain.music.search import fold

Rankings = dict[str, list[str]]


@dataclass(frozen=True)
class Feed:
    key: str
    path: str
    title: str
    length: int = 200
    max_age: int | None = None


FEEDS = (
    Feed("apple_kz", "charts/apple_s/kz", "Kazakhstan Apple Music Top Songs"),
    Feed("shazam_kz", "charts/shazam/kz", "Shazam Top Songs - Kazakhstan"),
    Feed("spotify_kz", "spotify/country/kz_daily", "Spotify Daily Chart - Kazakhstan", 200, 4),
    Feed("youtube_kz", "youtube/insights/kz", "YouTube Weekly Chart - Kazakhstan", 20, 14),
)
FEED_KEYS = frozenset(feed.key for feed in FEEDS)
LIVE_MIXES = (
    Collection(CollectionKind.CURATED, "Қазақстан TOP 100", "Қазақстан чарттары", 100, "top_kz"),
    Collection(CollectionKind.CURATED, "Spotify KZ", "Қазақстандағы хиттер", 200, "spotify_kz"),
)

# Жанр задаёт редакционный список исполнителей, а не совпадение части названия.
_ARTISTS = {
    slug: {fold(label.split(" — ")[0].split(" & ")[0]) for label in songs}
    for slug, _, _, songs in MIX_DATA if slug in {"hip_hop", "vip_qazaq"}
}


def combined(feeds: Rankings) -> list[str]:
    """Выше песни из нескольких чартов и с высокими позициями."""
    scores: dict[str, float] = defaultdict(float)
    for key in sorted(feeds):
        for rank, song in enumerate(dict.fromkeys(feeds[key]), 1):
            scores[song] += 1 / (20 + rank)
    return sorted(scores, key=lambda song: (-scores[song], song))


def replace_slots(
    ranked: Sequence[int], previous: Sequence[int], capacity: int,
) -> list[int]:
    """Свободные места заполняются старыми песнями в прежнем порядке."""
    size = min(capacity, max(len(set(ranked)), len(set(previous))))
    return list(dict.fromkeys((*ranked, *previous)))[:size]


def playlists(
    mixes: Sequence[Collection], feeds: Rankings, ids: Mapping[str, int],
    artists: Mapping[str, str], previous: Mapping[str, list[int]], visible: set[int],
) -> dict[str, list[int]]:
    top = combined(feeds)
    targets = {**feeds, "top_kz": top[:100]}
    for slug, allowed in _ARTISTS.items():
        targets[slug] = [
            key for key in top if fold(artists.get(key, "").split(" & ")[0]) in allowed
        ]
    result = {}
    for mix in mixes:
        old = [i for i in previous.get(mix.key, []) if i in visible]
        seed = [ids[k] for k in mix.keys if k in ids]
        if mix.key not in targets:
            result[mix.key] = old if old and mix.key in FEED_KEYS else seed
            continue
        incoming = [ids[k] for k in targets[mix.key] if k in ids]
        result[mix.key] = replace_slots(incoming, old or seed, mix.size)
    return result
