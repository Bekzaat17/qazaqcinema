"""Оплата: старт (реквизиты/инвойс) и приём чека Kaspi.

`initiate` выбирает `PaymentProvider` по способу (Strategy) и отдаёт инструкцию, что
показать пользователю. `submit_proof` (Kaspi) принимает чек — картинку (скриншот) или
PDF (чек из Kaspi): подтверждает приём пользователю (и тем же send получает telegram
`file_id` + тип медиа в `ProofRef`), заводит `PaymentRequest(PENDING)` и отправляет чек
админам с кнопками ✅/❌.

⚠️ Доступ открывается СРАЗУ, не дожидаясь модератора: админы не круглосуточны, и чек,
присланный ночью, иначе лежал бы до утра — человек заплатил и смотрит на пэйволл.
Модерация после этого работает как отзыв: ✅ ничего не меняет, ❌ забирает доступ
(`PaymentModerationService`). Выдача идёт через `SubscriptionService.activate` — способ
оплаты только зовёт единую точку гранта, своей активации у него нет.

Исключение — человек, у которого уже `REJECT_LIMIT` отклонённых чеков: его заявка идёт
прежним путём (`PENDING_REVIEW`, решает админ). Без этого правила отказ не значил бы
ничего — тот же скриншот заливается снова, и доступ снова открыт.

PDF-чек Kaspi проверяется автоматически (`domain/payments/kaspi_receipt`): получатель,
сумма, номер (не присылали ли раньше), дата, генератор файла. Чистый чек одобряется
сразу, без людей — админам уходит только короткое «расталды». Жёсткая проблема (не нам,
недоплата, повтор, не чек) — доступ НЕ открываем, решает админ. Мягкая (старая дата,
другой генератор, фото) — всё как раньше: доступ сразу, карточка админам с пометкой.
Проверка выключена (`receipt_rules=None`, не задан БИН продавца) → все чеки идут людям.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from html import escape

from app.application.ports.payments import PaymentInstruction, PaymentProvider
from app.application.ports.receipts import ReceiptReader
from app.application.ports.repositories import PaymentRepository, UserRepository
from app.application.ports.telegram import AdminsUnreachableError, TelegramNotifier
from app.application.services.subscription_service import SubscriptionService
from app.domain.catalog.daily import TZ
from app.domain.entities.enums import PaymentMethod, PaymentStatus, UserStatus
from app.domain.entities.subscription import PaymentRequest
from app.domain.entities.user import User
from app.domain.errors import AppError
from app.domain.mention import mention_html
from app.domain.payments.kaspi_receipt import (
    PROBLEM_LABELS_KK,
    KaspiReceipt,
    ReceiptProblem,
    ReceiptRules,
    check_receipt,
    is_hard,
    parse_kaspi_receipt,
)
from app.domain.tariffs.catalog import accepts_payment, get_tariff, is_offered
from app.domain.tariffs.tariff import Tariff

logger = logging.getLogger(__name__)


class PaymentError(AppError):
    """Ошибка оплаты уровня приложения; презентация мапит её в 4xx."""


class UnknownTariffError(PaymentError):
    """Тариф с таким slug не существует."""


class UnsupportedMethodError(PaymentError):
    """Для способа оплаты не зарегистрирован провайдер."""


class TariffUnavailableError(PaymentError):
    """Тариф есть, но этому человеку сейчас не продаётся (акция кончилась или уже куплена)."""


# Сколько отклонённых чеков в истории закрывают мгновенный доступ. Данные, не логика:
# ужесточить — правка числа. Три, а не один: первый отказ бывает и честной ошибкой
# (не тот файл, не та сумма), а вот третий — это уже система.
REJECT_LIMIT = 3

_PROOF_ACK_KK = "🧾 Чек қабылданды — қолжетімділік бірден ашылды."
_PROOF_ACK_AUTO_KK = "✅ Чек тексерілді — қолжетімділік ашылды. Рақмет!"
# Жёсткая проблема чека: доступ не открываем, но и не обвиняем — бывает честная ошибка
# (не та сумма, не тот файл). Человек должен понять, что делать, а не идти в поддержку.
_PROOF_ACK_REVIEW_KK = (
    "🧾 Чегіңіз қабылданды, бірақ оны автоматты түрде растай алмадық "
    "(сома, алушы не чектің өзі сәйкес келмейді).\n"
    "Әкімші қолмен тексеріп, нәтижесін хабарлайды."
)
# Тому, кому уже трижды отказывали, честно объясняем, почему у него всё по-старому:
# молчаливое ожидание он прочитает как поломку и пойдёт в поддержку.
_PROOF_ACK_MANUAL_KK = (
    "🧾 Чегіңіз қабылданды.\n"
    f"Бұрын {REJECT_LIMIT} төлеміңіз расталмағандықтан, бұл чекті әкімші қолмен "
    "тексереді — нәтижесін хабарлаймыз."
)


@dataclass(frozen=True, slots=True)
class ReceiptCheck:
    """Итог автоматической проверки чека. Пустые `problems` — одобряем без людей."""

    problems: tuple[ReceiptProblem, ...]
    receipt: KaspiReceipt | None = None
    # Номер чека, который можно сохранить: у повторного чека он уже занят (UNIQUE).
    receipt_no: str | None = field(default=None)

    @property
    def clean(self) -> bool:
        return not self.problems


class PaymentService:
    def __init__(
        self,
        providers: Mapping[PaymentMethod, PaymentProvider],
        payments: PaymentRepository,
        users: UserRepository,
        notifier: TelegramNotifier,
        subscription: SubscriptionService,
        receipts: ReceiptReader | None = None,
        receipt_rules: ReceiptRules | None = None,
    ) -> None:
        self._providers = providers
        self._payments = payments
        self._users = users
        self._notifier = notifier
        self._subscription = subscription
        self._receipts = receipts
        self._receipt_rules = receipt_rules

    async def initiate(
        self, user_id: int, tariff_slug: str, method: PaymentMethod, now: datetime
    ) -> PaymentInstruction:
        """Вернуть инструкцию по оплате (реквизиты Kaspi / ссылку инвойса Stars)."""
        tariff = get_tariff(tariff_slug)
        if tariff is None:
            raise UnknownTariffError(tariff_slug)
        provider = self._providers.get(method)
        if provider is None or (method is PaymentMethod.STARS and tariff.price_xtr <= 0):
            raise UnsupportedMethodError(method.value)
        if not is_offered(tariff, now, await self._used(tariff, user_id)):
            raise TariffUnavailableError(tariff_slug)
        return await provider.initiate(user_id, tariff)

    async def used_tariffs(self, user_id: int) -> set[str]:
        """Тарифы, которые человек уже «потратил» (для витрины акций)."""
        return await self._payments.used_tariffs(user_id)

    async def _used(self, tariff: Tariff, user_id: int) -> set[str]:
        # Лишний запрос в БД — только ради акций «один раз на человека».
        return await self._payments.used_tariffs(user_id) if tariff.once_per_user else set()

    async def _check_receipt(
        self, proof: bytes, content_type: str, tariff: Tariff, now: datetime
    ) -> ReceiptCheck:
        if self._receipts is None or self._receipt_rules is None:
            return ReceiptCheck((ReceiptProblem.PHOTO,))
        if content_type != "application/pdf":
            return ReceiptCheck((ReceiptProblem.PHOTO,))
        document = await self._receipts.read_pdf(proof)
        if document is None or not document.text.strip():
            return ReceiptCheck((ReceiptProblem.UNREADABLE,))
        receipt = parse_kaspi_receipt(document.text, document.generator)
        duplicate = receipt.number is not None and await self._payments.receipt_used(
            receipt.number
        )
        problems = check_receipt(
            receipt, self._receipt_rules, price_kzt=tariff.price_kzt, now=now, duplicate=duplicate
        )
        return ReceiptCheck(problems, receipt, None if duplicate else receipt.number)

    async def submit_proof(
        self,
        user: User,
        tariff_slug: str,
        proof: bytes,
        now: datetime,
        *,
        filename: str,
        content_type: str,
    ) -> PaymentRequest | None:
        """Принять чек Kaspi: открыть доступ, завести заявку, уведомить админов.

        `filename`/`content_type` — чек может быть картинкой (скриншот) или PDF (чек из
        Kaspi); нотификатор по ним решит, слать photo или document.

        Порядок намеренный: подтверждаем приём (и тем же вызовом получаем `ProofRef`) →
        заводим заявку → отдаём её админам → и только потом открываем доступ. Уведомление
        админов идёт ДО выдачи, потому что доступ без карточки в админ-чате никто не
        отзовёт: чек, о котором не узнали, проверить некому.
        """
        tariff = get_tariff(tariff_slug)
        if tariff is None:
            raise UnknownTariffError(tariff_slug)
        # Старая форма оплаты может остаться открытой после активации подписки.
        # Повторный чек при действующем доступе не создаёт заявку и не добавляет срок.
        if user.has_active_access(now):
            return None
        if not accepts_payment(tariff, now, await self._used(tariff, user.telegram_id)):
            raise TariffUnavailableError(tariff_slug)

        check = await self._check_receipt(proof, content_type, tariff, now)
        if check.clean:
            return await self._auto_approve(
                user, tariff, check, proof, now, filename=filename, content_type=content_type
            )
        instant = not is_hard(check.problems) and (
            await self._payments.count_rejected(user.telegram_id) < REJECT_LIMIT
        )
        if instant:
            ack = _PROOF_ACK_KK
        elif is_hard(check.problems):
            ack = _PROOF_ACK_REVIEW_KK
        else:
            ack = _PROOF_ACK_MANUAL_KK
        proof_ref = await self._notifier.acknowledge_payment_proof(
            user.telegram_id, proof, ack, filename=filename, content_type=content_type
        )
        request = await self._payments.add(
            PaymentRequest(
                user_id=user.telegram_id,
                tariff=tariff.slug,
                method=PaymentMethod.KASPI,
                status=PaymentStatus.PENDING,
                proof_file_id=proof_ref.file_id,
                receipt_no=check.receipt_no,
                receipt_amount=check.receipt.amount_kzt if check.receipt else None,
            )
        )
        assert request.id is not None  # репозиторий проставляет id при вставке
        await self._notifier.send_payment_proof_to_admins(
            request_id=request.id,
            user_id=user.telegram_id,
            username=user.username,
            tariff_title=_tariff_label(tariff),
            proof=proof_ref,
            access_open=instant,
            notes=tuple(PROBLEM_LABELS_KK[p] for p in check.problems),
        )
        if not instant:
            user.status = UserStatus.PENDING_REVIEW
            await self._users.upsert(user)
            return request
        await self._subscription.activate(user, tariff, now)
        await self._payments.mark_granted(request.id, now)
        request.granted_at = now
        return request

    async def _auto_approve(
        self,
        user: User,
        tariff: Tariff,
        check: ReceiptCheck,
        proof: bytes,
        now: datetime,
        *,
        filename: str,
        content_type: str,
    ) -> PaymentRequest:
        """Чек прошёл все проверки: заявка сразу APPROVED, доступ открыт, админам — справка.

        Справка без кнопок: решать нечего. Её недоставка не роняет оплату — человек
        заплатил и уже получил доступ, а потерянное «расталды» админ переживёт.
        """
        assert check.receipt is not None
        proof_ref = await self._notifier.acknowledge_payment_proof(
            user.telegram_id, proof, _PROOF_ACK_AUTO_KK, filename=filename,
            content_type=content_type,
        )
        request = await self._payments.add(
            PaymentRequest(
                user_id=user.telegram_id,
                tariff=tariff.slug,
                method=PaymentMethod.KASPI,
                status=PaymentStatus.APPROVED,
                proof_file_id=proof_ref.file_id,
                reviewed_at=now,
                receipt_no=check.receipt_no,
                receipt_amount=check.receipt.amount_kzt,
                auto_approved=True,
            )
        )
        assert request.id is not None
        await self._subscription.activate(user, tariff, now)
        await self._payments.mark_granted(request.id, now)
        request.granted_at = now
        try:
            await self._notifier.notify_admins(
                _auto_note(request.id, user, tariff, check.receipt),
                user_id=user.telegram_id,
                username=user.username,
            )
        except AdminsUnreachableError:
            logger.warning("Справка об автоодобрении чека №%s не дошла до админов", request.id)
        return request


def _tariff_label(tariff: Tariff) -> str:
    """Название тарифа для админа: акцию надо отличать от обычного месяца."""
    return f"{tariff.title_kk} (акция {tariff.price_kzt} ₸)" if tariff.replaces else tariff.title_kk


def _auto_note(request_id: int, user: User, tariff: Tariff, receipt: KaspiReceipt) -> str:
    paid = receipt.paid_at.astimezone(TZ).strftime("%d.%m %H:%M") if receipt.paid_at else "—"
    return (
        f"✅ Чек №{request_id} автоматты расталды\n"
        f"Пайдаланушы: {mention_html(user.telegram_id, user.username)} "
        f"(id {user.telegram_id})\n"
        f"Тариф: {escape(_tariff_label(tariff))}\n"
        f"Сома: {receipt.amount_kzt} ₸ · QR{receipt.number} · {paid}"
    )
