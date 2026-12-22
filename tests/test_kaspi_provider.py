"""Юнит-тест KaspiManualProvider: способ перевода включается заполненностью env.

Контракт («оплата — данные»): PAY_KASPI_NUMBER → перевод по номеру, PAY_KASPI_LINK →
оплата по ссылке. Пустой параметр → соответствующее поле `None` (фронт скрывает способ).
Заданы оба → доступны оба; задан один — только он.
"""

from __future__ import annotations

from app.domain.entities.enums import PaymentMethod
from app.domain.tariffs.catalog import get_tariff
from app.infrastructure.payments.kaspi import KaspiManualProvider

MONTH = get_tariff("1_month")
assert MONTH is not None


async def test_both_number_and_link_available() -> None:
    provider = KaspiManualProvider("87010000000", "QazaqCinema", "https://pay.kaspi.kz/pay/x")

    instruction = await provider.initiate(42, MONTH)

    assert instruction.method is PaymentMethod.KASPI
    assert instruction.kaspi_number == "87010000000"
    assert instruction.kaspi_name == "QazaqCinema"
    assert instruction.kaspi_link == "https://pay.kaspi.kz/pay/x"
    assert instruction.payload == "42:1_month"


async def test_number_only_hides_link() -> None:
    provider = KaspiManualProvider("87010000000", "QazaqCinema", "")

    instruction = await provider.initiate(42, MONTH)

    assert instruction.kaspi_number == "87010000000"
    assert instruction.kaspi_name == "QazaqCinema"
    assert instruction.kaspi_link is None


async def test_link_only_hides_number() -> None:
    provider = KaspiManualProvider("", "", "https://pay.kaspi.kz/pay/x")

    instruction = await provider.initiate(42, MONTH)

    assert instruction.kaspi_link == "https://pay.kaspi.kz/pay/x"
    assert instruction.kaspi_number is None
    assert instruction.kaspi_name is None


async def test_tariff_link_with_fixed_amount_beats_shared_link() -> None:
    """Ссылка с суммой тарифа — вводить сумму руками не нужно; без неё — общая."""
    provider = KaspiManualProvider(
        "", "", "https://pay.kaspi.kz/pay/any", {"1_month": "https://pay.kaspi.kz/pay/m"}
    )
    month = await provider.initiate(1, MONTH)
    day = await provider.initiate(1, get_tariff("1_day"))  # type: ignore[arg-type]

    assert (month.kaspi_link, month.kaspi_amount_fixed) == ("https://pay.kaspi.kz/pay/m", True)
    assert (day.kaspi_link, day.kaspi_amount_fixed) == ("https://pay.kaspi.kz/pay/any", False)


def test_tariff_links_env_format() -> None:
    from app.config.settings import PaymentsConfig

    config = PaymentsConfig(kaspi_tariff_links=" 1_day=https://a , 1_month=https://b?x=1,bad")
    assert config.kaspi_links_by_tariff == {"1_day": "https://a", "1_month": "https://b?x=1"}
