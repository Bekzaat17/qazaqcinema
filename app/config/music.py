"""Снимок чартов Казахстана. Один список для подбора, импорта и публичных страниц."""

import csv
from pathlib import Path

from app.domain.music.collections import MIXES, Collection, CollectionKind
from app.domain.music.mix_data import CHART_SOURCES
from app.domain.music.track import track_key


def _load() -> tuple[Collection, ...]:
    path = Path(__file__).resolve().parents[2] / "content" / "kz1000.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    result = []
    for source, slug, title, subtitle in CHART_SOURCES:
        keys = tuple(
            track_key(row["performer"], row["title"]) for row in rows
            if row["source"] == f"https://kworb.net/{source}.html"
        )
        result.append(Collection(CollectionKind.CURATED, title, subtitle, len(keys), slug, keys))
    return tuple(result)


CHART_MIXES = _load()
CHART_KEYS = frozenset(key for mix in CHART_MIXES for key in mix.keys)
ALL_MIXES = MIXES + CHART_MIXES
