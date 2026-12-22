"""Фискальный чек Kaspi: разбор текста PDF и проверка перед автоматическим одобрением.

Kaspi отдаёт чек оплаты по QR/ссылке PDF-файлом с текстовым слоем: сумма, получатель
(ИИН/БИН продавца), номер чека `QR…`, дата и время по Астане, фискальный признак. Чек
бывает на русском («Фискальный чек») и на казахском («Фискалдық түбіртек») — разбор
понимает оба.

⚠️ Kaspi вставляет в текст невидимые символы (zero-width space) посреди чисел и слов:
`QR​191117​7​3​193`. Без их вычистки ни номер, ни дата не находятся, а чек выглядит
поддельным. Поэтому любой разбор начинается с `normalize`.

Решение «одобрить сам или отдать людям» — `check_receipt`: список проблем. Пустой —
одобряем без админа. Проблемы делятся на «жёсткие» (`HARD_PROBLEMS`: не тот получатель,
не та сумма, не чек вовсе, повтор номера) — доступ авансом НЕ открываем, решает админ, — и
«мягкие» (старая дата, неизвестный генератор PDF, фото вместо PDF): доступ открыт как
раньше, но чек уходит админам с пометкой, что смотреть.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.catalog.daily import TZ

# Невидимые символы, которыми Kaspi «перемешивает» текст чека, и неразрывные пробелы,
# которыми он же разделяет разряды суммы.
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_SPACES = dict.fromkeys(map(ord, "\u00a0\u202f\u2007\u2009"), " ")

_HEADERS = ("Фискальный чек", "Фискалдық түбіртек")
_PAID = ("Оплата совершена", "Төлем жасалды")
# Сумма — отдельной строкой «1 290 ₸»; первая такая строка — итог чека.
_AMOUNT = re.compile(r"^\s*(\d{1,3}(?: \d{3})*)\s*₸\s*$", re.MULTILINE)
_NUMBER = re.compile(r"\bQR(\d{8,})")
_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}):(\d{2})")
_SELLER = re.compile(r"(?:ИИН/БИН продавца|Сатушының ЖСН/БСН)\s*(\d{12})")
_FISCAL_SIGN = re.compile(r"^\s*(?:ФП|ФБ)\s+\d+", re.MULTILINE)


def normalize(text: str) -> str:
    """Убрать невидимые символы и свести экзотические пробелы к обычному."""
    return text.translate(_INVISIBLE).translate(_SPACES)


@dataclass(frozen=True, slots=True)
class KaspiReceipt:
    """Что удалось вынуть из текста. None — поля в чеке нет (или это не чек Kaspi)."""

    is_fiscal: bool              # заголовок «фискальный чек», «оплата совершена», ФП
    amount_kzt: int | None
    number: str | None           # номер чека без префикса QR — уникален у Kaspi
    paid_at: datetime | None     # aware, по Астане
    seller_bin: str | None
    generator: str               # Producer/Creator PDF — чем сгенерирован файл


def parse_kaspi_receipt(text: str, generator: str = "") -> KaspiReceipt:
    text = normalize(text)
    amount = _AMOUNT.search(text)
    number = _NUMBER.search(text)
    seller = _SELLER.search(text)
    return KaspiReceipt(
        is_fiscal=(
            any(h in text for h in _HEADERS)
            and any(p in text for p in _PAID)
            and _FISCAL_SIGN.search(text) is not None
        ),
        amount_kzt=int(amount.group(1).replace(" ", "")) if amount else None,
        number=number.group(1) if number else None,
        paid_at=_parse_date(text),
        seller_bin=seller.group(1) if seller else None,
        generator=generator,
    )


def _parse_date(text: str) -> datetime | None:
    match = _DATE.search(text)
    if match is None:
        return None
    day, month, year, hour, minute = map(int, match.groups())
    try:
        return datetime(year, month, day, hour, minute, tzinfo=TZ)
    except ValueError:
        return None


class ReceiptProblem(StrEnum):
    """Почему чек нельзя одобрить без человека."""

    PHOTO = "photo"                    # картинка: читать её некому, смотрит админ
    UNREADABLE = "unreadable"          # PDF без текста (скан) или битый файл
    NOT_RECEIPT = "not_receipt"        # в файле текст, но это не фискальный чек Kaspi
    WRONG_SELLER = "wrong_seller"      # оплачено не нам
    AMOUNT_LOW = "amount_low"          # заплачено меньше цены тарифа
    DUPLICATE = "duplicate"            # этот чек уже присылали
    TOO_OLD = "too_old"                # оплачено давно — мог быть чужой старый чек
    FROM_FUTURE = "from_future"        # дата позже «сейчас» — правленый файл
    UNKNOWN_GENERATOR = "unknown_generator"  # PDF сделан не генератором Kaspi


# Жёсткие проблемы: авансом доступ не открываем — это почти наверняка не наша оплата.
# Всё остальное — повод показать чек людям, но не повод держать честного человека ночью
# перед пэйволлом (доступ открыт, админ может отобрать).
HARD_PROBLEMS = frozenset(
    {
        ReceiptProblem.NOT_RECEIPT,
        ReceiptProblem.WRONG_SELLER,
        ReceiptProblem.AMOUNT_LOW,
        ReceiptProblem.DUPLICATE,
    }
)

# Подписи для карточки админа (язык админ-карточек — казахский, как и остальное в боте).
PROBLEM_LABELS_KK: dict[ReceiptProblem, str] = {
    ReceiptProblem.PHOTO: "сурет — көзбен тексеріңіз",
    ReceiptProblem.UNREADABLE: "PDF оқылмады (мәтіні жоқ)",
    ReceiptProblem.NOT_RECEIPT: "Kaspi фискалдық чегі емес",
    ReceiptProblem.WRONG_SELLER: "төлем бізге емес (БСН басқа)",
    ReceiptProblem.AMOUNT_LOW: "сома тарифтен аз",
    ReceiptProblem.DUPLICATE: "бұл чек бұрын жіберілген",
    ReceiptProblem.TOO_OLD: "чек ескі",
    ReceiptProblem.FROM_FUTURE: "чектің күні болашақта",
    ReceiptProblem.UNKNOWN_GENERATOR: "PDF Kaspi-де жасалмаған сияқты",
}


@dataclass(frozen=True, slots=True)
class ReceiptRules:
    """Чего ждём от чека. Данные: продавец из env, остальное — числа здесь.

    `generators` — подстроки Producer/Creator, которыми Kaspi собирает PDF. Kaspi сменил
    генератор (WeasyPrint → Typst) посреди декабря, и сменит ещё: новый генератор — мягкая
    проблема, админ увидит пометку и допишет его сюда строкой.
    """

    seller_bin: str
    max_age: timedelta = timedelta(hours=72)
    clock_skew: timedelta = timedelta(minutes=10)
    generators: tuple[str, ...] = ("WeasyPrint", "Typst")


def check_receipt(
    receipt: KaspiReceipt,
    rules: ReceiptRules,
    *,
    price_kzt: int,
    now: datetime,
    duplicate: bool,
) -> tuple[ReceiptProblem, ...]:
    """Проблемы чека в порядке важности; пустой кортеж — можно одобрять автоматически."""
    if not receipt.is_fiscal or receipt.amount_kzt is None or receipt.number is None:
        return (ReceiptProblem.NOT_RECEIPT,)
    problems: list[ReceiptProblem] = []
    if receipt.seller_bin != rules.seller_bin:
        problems.append(ReceiptProblem.WRONG_SELLER)
    if receipt.amount_kzt < price_kzt:
        problems.append(ReceiptProblem.AMOUNT_LOW)
    if duplicate:
        problems.append(ReceiptProblem.DUPLICATE)
    if receipt.paid_at is None or receipt.paid_at < now - rules.max_age:
        problems.append(ReceiptProblem.TOO_OLD)
    elif receipt.paid_at > now + rules.clock_skew:
        problems.append(ReceiptProblem.FROM_FUTURE)
    if not any(g in receipt.generator for g in rules.generators):
        problems.append(ReceiptProblem.UNKNOWN_GENERATOR)
    return tuple(problems)


def is_hard(problems: tuple[ReceiptProblem, ...]) -> bool:
    return any(p in HARD_PROBLEMS for p in problems)
