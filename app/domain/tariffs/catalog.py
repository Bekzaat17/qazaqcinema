"""Тарифная сетка (данные).

Добавить/изменить тариф = правка этого словаря. Бизнес-логика (расчёт срока,
оплата) не меняется — Open/Closed. `recurring=True` помечает тариф, пригодный
для авто-подписки Telegram Stars (только помесячный период).

Акционный тариф — тоже строка данных: срок продажи (`available_until`), «один раз на
человека» (`once_per_user`) и чьё место он занимает (`replaces`). Кому что показывать —
`offered_tariffs`, принимать ли оплату — `accepts_payment`. Из словаря акция после срока
НЕ удаляется: по ней живут заявки, отзыв и истечение подписок, купленных в срок.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta

from app.domain.catalog.daily import TZ
from app.domain.tariffs.tariff import Tariff

# Человек открыл оплату акции за минуту до конца, а чек прислал после: оплату принимаем.
PROOF_GRACE = timedelta(hours=24)

TARIFFS: dict[str, Tariff] = {
    # 1 сутки — разовый «тестовый» доступ, чтобы попробовать кинотеатр.
    "1_day": Tariff("1_day", "1 день", "1 күн", 290, timedelta(days=1), price_xtr=50),
    # 1 месяц — основной тариф; recurring → пригоден для авто-подписки Telegram Stars.
    "1_month": Tariff(
        "1_month", "1 месяц", "1 ай", 1290, timedelta(days=30), price_xtr=200, recurring=True
    ),
    # Новогодняя акция: месяц за 990 ₸, по 31 января включительно, один раз на человека.
    # Без Stars (price_xtr=0): авто-подписка Stars продлевала бы акционную цену вечно.
    "1_month_promo": Tariff(
        "1_month_promo",
        "1 месяц",
        "1 ай",
        990,
        timedelta(days=30),
        available_until=datetime(2027, 2, 1, tzinfo=TZ),
        once_per_user=True,
        replaces="1_month",
    ),
}


def get_tariff(slug: str) -> Tariff | None:
    return TARIFFS.get(slug)


def all_tariffs() -> list[Tariff]:
    return list(TARIFFS.values())


def is_offered(tariff: Tariff, now: datetime, used: Collection[str]) -> bool:
    """Продаётся ли тариф этому человеку сейчас. `used` — slug его не отклонённых заявок."""
    if tariff.available_until is not None and now >= tariff.available_until:
        return False
    return not (tariff.once_per_user and tariff.slug in used)


def accepts_payment(tariff: Tariff, now: datetime, used: Collection[str]) -> bool:
    """Принять ли чек за тариф: как `is_offered`, но с запасом после конца акции."""
    if tariff.once_per_user and tariff.slug in used:
        return False
    return tariff.available_until is None or now < tariff.available_until + PROOF_GRACE


def offered_tariffs(now: datetime, used: Collection[str] = ()) -> list[Tariff]:
    """Витрина пэйволла: что человеку продаётся сейчас, акция — на месте заменённого."""
    offered = [t for t in TARIFFS.values() if is_offered(t, now, used)]
    replacing = {t.replaces: t for t in offered if t.replaces}
    shown: list[Tariff] = []
    for tariff in offered:
        if tariff.replaces:
            continue  # встанет на место заменённого ниже
        shown.append(replacing.get(tariff.slug, tariff))
    return shown


def full_price(tariff: Tariff) -> int | None:
    """Зачёркнутая цена акции — цена заменённого тарифа; у обычного тарифа None."""
    replaced = TARIFFS.get(tariff.replaces) if tariff.replaces else None
    return replaced.price_kzt if replaced else None
