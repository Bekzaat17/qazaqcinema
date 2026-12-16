"""Готовые плейлисты: собираются из каталога сами, админу ничего вести не нужно.

Справочник подборок — данные (подпись, размер); КАК подборка собирается — код по
`CollectionKind` в `MusicCatalogService`: новое правило отбора меняет поведение, а не
подпись, поэтому это энум, а не строка справочника.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.music.mix_data import MIX_DATA
from app.domain.music.search import fold


class CollectionKind(StrEnum):
    CURATED = "curated"
    WEEK_HITS = "week_hits"  # больше всего РАЗНЫХ слушателей за 7 дней
    NEW = "new"              # последние добавленные слушателями
    BEST = "best"            # больше всего сохранений и прослушиваний за всё время


@dataclass(frozen=True, slots=True)
class Collection:
    kind: CollectionKind
    title: str
    subtitle: str
    size: int
    slug: str = ""
    keys: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return self.slug or self.kind.value


def _mix(slug: str, title: str, subtitle: str, songs: tuple[str, ...]) -> Collection:
    keys = tuple(fold(song) for song in songs)
    return Collection(CollectionKind.CURATED, title, subtitle, len(keys), slug, keys)


MIXES = tuple(_mix(*row) for row in MIX_DATA)


COLLECTIONS: tuple[Collection, ...] = (
    *MIXES,
    Collection(CollectionKind.WEEK_HITS, "Аптаның хиттері", "Осы аптада ең көп тыңдалғандар", 30),
    Collection(CollectionKind.NEW, "Жаңа әндер", "Тыңдаушылар соңғы қосқандар", 30),
    Collection(CollectionKind.BEST, "Үздіктер", "Ең көп сақталған әндер", 50),
)


def get_collection(key: str) -> Collection | None:
    return next((c for c in COLLECTIONS if c.key == key), None)
