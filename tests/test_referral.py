"""Приведи друга: кого засчитать приглашённым и кому сколько дней подарить."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app.application.services.referral_service import ReferralService
from app.domain.analytics.source import link_source
from app.domain.subscription.referral import REFERRER_CAP, referral_url, referrer_from

_NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def test_payload_parsing_and_link() -> None:
    assert referrer_from("ref-123", invitee=5) == 123
    assert referrer_from("ref-5", invitee=5) is None       # себя не пригласить
    assert referrer_from("seo-m_1", invitee=5) is None
    assert referrer_from(None, invitee=5) is None
    assert referral_url("bot", 9) == "https://t.me/bot?start=ref-9"
    assert link_source("ref-9") == "ref"                    # источник виден в журнале


class _Users:
    def __init__(self, known: set[int], rewarded: int = 0) -> None:
        self.known = known
        self.referrer_of: dict[int, int] = {}
        self.claimed: set[int] = set()
        self.rewarded = rewarded

    async def get(self, telegram_id: int) -> object | None:
        return object() if telegram_id in self.known else None

    async def set_referrer(self, telegram_id: int, referrer_id: int) -> bool:
        if telegram_id in self.referrer_of:
            return False
        self.referrer_of[telegram_id] = referrer_id
        return True

    async def claim_referral_reward(self, telegram_id: int, now: datetime) -> int | None:
        if telegram_id in self.claimed or telegram_id not in self.referrer_of:
            return None
        self.claimed.add(telegram_id)
        self.rewarded += 1
        return self.referrer_of[telegram_id]

    async def release_referral_reward(self, telegram_id: int) -> None:
        self.claimed.discard(telegram_id)
        self.rewarded -= 1

    async def referral_stats(self, referrer_id: int) -> tuple[int, int]:
        invited = sum(1 for r in self.referrer_of.values() if r == referrer_id)
        return invited, self.rewarded


class _Subscriptions:
    def __init__(self, failing: set[int] | None = None) -> None:
        self.granted: list[tuple[int, timedelta]] = []
        self.failing = failing or set()

    async def grant_bonus(
        self, telegram_id: int, duration: timedelta, now: datetime, reason: str, message: str
    ) -> None:
        if telegram_id in self.failing:
            raise RuntimeError("db down")
        self.granted.append((telegram_id, duration))


def _service(users: _Users, subs: _Subscriptions) -> ReferralService:
    return ReferralService(users, subs, "bot")  # type: ignore[arg-type]


async def test_register_needs_existing_referrer() -> None:
    users = _Users(known={1})
    service = _service(users, _Subscriptions())
    assert await service.register(2, "ref-1")
    assert not await service.register(3, "ref-404")   # такого человека нет
    assert users.referrer_of == {2: 1}


async def test_first_play_rewards_both_once() -> None:
    users, subs = _Users(known={1}), _Subscriptions()
    service = _service(users, subs)
    await service.register(2, "ref-1")

    assert await service.reward_first_play(2, _NOW)
    assert not await service.reward_first_play(2, _NOW)   # второй просмотр — ничего

    assert subs.granted == [(2, timedelta(days=1)), (1, timedelta(days=1))]


async def test_referrer_reward_stops_at_cap_but_invitee_still_gets_day() -> None:
    users, subs = _Users(known={1}, rewarded=REFERRER_CAP), _Subscriptions()
    service = _service(users, subs)
    await service.register(2, "ref-1")

    await service.reward_first_play(2, _NOW)

    assert subs.granted == [(2, timedelta(days=1))]


async def test_uninvited_play_gives_nothing() -> None:
    users, subs = _Users(known={1}), _Subscriptions()
    assert not await _service(users, subs).reward_first_play(5, _NOW)
    assert subs.granted == []


async def test_failed_invitee_grant_returns_claim_for_retry() -> None:
    users, subs = _Users(known={1}), _Subscriptions(failing={2})
    service = _service(users, subs)
    await service.register(2, "ref-1")

    with pytest.raises(RuntimeError):
        await service.reward_first_play(2, _NOW)
    subs.failing.clear()

    assert await service.reward_first_play(2, _NOW)     # следующий просмотр повторил
    assert subs.granted == [(2, timedelta(days=1)), (1, timedelta(days=1))]


async def test_failed_referrer_grant_keeps_invitee_reward() -> None:
    users, subs = _Users(known={1}), _Subscriptions(failing={1})
    service = _service(users, subs)
    await service.register(2, "ref-1")

    assert await service.reward_first_play(2, _NOW)
    assert not await service.reward_first_play(2, _NOW)  # второго дня приглашённому нет
    assert subs.granted == [(2, timedelta(days=1))]
