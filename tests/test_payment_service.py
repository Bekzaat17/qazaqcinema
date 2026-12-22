"""Юнит-тесты PaymentService на фейках (без БД, aiogram и HTTP).

Проверяем: initiate отдаёт инструкцию Kaspi и валидирует тариф/способ; submit_proof
заводит PENDING-заявку с file_id из подтверждения, уведомляет админов и ОТКРЫВАЕТ
доступ сразу; человек с `REJECT_LIMIT` отказов идёт прежним путём (PENDING_REVIEW);
при неизвестном тарифе — падает ДО побочных эффектов.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app.application.ports.payments import PaymentInstruction
from app.application.ports.receipts import ReceiptDocument
from app.application.ports.telegram import ProofRef
from app.application.services.payment_service import (
    REJECT_LIMIT,
    PaymentService,
    TariffUnavailableError,
    UnknownTariffError,
    UnsupportedMethodError,
)
from app.domain.entities.enums import PaymentMethod, PaymentStatus, UserStatus
from app.domain.entities.subscription import PaymentRequest
from app.domain.entities.user import User
from app.domain.payments.kaspi_receipt import ReceiptRules
from app.domain.tariffs.catalog import get_tariff
from app.domain.tariffs.tariff import Tariff

MONTH = get_tariff("1_month")
assert MONTH is not None
_NOW = datetime(2026, 12, 20, 17, 30, tzinfo=UTC)  # 22:30 по Астане
_BIN = "990602400437"


def _kaspi_pdf(amount: str = "290", seller: str = _BIN, number: str = "19205646952") -> str:
    """Текст фискального чека Kaspi: оплачено 20.12.2026 в 22:27 по Астане."""
    return (
        "Фискальный чек\nОплата совершена\n"
        f"{amount} ₸\nQazaqcinema\n№ чека QR{number}\n"
        "Дата и время\nпо Астане\n20.12.2026 22:27\n"
        f"ИИН/БИН продавца {seller}\nФП 928719944989\n"
    )


class _FakeKaspiProvider:
    method = PaymentMethod.KASPI

    async def initiate(self, user_id: int, tariff: Tariff) -> PaymentInstruction:
        return PaymentInstruction(
            method=PaymentMethod.KASPI,
            kaspi_number="87010000000",
            kaspi_name="QazaqCinema",
            payload=f"{user_id}:{tariff.slug}",
        )


class _FakePayments:
    def __init__(
        self, rejected: int = 0, used: set[str] | None = None, receipts: set[str] | None = None
    ) -> None:
        self.added: list[PaymentRequest] = []
        self.granted: list[tuple[int, datetime]] = []
        self._rejected = rejected
        self._used = used or set()
        self._receipts = receipts or set()

    async def receipt_used(self, receipt_no: str) -> bool:
        return receipt_no in self._receipts | {r.receipt_no for r in self.added}

    async def used_tariffs(self, user_id: int) -> set[str]:
        return self._used | {r.tariff for r in self.added if r.status is not PaymentStatus.REJECTED}

    async def add(self, request: PaymentRequest) -> PaymentRequest:
        request.id = len(self.added) + 1
        self.added.append(request)
        return request

    async def mark_granted(self, request_id: int, at: datetime) -> None:
        self.granted.append((request_id, at))

    async def count_rejected(self, user_id: int) -> int:
        return self._rejected


class _FakeUsers:
    def __init__(self) -> None:
        self.upserted: list[User] = []

    async def upsert(self, user: User) -> User:
        self.upserted.append(user)
        return user


class _FakeNotifier:
    def __init__(self) -> None:
        self.ack: list[tuple[int, bytes, str, str, str]] = []
        self.admin: list[tuple[int, int, str | None, str, ProofRef, bool]] = []
        self.notes: list[tuple[str, ...]] = []
        self.info: list[str] = []

    async def notify_admins(
        self, text: str, *, user_id: int | None = None, username: str | None = None
    ) -> None:
        self.info.append(text)

    async def acknowledge_payment_proof(
        self, telegram_id: int, proof: bytes, caption: str, *, filename: str, content_type: str
    ) -> ProofRef:
        self.ack.append((telegram_id, proof, caption, filename, content_type))
        return ProofRef("PROOF_FILE_ID", is_document=content_type == "application/pdf")

    async def send_payment_proof_to_admins(
        self,
        *,
        request_id: int,
        user_id: int,
        username: str | None,
        tariff_title: str,
        proof: ProofRef,
        access_open: bool,
        notes: tuple[str, ...] = (),
    ) -> None:
        self.admin.append((request_id, user_id, username, tariff_title, proof, access_open))
        self.notes.append(notes)


class _FakeSubscription:
    """Фейк `SubscriptionService`: важен сам факт вызова единой точки гранта."""

    def __init__(self) -> None:
        self.activated: list[tuple[int, str, datetime]] = []

    async def activate(self, user: User, tariff: Tariff, now: datetime) -> User:
        self.activated.append((user.telegram_id, tariff.slug, now))
        user.status = UserStatus.ACTIVE
        user.expires_at = now + tariff.duration
        return user


class _FakeReader:
    def __init__(self, text: str | None, generator: str = "Typst 0.15.1") -> None:
        self._doc = None if text is None else ReceiptDocument(text, generator)

    async def read_pdf(self, data: bytes) -> ReceiptDocument | None:
        return self._doc


def _service(
    providers: dict[PaymentMethod, _FakeKaspiProvider] | None = None,
    rejected: int = 0,
    *,
    pdf_text: str | None = None,
    used: set[str] | None = None,
    receipts: set[str] | None = None,
) -> tuple[PaymentService, _FakePayments, _FakeUsers, _FakeNotifier, _FakeSubscription]:
    payments = _FakePayments(rejected, used, receipts)
    users = _FakeUsers()
    notifier = _FakeNotifier()
    subscription = _FakeSubscription()
    if providers is None:
        providers = {PaymentMethod.KASPI: _FakeKaspiProvider()}
    service = PaymentService(
        providers,  # type: ignore[arg-type]
        payments,  # type: ignore[arg-type]
        users,  # type: ignore[arg-type]
        notifier,  # type: ignore[arg-type]
        subscription,  # type: ignore[arg-type]
        _FakeReader(pdf_text),
        ReceiptRules(seller_bin=_BIN),
    )
    return service, payments, users, notifier, subscription


async def test_initiate_returns_kaspi_instruction() -> None:
    service, *_ = _service()

    instruction = await service.initiate(42, "1_month", PaymentMethod.KASPI, _NOW)

    assert instruction.method is PaymentMethod.KASPI
    assert instruction.kaspi_number == "87010000000"
    assert instruction.payload == "42:1_month"


async def test_initiate_unknown_tariff_raises() -> None:
    service, *_ = _service()

    with pytest.raises(UnknownTariffError):
        await service.initiate(42, "nope", PaymentMethod.KASPI, _NOW)


async def test_initiate_unsupported_method_raises() -> None:
    # В карте только Kaspi — запрос Stars должен упасть (провайдер не зарегистрирован).
    service, *_ = _service(providers={PaymentMethod.KASPI: _FakeKaspiProvider()})

    with pytest.raises(UnsupportedMethodError):
        await service.initiate(42, "1_month", PaymentMethod.STARS, _NOW)


async def test_submit_proof_opens_access_immediately() -> None:
    service, payments, _users, notifier, subscription = _service()
    user = User(telegram_id=42, username="beka", status=UserStatus.NEW)

    request = await service.submit_proof(
        user, "1_month", b"jpegbytes", _NOW, filename="proof.jpg", content_type="image/jpeg"
    )

    assert request is not None
    # заявка PENDING с file_id, полученным при подтверждении приёма
    assert request.status is PaymentStatus.PENDING
    assert request.method is PaymentMethod.KASPI
    assert request.proof_file_id == "PROOF_FILE_ID"
    assert payments.added and payments.added[0].tariff == "1_month"
    # доступ открыт СЕЙЧАС, через единую точку гранта, и это отмечено на заявке
    assert subscription.activated == [(42, "1_month", _NOW)]
    assert payments.granted == [(request.id, _NOW)]
    assert request.granted_at == _NOW
    # чек ушёл админам с id заявки, казахским названием тарифа и признаком «доступ открыт»
    assert notifier.admin and notifier.admin[0][0] == request.id
    assert MONTH is not None
    assert notifier.admin[0][3] == MONTH.title_kk
    assert notifier.admin[0][5] is True
    # картинка → шлётся как photo (не document)
    assert notifier.admin[0][4].is_document is False


async def test_submit_proof_after_reject_limit_waits_for_admin() -> None:
    """Трижды отклонённый чек больше не открывает доступ сам — иначе отказ ничего не значит."""
    service, payments, users, notifier, subscription = _service(rejected=REJECT_LIMIT)
    user = User(telegram_id=42, username="beka", status=UserStatus.EXPIRED)

    request = await service.submit_proof(
        user, "1_month", b"jpegbytes", _NOW, filename="proof.jpg", content_type="image/jpeg"
    )

    assert request is not None
    assert subscription.activated == []
    assert payments.granted == []
    assert request.granted_at is None
    assert users.upserted and users.upserted[-1].status is UserStatus.PENDING_REVIEW
    # админам видно, что доступ НЕ открыт: их решение тут выдаёт подписку, а не отбирает
    assert notifier.admin[0][5] is False
    # человеку объяснили, почему он ждёт, а не получил доступ сразу
    assert str(REJECT_LIMIT) in notifier.ack[0][2]


async def test_submit_proof_with_active_subscription_has_no_side_effects() -> None:
    service, payments, users, notifier, subscription = _service()
    expires_at = _NOW + timedelta(days=1)
    user = User(telegram_id=42, status=UserStatus.ACTIVE, expires_at=expires_at)

    request = await service.submit_proof(
        user, "1_day", b"jpegbytes", _NOW, filename="proof.jpg", content_type="image/jpeg"
    )

    assert request is None
    assert user.expires_at == expires_at
    assert payments.added == []
    assert users.upserted == []
    assert notifier.ack == []
    assert notifier.admin == []
    assert subscription.activated == []


async def test_submit_proof_again_after_instant_access_does_not_extend() -> None:
    service, payments, _users, _notifier, subscription = _service()
    user = User(telegram_id=42)

    first = await service.submit_proof(
        user, "1_day", b"jpegbytes", _NOW, filename="proof.jpg", content_type="image/jpeg"
    )
    second = await service.submit_proof(
        user, "1_day", b"jpegbytes", _NOW, filename="proof.jpg", content_type="image/jpeg"
    )

    assert first is not None
    assert second is None
    assert len(payments.added) == 1
    assert len(subscription.activated) == 1
    assert user.expires_at == _NOW + timedelta(days=1)


async def test_submit_proof_after_subscription_expires_opens_access() -> None:
    service, payments, _users, _notifier, subscription = _service()
    user = User(telegram_id=42, status=UserStatus.ACTIVE, expires_at=_NOW)

    request = await service.submit_proof(
        user, "1_day", b"jpegbytes", _NOW, filename="proof.jpg", content_type="image/jpeg"
    )

    assert request is not None
    assert len(payments.added) == 1
    assert len(subscription.activated) == 1
    assert user.expires_at == _NOW + timedelta(days=1)


async def test_submit_proof_pdf_is_sent_as_document() -> None:
    # Kaspi отдаёт чек PDF-файлом → нотификатор должен пометить его документом,
    # чтобы и юзеру, и админам он ушёл через send_document, а не send_photo.
    service, _payments, _users, notifier, _subscription = _service()
    user = User(telegram_id=42, username="beka", status=UserStatus.NEW)

    await service.submit_proof(
        user, "1_month", b"%PDF-1.4", _NOW, filename="kaspi.pdf", content_type="application/pdf"
    )

    assert notifier.admin and notifier.admin[0][4].is_document is True


async def test_submit_proof_unknown_tariff_raises_before_side_effects() -> None:
    service, payments, users, notifier, subscription = _service()
    user = User(telegram_id=42, status=UserStatus.NEW)

    with pytest.raises(UnknownTariffError):
        await service.submit_proof(
            user, "nope", b"x", _NOW, filename="proof.jpg", content_type="image/jpeg"
        )

    assert payments.added == []
    assert users.upserted == []
    assert notifier.ack == []
    assert subscription.activated == []


async def _send_pdf(service: PaymentService, tariff: str = "1_day", user_id: int = 42):  # type: ignore[no-untyped-def]
    user = User(telegram_id=user_id, username="beka", status=UserStatus.NEW)
    request = await service.submit_proof(
        user, tariff, b"%PDF-1.7", _NOW, filename="kaspi.pdf", content_type="application/pdf"
    )
    return user, request


async def test_clean_kaspi_pdf_is_approved_without_admins() -> None:
    service, payments, _users, notifier, subscription = _service(pdf_text=_kaspi_pdf())

    _user, request = await _send_pdf(service)

    assert request is not None
    assert request.status is PaymentStatus.APPROVED
    assert request.auto_approved
    assert request.reviewed_at == _NOW
    assert request.receipt_no == "19205646952"
    assert request.receipt_amount == 290
    assert subscription.activated == [(42, "1_day", _NOW)]
    assert payments.granted == [(request.id, _NOW)]
    # карточки с кнопками нет — только справка «расталды»
    assert notifier.admin == []
    assert len(notifier.info) == 1 and "автоматты расталды" in notifier.info[0]


async def test_underpaid_pdf_waits_for_admin_without_access() -> None:
    service, payments, users, notifier, subscription = _service(pdf_text=_kaspi_pdf("250"))

    _user, request = await _send_pdf(service)

    assert request is not None
    assert request.status is PaymentStatus.PENDING
    assert subscription.activated == []
    assert payments.granted == []
    assert users.upserted[-1].status is UserStatus.PENDING_REVIEW
    assert notifier.admin[0][5] is False
    assert notifier.notes[0] == ("сома тарифтен аз",)


async def test_receipt_to_another_seller_waits_for_admin() -> None:
    service, _payments, _users, notifier, subscription = _service(
        pdf_text=_kaspi_pdf(seller="940722401095")
    )

    await _send_pdf(service)

    assert subscription.activated == []
    assert "төлем бізге емес (БСН басқа)" in notifier.notes[0]


async def test_same_receipt_twice_is_caught_and_not_stored_again() -> None:
    service, _payments, _users, notifier, subscription = _service(
        pdf_text=_kaspi_pdf(), receipts={"19205646952"}
    )

    _user, request = await _send_pdf(service)

    assert request is not None
    assert request.receipt_no is None  # номер занят первой заявкой (UNIQUE)
    assert subscription.activated == []
    assert notifier.notes[0] == ("бұл чек бұрын жіберілген",)


async def test_photo_still_opens_access_and_goes_to_admins() -> None:
    service, _payments, _users, notifier, subscription = _service(pdf_text=_kaspi_pdf())
    user = User(telegram_id=42, status=UserStatus.NEW)

    await service.submit_proof(
        user, "1_day", b"jpeg", _NOW, filename="proof.jpg", content_type="image/jpeg"
    )

    assert len(subscription.activated) == 1
    assert notifier.admin[0][5] is True
    assert notifier.notes[0] == ("сурет — көзбен тексеріңіз",)


async def test_clean_receipt_is_approved_even_after_three_rejections() -> None:
    service, _payments, _users, _notifier, subscription = _service(
        rejected=REJECT_LIMIT, pdf_text=_kaspi_pdf()
    )

    _user, request = await _send_pdf(service)

    assert request is not None and request.auto_approved
    assert len(subscription.activated) == 1


async def test_promo_is_checked_against_its_own_price() -> None:
    service, _payments, _users, _notifier, subscription = _service(pdf_text=_kaspi_pdf("990"))

    _user, request = await _send_pdf(service, "1_month_promo")

    assert request is not None and request.auto_approved
    assert subscription.activated == [(42, "1_month_promo", _NOW)]


async def test_promo_cannot_be_bought_twice() -> None:
    service, *_ = _service(used={"1_month_promo"})

    with pytest.raises(TariffUnavailableError):
        await service.initiate(42, "1_month_promo", PaymentMethod.KASPI, _NOW)
    with pytest.raises(TariffUnavailableError):
        await _send_pdf(service, "1_month_promo")


async def test_promo_is_not_sold_for_stars() -> None:
    kaspi = _FakeKaspiProvider()
    service, *_ = _service(providers={PaymentMethod.KASPI: kaspi, PaymentMethod.STARS: kaspi})

    with pytest.raises(UnsupportedMethodError):
        await service.initiate(42, "1_month_promo", PaymentMethod.STARS, _NOW)
