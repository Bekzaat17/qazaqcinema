"""Приведи друга (`domain/subscription/referral`): запомнить, кто пригласил, и наградить.

Кто пригласил — пишем только новичку, при самом первом /start по ссылке. Награду
выдаём за первый настоящий просмотр приглашённого (видео ушло в его личку), а не за
переход: переход ничего не стоит, просмотр — живой аккаунт с открытым чатом.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from app.application.ports.repositories import UserRepository
from app.application.services.subscription_service import SubscriptionService
from app.domain.subscription.referral import (
    REFERRER_CAP,
    REWARD,
    referral_url,
    referrer_from,
)

logger = logging.getLogger(__name__)

_INVITEE_DM = "🎁 Сізді досыңыз шақырды — сыйлыққа 1 күн тегін қолжетімділік!"
_REFERRER_DM = "🎉 Сіз шақырған дос алғашқы фильмін көрді — сізге 1 күн тегін қолжетімділік!"
REASON = "referral"


@dataclass(frozen=True, slots=True)
class ReferralStats:
    link: str
    invited: int
    rewarded: int
    cap: int


class ReferralService:
    def __init__(
        self, users: UserRepository, subscriptions: SubscriptionService, bot_username: str
    ) -> None:
        self._users = users
        self._subscriptions = subscriptions
        self._bot = bot_username

    async def register(self, invitee: int, payload: str | None) -> bool:
        """Новичок пришёл по ссылке `ref-<id>`: запомнить пригласившего. True — записали."""
        referrer = referrer_from(payload, invitee)
        if referrer is None or await self._users.get(referrer) is None:
            return False
        return await self._users.set_referrer(invitee, referrer)

    async def reward_first_play(self, invitee: int, now: datetime) -> bool:
        """Первый просмотр приглашённого: сутки ему и (до потолка) пригласившему.

        Захват награды атомарен (`claim_referral_reward`): второй «Көру» ничего не даёт.
        Не удалось выдать подарок приглашённому — захват возвращаем, следующий просмотр
        повторит. Сбой на пригласившем уже не откатываем: приглашённый свой день получил,
        и повтор подарил бы ему второй.
        """
        referrer = await self._users.claim_referral_reward(invitee, now)
        if referrer is None:
            return False
        try:
            await self._subscriptions.grant_bonus(invitee, REWARD, now, REASON, _INVITEE_DM)
        except Exception:
            await self._users.release_referral_reward(invitee)
            raise
        _, rewarded = await self._users.referral_stats(referrer)
        if rewarded <= REFERRER_CAP:
            try:
                await self._subscriptions.grant_bonus(
                    referrer, REWARD, now, REASON, _REFERRER_DM
                )
            except Exception:
                logger.exception("Подарок пригласившему %s не выдан", referrer)
        return True

    async def stats(self, telegram_id: int) -> ReferralStats:
        invited, rewarded = await self._users.referral_stats(telegram_id)
        return ReferralStats(
            link=referral_url(self._bot, telegram_id),
            invited=invited,
            rewarded=rewarded,
            cap=REFERRER_CAP,
        )
