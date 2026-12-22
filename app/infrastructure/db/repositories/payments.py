"""Pg-адаптеры заявок на оплату и очереди доставки видео."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities.delivery import VideoDelivery
from app.domain.entities.enums import PaymentMethod, PaymentStatus
from app.domain.entities.subscription import PaymentRequest
from app.infrastructure.db.models import PaymentRequestModel, VideoDeliveryModel


def _payment_to_domain(model: PaymentRequestModel) -> PaymentRequest:
    return PaymentRequest(
        id=model.id,
        user_id=model.user_id,
        tariff=model.tariff,
        method=PaymentMethod(model.method),
        status=PaymentStatus(model.status),
        proof_file_id=model.proof_file_id,
        external_charge_id=model.external_charge_id,
        created_at=model.created_at,
        reviewed_at=model.reviewed_at,
        granted_at=model.granted_at,
        receipt_no=model.receipt_no,
        receipt_amount=model.receipt_amount,
        auto_approved=model.auto_approved,
    )


def _delivery_to_domain(model: VideoDeliveryModel) -> VideoDelivery:
    return VideoDelivery(
        chat_id=model.chat_id,
        message_id=model.message_id,
        id=model.id,
        attempts=model.attempts,
    )


class PgPaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, request: PaymentRequest) -> PaymentRequest:
        model = PaymentRequestModel(
            user_id=request.user_id,
            tariff=request.tariff,
            method=request.method.value,
            status=request.status.value,
            proof_file_id=request.proof_file_id,
            external_charge_id=request.external_charge_id,
            reviewed_at=request.reviewed_at,
            receipt_no=request.receipt_no,
            receipt_amount=request.receipt_amount,
            auto_approved=request.auto_approved,
        )
        self._session.add(model)
        await self._session.commit()
        await self._session.refresh(model)
        return _payment_to_domain(model)

    async def get(self, request_id: int) -> PaymentRequest | None:
        model = await self._session.get(PaymentRequestModel, request_id)
        return _payment_to_domain(model) if model else None

    async def set_status(
        self, request_id: int, status: PaymentStatus, reviewed_at: datetime
    ) -> PaymentRequest | None:
        model = await self._session.get(PaymentRequestModel, request_id)
        if model is None:
            return None
        model.status = status.value
        model.reviewed_at = reviewed_at
        await self._session.commit()
        await self._session.refresh(model)
        return _payment_to_domain(model)


    async def mark_granted(self, request_id: int, at: datetime) -> None:
        await self._session.execute(
            update(PaymentRequestModel)
            .where(PaymentRequestModel.id == request_id)
            .values(granted_at=at)
        )
        await self._session.commit()

    async def count_rejected(self, user_id: int) -> int:
        stmt = (
            select(func.count())
            .select_from(PaymentRequestModel)
            .where(
                PaymentRequestModel.user_id == user_id,
                PaymentRequestModel.status == PaymentStatus.REJECTED.value,
            )
        )
        return await self._session.scalar(stmt) or 0

    async def receipt_used(self, receipt_no: str) -> bool:
        stmt = select(PaymentRequestModel.id).where(PaymentRequestModel.receipt_no == receipt_no)
        return await self._session.scalar(stmt.limit(1)) is not None

    async def used_tariffs(self, user_id: int) -> set[str]:
        stmt = select(PaymentRequestModel.tariff).where(
            PaymentRequestModel.user_id == user_id,
            PaymentRequestModel.status != PaymentStatus.REJECTED.value,
        )
        return set(await self._session.scalars(stmt.distinct()))

    async def list_pending_aged(
        self, older_than: datetime, newer_than: datetime
    ) -> list[PaymentRequest]:
        stmt = (
            select(PaymentRequestModel)
            .where(
                PaymentRequestModel.status == PaymentStatus.PENDING.value,
                PaymentRequestModel.created_at <= older_than,
                PaymentRequestModel.created_at > newer_than,
            )
            .order_by(PaymentRequestModel.id)
        )
        result = await self._session.scalars(stmt)
        return [_payment_to_domain(model) for model in result]


class PgVideoDeliveryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, user_id: int, chat_id: int, message_id: int) -> None:
        self._session.add(
            VideoDeliveryModel(user_id=user_id, chat_id=chat_id, message_id=message_id)
        )
        await self._session.commit()

    async def list_for_user(self, user_id: int) -> list[VideoDelivery]:
        stmt = select(VideoDeliveryModel).where(VideoDeliveryModel.user_id == user_id)
        result = await self._session.scalars(stmt)
        return [_delivery_to_domain(m) for m in result]

    async def list_due(
        self, older_than: datetime, now: datetime, limit: int
    ) -> list[VideoDelivery]:
        # next_attempt_at IS NULL — строку ещё не пробовали (обычный случай).
        # ORDER BY id — стабильный порядок; разобранная строка либо удаляется, либо
        # получает срок в будущем, поэтому следующий запрос отдаёт другие строки.
        stmt = (
            select(VideoDeliveryModel)
            .where(
                VideoDeliveryModel.created_at < older_than,
                or_(
                    VideoDeliveryModel.next_attempt_at.is_(None),
                    VideoDeliveryModel.next_attempt_at <= now,
                ),
            )
            .order_by(VideoDeliveryModel.id)
            .limit(limit)
        )
        result = await self._session.scalars(stmt)
        return [_delivery_to_domain(m) for m in result]

    async def delete_many(self, ids: list[int]) -> None:
        if not ids:
            return
        await self._session.execute(
            delete(VideoDeliveryModel).where(VideoDeliveryModel.id.in_(ids))
        )
        await self._session.commit()

    async def reschedule(self, ids: list[int], next_attempt_at: datetime) -> None:
        if not ids:
            return
        await self._session.execute(
            update(VideoDeliveryModel)
            .where(VideoDeliveryModel.id.in_(ids))
            .values(
                attempts=VideoDeliveryModel.attempts + 1,
                next_attempt_at=next_attempt_at,
            )
        )
        await self._session.commit()
