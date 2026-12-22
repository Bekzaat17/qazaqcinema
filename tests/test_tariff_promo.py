"""Акционный тариф: срок продажи, «один раз на человека» и место на витрине."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.domain.catalog.daily import TZ
from app.domain.tariffs.catalog import (
    PROOF_GRACE,
    accepts_payment,
    full_price,
    get_tariff,
    offered_tariffs,
)

PROMO = get_tariff("1_month_promo")
assert PROMO is not None and PROMO.available_until is not None
_DURING = datetime(2026, 12, 22, 20, 0, tzinfo=TZ)
_LAST_MINUTE = datetime(2027, 1, 31, 23, 59, tzinfo=TZ)
_AFTER = PROMO.available_until


def _slugs(now: datetime, used: tuple[str, ...] = ()) -> list[str]:
    return [t.slug for t in offered_tariffs(now, used)]


def test_promo_takes_the_place_of_the_regular_month_while_it_lasts() -> None:
    assert _slugs(_DURING) == ["1_day", "1_month_promo"]
    assert _slugs(_LAST_MINUTE) == ["1_day", "1_month_promo"]


def test_regular_month_returns_after_january() -> None:
    assert _slugs(_AFTER) == ["1_day", "1_month"]


def test_promo_is_sold_once_per_person() -> None:
    assert _slugs(_DURING, used=("1_month_promo",)) == ["1_day", "1_month"]


def test_promo_shows_the_regular_price_as_crossed_out() -> None:
    assert PROMO is not None
    assert PROMO.price_kzt == 990
    assert full_price(PROMO) == 1290


def test_proof_is_accepted_shortly_after_the_promo_ends_but_not_twice() -> None:
    assert PROMO is not None and _AFTER is not None
    assert accepts_payment(PROMO, _AFTER + PROOF_GRACE - timedelta(minutes=1), ())
    assert not accepts_payment(PROMO, _AFTER + PROOF_GRACE, ())
    assert not accepts_payment(PROMO, _DURING, ("1_month_promo",))


def test_promo_is_not_sold_for_stars() -> None:
    assert PROMO is not None
    assert PROMO.price_xtr == 0
    assert not PROMO.recurring
