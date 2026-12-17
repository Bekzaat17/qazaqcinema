"""Подбор музыки по небольшому набору видимых треков. Аудио не требуется."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from app.domain.music.search import fold
from app.domain.music.track import Track, track_key

MODES = {"mix", "familiar", "discover"}
FILTERS = {"love", "dance", "night", "qazaq", "global", "nostalgia", "toi"}
GENRES = {"rap", "hip_hop", "kz_rap", "k_pop"}


@dataclass
class Station:
    seeds: list[int] = field(default_factory=list)
    mode: str = "mix"
    genre: str = ""
    discovery: int = 40
    daily: bool = False

    @property
    def premium(self) -> bool:
        return self.genre in FILTERS or self.discovery != 40 or self.daily


@dataclass
class Taste:
    station: Station = field(default_factory=Station)
    paused: Station | None = None
    saved: list[Station] = field(default_factory=list)
    likes: list[int] = field(default_factory=list)
    less: list[int] = field(default_factory=list)
    hidden: list[int] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    recent: list[int] = field(default_factory=list)
    queue: list[int] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    day: str = ""
    turn: int = 0
    reset_at: str = ""


def remember(values: list[int], track_id: int, limit: int = 100) -> list[int]:
    return [track_id, *(v for v in values if v != track_id)][:limit]


def trending(rows: list[tuple[int, int, int, int]]) -> dict[str, list[int]]:
    """ID, уникальные получатели за сутки, неделю, предыдущую неделю."""
    def top(scores: list[tuple[int, int]]) -> list[int]:
        return [i for value, i in sorted(scores, reverse=True)[:30] if value > 0]

    return {
        "day_hits": top([(d, i) for i, d, _, _ in rows]),
        "week_hits": top([(w, i) for i, _, w, _ in rows]),
        "rising": top([(w - prev, i) for i, _, w, prev in rows if w >= 3]),
    }


def rank(
    tracks: list[Track], taste: Taste, weights: dict[int, int], related: set[int],
    today: date, uid: int, popular: set[int], refs: list[Track],
) -> tuple[list[int], list[str]]:
    station = taste.station
    by_id = {t.id: t for t in tracks if t.id is not None and not t.is_hidden}
    artists: Counter[str] = Counter()
    for ref in refs:
        if ref.id is not None:
            artists[fold(ref.performer)] += weights[ref.id]
    exclude = set(taste.hidden + taste.recent + station.seeds + taste.less)
    blocked = set(taste.blocked)
    pools: dict[bool, list[tuple[float, int, str]]] = {True: [], False: []}
    for tid, track in by_id.items():
        artist = fold(track.performer)
        if tid in exclude or artist in blocked:
            continue
        noise = hashlib.blake2s(
            f"{uid}/{today}/{station.daily}/{taste.turn}/{tid}".encode(), digest_size=4,
        ).digest()
        score = int.from_bytes(noise, "big") / 2**32 * 5
        affinity = artists[artist]
        if affinity > 0:
            reason = f"Сізге ұнайтын орындаушы · {track.performer}"
        elif tid in related:
            reason = "Ұқсас әндермен бірге таңдалады"
        elif tid in popular:
            reason = "Тыңдаушылар таңдауы"
        else:
            reason = "Жаңа таныстық"
        score += min(12, affinity) + 5 * (tid in related) + 2 * (tid in popular)
        if station.mode == "familiar":
            score += weights.get(tid, 0)
        else:
            score -= 4 * (tid in weights)
        pools[affinity <= 0].append((score, tid, reason))
    for pool in pools.values():
        pool.sort()
    ratio = {"discover": 80, "familiar": 15}.get(station.mode, station.discovery)
    ids: list[int] = []
    reasons: list[str] = []
    seen: set[str] = set()
    counts: Counter[str] = Counter()
    for index in range(20):
        explore = (index * ratio) % 100 + ratio >= 100
        for bucket in (explore, not explore):
            while pools[bucket]:
                _, tid, reason = pools[bucket].pop()
                track = by_id[tid]
                artist = fold(track.performer)
                key = track_key(track.performer, track.title)
                if key in seen or counts[artist] >= 3:
                    continue
                ids.append(tid)
                reasons.append(reason)
                seen.add(key)
                counts[artist] += 1
                break
            else:
                continue
            break
    return ids, reasons
