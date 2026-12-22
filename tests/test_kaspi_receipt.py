"""Разбор и проверка фискального чека Kaspi (домен, без PDF и БД).

Тексты — синтетические копии реальных чеков: русский (генератор WeasyPrint), казахский и
«перемешанный» невидимыми символами (генератор Typst). Персональных данных нет.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.domain.catalog.daily import TZ
from app.domain.payments.kaspi_receipt import (
    ReceiptProblem,
    ReceiptRules,
    check_receipt,
    is_hard,
    parse_kaspi_receipt,
)

_BIN = "990602400437"
_RULES = ReceiptRules(seller_bin=_BIN)
_PAID = datetime(2026, 12, 20, 22, 27, tzinfo=TZ)
_NOW = _PAID + timedelta(minutes=3)

_RU = """Фискальный чек
Оплата совершена
1 290 ₸
Qazaqcinema
ИП TEST
Продажа
Qazaqcinema
1 шт. x 1 290 ₸ 1 290 ₸
№ чека QR19205646952
Дата и время
по Астане
20.12.2026 22:27
Оплачено с Kaspi Gold
ИИН/БИН продавца 990602400437
ФИО покупателя Тест Т.
РНМ 590504598336
ФП 928719944989
ОФД Kaspi ОФД
"""

_KK = """Фискалдық түбіртек
Төлем жасалды
290 ₸
Qazaqcinema
Сату
1 дн. x 290 ₸ 290 ₸
Түбіртек № QR19205646953
Күні мен уақыты
(Астана)
20.12.2026 22:27
Сатушының ЖСН/БСН 990602400437
ФБ 928719944989
ФДО Kaspi ОФД
"""

# Так выглядит текстовый слой нового чека: zero-width space внутри номера, даты и БИН.
_ZW = "\u200b"
_MIXED = (
    _RU.replace("QR19205646952", f"QR{_ZW}19205{_ZW}6{_ZW}46952")
    .replace("20.12.2026 22:27", f"20.12.2026{_ZW} 22:{_ZW}27")
    .replace("990602400437", f"9906{_ZW}024{_ZW}004{_ZW}37")
)


def _check(text: str, *, price: int = 1290, generator: str = "Typst 0.15.1",
           now: datetime = _NOW, duplicate: bool = False) -> tuple[ReceiptProblem, ...]:
    receipt = parse_kaspi_receipt(text, generator)
    return check_receipt(receipt, _RULES, price_kzt=price, now=now, duplicate=duplicate)


def test_russian_receipt_is_parsed_field_by_field() -> None:
    receipt = parse_kaspi_receipt(_RU, "WeasyPrint 70.0")

    assert receipt.is_fiscal
    assert receipt.amount_kzt == 1290
    assert receipt.number == "19205646952"
    assert receipt.paid_at == _PAID
    assert receipt.seller_bin == _BIN


def test_kazakh_receipt_is_parsed_too() -> None:
    receipt = parse_kaspi_receipt(_KK, "Typst 0.15.1")

    assert receipt.is_fiscal
    assert receipt.amount_kzt == 290
    assert receipt.number == "19205646953"
    assert receipt.seller_bin == _BIN


def test_invisible_characters_do_not_hide_number_date_and_seller() -> None:
    receipt = parse_kaspi_receipt(_MIXED, "Typst 0.15.1")

    assert receipt.number == "19205646952"
    assert receipt.paid_at == _PAID
    assert receipt.seller_bin == _BIN


def test_clean_receipt_for_the_right_price_has_no_problems() -> None:
    assert _check(_RU) == ()
    assert _check(_KK, price=290) == ()


def test_overpayment_is_not_a_problem() -> None:
    assert _check(_RU, price=990) == ()


def test_underpayment_is_hard() -> None:
    problems = _check(_KK, price=1290)

    assert problems == (ReceiptProblem.AMOUNT_LOW,)
    assert is_hard(problems)


def test_payment_to_another_seller_is_hard() -> None:
    problems = _check(_RU.replace(_BIN, "940722401095"))

    assert ReceiptProblem.WRONG_SELLER in problems
    assert is_hard(problems)


def test_any_other_pdf_is_not_a_receipt() -> None:
    problems = _check("Билет пайдалану ережелері\n15.11.2026 19:00\nБағасы 2000 KZT")

    assert problems == (ReceiptProblem.NOT_RECEIPT,)
    assert is_hard(problems)


def test_repeated_receipt_number_is_hard() -> None:
    problems = _check(_RU, duplicate=True)

    assert problems == (ReceiptProblem.DUPLICATE,)
    assert is_hard(problems)


def test_old_receipt_goes_to_people_but_is_soft() -> None:
    problems = _check(_RU, now=_PAID + _RULES.max_age + timedelta(minutes=1))

    assert problems == (ReceiptProblem.TOO_OLD,)
    assert not is_hard(problems)


def test_receipt_dated_in_the_future_is_flagged() -> None:
    problems = _check(_RU, now=_PAID - timedelta(hours=1))

    assert problems == (ReceiptProblem.FROM_FUTURE,)
    assert not is_hard(problems)


def test_pdf_edited_in_another_program_is_flagged() -> None:
    problems = _check(_RU, generator="Microsoft Word")

    assert problems == (ReceiptProblem.UNKNOWN_GENERATOR,)
    assert not is_hard(problems)
