"""Юнит-тесты правила «фильм дня» (`domain/catalog/daily.py`), без БД и сервисов."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app.domain.catalog.daily import TZ, free_until, local_day, pick_daily_id

_DAY = date(2026, 8, 19)
_POOL = [1, 2, 3, 4, 5]


def test_day_changes_at_local_midnight_not_utc() -> None:
    """По UTC оба момента лежат в одних сутках, но по Алматы это уже разные дни."""
    before = datetime(2026, 8, 19, 23, 0, tzinfo=TZ)
    after = datetime(2026, 8, 20, 0, 30, tzinfo=TZ)

    assert before.astimezone(UTC).date() == after.astimezone(UTC).date()
    assert local_day(before) != local_day(after)


def test_unseen_movies_go_first() -> None:
    shown = {1: _DAY, 2: _DAY, 4: _DAY, 5: _DAY}

    assert pick_daily_id(_POOL, shown, _DAY) == 3


def test_when_everything_was_shown_the_longest_absent_returns() -> None:
    shown = {movie_id: _DAY - timedelta(days=movie_id) for movie_id in _POOL}

    assert pick_daily_id(_POOL, shown, _DAY) == 5


def test_same_day_and_data_give_the_same_movie() -> None:
    assert pick_daily_id(_POOL, {}, _DAY) == pick_daily_id(_POOL, {}, _DAY)


def test_empty_catalog_gives_nothing() -> None:
    assert pick_daily_id([], {}, _DAY) is None


def test_free_until_is_the_next_local_midnight() -> None:
    until = free_until(datetime(2026, 8, 19, 23, 0, tzinfo=TZ))

    assert until == datetime(2026, 8, 20, 0, 0, tzinfo=TZ)
