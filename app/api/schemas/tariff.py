"""DTO тарифа для экрана пэйволла."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.domain.tariffs.catalog import full_price
from app.domain.tariffs.tariff import Tariff


class TariffOut(BaseModel):
    slug: str
    title_ru: str
    title_kk: str
    price_kzt: int
    price_xtr: int  # цена в Telegram Stars — для кнопки Stars в пэйволле
    days: int
    recurring: bool
    # Акция: зачёркнутая «было» и до какого момента цена действует (иначе null).
    full_price_kzt: int | None = None
    available_until: datetime | None = None

    @classmethod
    def from_domain(cls, tariff: Tariff) -> TariffOut:
        return cls(
            slug=tariff.slug,
            title_ru=tariff.title_ru,
            title_kk=tariff.title_kk,
            price_kzt=tariff.price_kzt,
            price_xtr=tariff.price_xtr,
            days=tariff.duration.days,
            recurring=tariff.recurring,
            full_price_kzt=full_price(tariff),
            available_until=tariff.available_until,
        )
