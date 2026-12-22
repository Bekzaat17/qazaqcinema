"""Тариф — неизменяемое value object."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class Tariff:
    slug: str
    title_ru: str
    title_kk: str
    price_kzt: int
    duration: timedelta
    price_xtr: int = 0       # цена в Telegram Stars (XTR); 0 → Stars для тарифа не продаём
    recurring: bool = False  # True → пригоден для авто-подписки (Telegram Stars, помесячно)
    # Акция: тариф продаётся строго ДО этого момента (aware). None — бессрочно.
    available_until: datetime | None = None
    # Купить можно один раз: любая не отклонённая заявка на этот тариф его «тратит».
    once_per_user: bool = False
    # Пока этот тариф продаётся человеку, тариф с этим slug ему не показываем — акция
    # стоит на его месте, а его цена служит зачёркнутой «было».
    replaces: str | None = None
