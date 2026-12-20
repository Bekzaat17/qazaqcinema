from datetime import UTC, date, datetime, timedelta

import pytest
from app.domain.music.collections import MIXES
from app.domain.music.themes import THEMES, matches, theme_order, theme_scores
from app.domain.music.track import Track, track_key
from app.infrastructure.db.music_models import TrackModel
from app.infrastructure.db.repositories.wave import PgWaveStore

DAY = date(2026, 12, 20)
MIX = {mix.key: mix for mix in MIXES}


def song(i: int, artist: str, title: str) -> Track:
    return Track(
        id=i, performer=artist, title=title, duration_sec=180, telegram_file_id="file",
        file_unique_id=str(i), uploader_id=1,
    )


@pytest.mark.parametrize("slug,artist,title,expected", [
    ("toi", "Жандос Қаржаубай", "Көктемде Үйленем", True),
    ("toi", "Kairat Nurtas", "Сағындым сені", False),
    ("toi", "New artist", "Той жыры", True),
    ("love", "Ayree", "Мен Сені Сүйем", True),
    ("love", "Miyagi", "I Got Love", False),
    ("night", "Joji", "SLOW DANCING IN THE DARK", True),
    ("night", "Unknown", "Night Club", False),
    ("nostalgia", "Lady Gaga", "Bad Romance", True),
    ("nostalgia", "Lady Gaga", "New Single 2026", False),
    ("dance", "Jennifer Lopez", "On The Floor", True),
    ("dance", "Joji", "SLOW DANCING IN THE DARK", False),
    ("k_pop", "BTS", "Dynamite", True),
    ("k_pop", "BTS Tribute", "Dynamite", False),
    ("k_pop", "BTS", "Dynamite (Karaoke)", False),
    ("k_pop", "Unknown", "BTS", False),
    ("kz_rap", "Shiza", "Uade", True),
    ("kz_rap", "MACAN", "Кино", False),
    ("rap", "MACAN", "Кино", True),
    ("global", "Dua Lipa", "Levitating", True),
    ("global", "Unknown", "Song (feat. Dua Lipa)", False),
    ("qazaq", "Sadraddin", "18 лет", False),
    ("qazaq", "Sadraddin", "Қазақ елі", True),
])
def test_theme_eligibility(slug, artist, title, expected):
    assert matches(slug, track_key(artist, title), song(1, artist, title)) is expected


def test_rank_only_within_theme_and_rotate_bounded_tail():
    assert set(MIX) - {"hip_hop", "vip_qazaq"} == THEMES
    tracks = [song(i, "BTS", f"Song {i}") for i in range(1, 16)]
    tracks.extend([song(16, "MACAN", "Кино"), song(17, "TWICE", "Signal")])
    catalog = {track_key(t.performer, t.title): t for t in tracks}
    scores = theme_scores(catalog, [], {"week_hits": [16, 12], "best": [14]})
    first = theme_order(MIX["k_pop"], catalog, scores, DAY)
    assert first[:3] == [12, 14, 17]
    assert 16 not in first
    assert len(first) == len(set(first)) == 10
    assert theme_order(MIX["k_pop"], catalog, scores, DAY) == first
    second = theme_order(MIX["k_pop"], catalog, scores, DAY + timedelta(days=1))
    assert first[:-1] == second[:-1] and first[-1] != second[-1]


async def test_new_arrivals_outside_charts_and_hidden_songs(session):
    now = datetime(2026, 12, 20, tzinfo=UTC)
    for i, name in enumerate(["BTS", "TWICE", "Unknown"], 1):
        session.add(TrackModel(
            id=i, performer=name, title="New track", search_key=track_key(name, "New track"),
            duration_sec=180, telegram_file_id="file", file_unique_id=str(i),
            uploader_id=1, is_hidden=i == 2,
        ))
    await session.commit()
    store = PgWaveStore(session)
    assert await store.refresh(now)
    assert (await store.digest())["k_pop"] == [1]
    assert await store.refresh(now + timedelta(days=1))
    assert (await store.digest())["k_pop"] == [1]
