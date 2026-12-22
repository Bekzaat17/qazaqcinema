"""Юнит-тесты движка доступа SubscriptionService на фейках (без БД и aiogram).

Проверяем ядро Фазы 6: activate выдаёт ACTIVE с корректным сроком (новый/продление/
после истечения) и уведомляет юзера; expire_due гасит ТОЛЬКО просроченных и считает их.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.application.ports.telegram import DeleteOutcome
from app.application.services.subscription_service import SubscriptionService
from app.application.services.video_retention_service import VideoRetentionService
from app.domain.analytics.events import EventKind
from app.domain.entities.delivery import VideoDelivery
from app.domain.entities.enums import UserStatus
from app.domain.entities.user import User
from app.domain.tariffs.catalog import get_tariff

from tests.fakes import FakeEvents

_NOW = datetime(2026, 6, 29, tzinfo=UTC)
DAY = get_tariff("1_day")
MONTH = get_tariff("1_month")
assert DAY is not None and MONTH is not None  # тарифы из каталога — для типов и сохранности


class _FakeUsers:
    def __init__(self, expired: list[User] | None = None) -> None:
        self._expired = expired or []
        self.upserted: list[User] = []

    async def get(self, telegram_id: int) -> User | None:  # не используется тут
        return None

    async def upsert(self, user: User) -> User:
        self.upserted.append(user)
        return user

    async def list_expired(self, now: datetime) -> list[User]:
        return list(self._expired)


class _FakeNotifier:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []
        self.deleted: list[tuple[int, int]] = []

    async def notify_user(self, telegram_id: int, text: str) -> None:
        self.messages.append((telegram_id, text))

    async def delete_message(self, chat_id: int, message_id: int) -> DeleteOutcome:
        self.deleted.append((chat_id, message_id))
        return DeleteOutcome.DELETED


class _FakeDeliveries:
    """Фейк VideoDeliveryRepository: заранее посеянные выдачи по юзерам."""

    def __init__(self, seed: dict[int, list[VideoDelivery]] | None = None) -> None:
        self._by_user: dict[int, list[VideoDelivery]] = seed or {}
        self.deleted_ids: list[int] = []

    async def add(self, user_id: int, chat_id: int, message_id: int) -> None:
        self._by_user.setdefault(user_id, []).append(VideoDelivery(chat_id, message_id))

    async def list_for_user(self, user_id: int) -> list[VideoDelivery]:
        return list(self._by_user.get(user_id, []))

    async def list_due(
        self, older_than: datetime, now: datetime, limit: int
    ) -> list[VideoDelivery]:
        return []  # чистку по возрасту проверяет test_video_retention_service

    async def delete_many(self, ids: list[int]) -> None:
        self.deleted_ids.extend(ids)

    async def reschedule(self, ids: list[int], next_attempt_at: datetime) -> None:
        return None


def _build(
    users: _FakeUsers,
    notifier: _FakeNotifier | None = None,
    deliveries: _FakeDeliveries | None = None,
) -> SubscriptionService:
    """Сборка сервиса: чистку видео он делегирует VideoRetentionService."""
    notifier = notifier or _FakeNotifier()
    deliveries = deliveries or _FakeDeliveries()
    return SubscriptionService(
        users, notifier, VideoRetentionService(deliveries, notifier), FakeEvents()
    )


async def test_activate_grants_access_from_now_for_new_user() -> None:
    users = _FakeUsers()
    notifier = _FakeNotifier()
    service = _build(users, notifier)
    user = User(telegram_id=42, status=UserStatus.NEW)

    result = await service.activate(user, MONTH, _NOW)

    assert result.status is UserStatus.ACTIVE
    assert result.expires_at == _NOW + timedelta(days=30)
    assert result.selected_tariff == "1_month"
    assert result.has_active_access(_NOW) is True
    assert users.upserted == [result]
    assert notifier.messages and notifier.messages[0][0] == 42


async def test_activate_dm_tells_when_access_closes_in_local_time() -> None:
    """DM об активации: доступ открыт + до какого момента ПО АЛМАТЫ он работает.

    Время в письме — местное: _NOW + 30 суток = 29.07.2026 00:00 UTC, то есть 05:00
    в Алматы. Проверяем именно перевод зоны — с UTC человек сверял бы чужие часы.
    """
    users = _FakeUsers()
    notifier = _FakeNotifier()
    service = _build(users, notifier)

    await service.activate(User(telegram_id=7, status=UserStatus.NEW), MONTH, _NOW)

    text = notifier.messages[0][1]
    assert "Қолжетімділік ашылды" in text
    assert MONTH.title_kk in text
    assert "29.07.2026 05:00 дейін" in text


async def test_activate_extends_running_subscription() -> None:
    users = _FakeUsers()
    service = _build(users)
    current = _NOW + timedelta(days=5)
    user = User(telegram_id=1, status=UserStatus.ACTIVE, expires_at=current)

    result = await service.activate(user, DAY, _NOW)

    # продлеваем от текущего срока, а не от now
    assert result.expires_at == current + timedelta(days=1)


async def test_activate_counts_from_now_when_expired() -> None:
    users = _FakeUsers()
    service = _build(users)
    past = _NOW - timedelta(days=3)
    user = User(telegram_id=1, status=UserStatus.EXPIRED, expires_at=past)

    result = await service.activate(user, DAY, _NOW)

    assert result.expires_at == _NOW + timedelta(days=1)
    assert result.status is UserStatus.ACTIVE


async def test_revoke_takes_term_back_and_purges_videos() -> None:
    """Отклонённый чек: срок отобран, статус погашен, выданные видео вычищены."""
    users = _FakeUsers()
    notifier = _FakeNotifier()
    deliveries = _FakeDeliveries({7: [VideoDelivery(7, 700, id=1)]})
    events = FakeEvents()
    service = SubscriptionService(
        users, notifier, VideoRetentionService(deliveries, notifier), events
    )
    user = User(telegram_id=7, status=UserStatus.ACTIVE, expires_at=_NOW + timedelta(days=30))

    result = await service.revoke(user, MONTH, _NOW)

    assert result.expires_at == _NOW
    assert result.status is UserStatus.EXPIRED
    # В журнал идёт REVOKE: `subscribe` уже записан авансом, и без пары его не отличить
    # от настоящей продажи.
    assert events.kinds_for(7) == [EventKind.REVOKE]
    assert notifier.messages and notifier.messages[0][0] == 7
    assert notifier.deleted == [(7, 700)]
    assert deliveries.deleted_ids == [1]


async def test_revoke_keeps_previously_paid_remainder() -> None:
    """Чек продлевал живую подписку: отказ съедает добавку, оплаченный остаток цел."""
    users = _FakeUsers()
    notifier = _FakeNotifier()
    deliveries = _FakeDeliveries({7: [VideoDelivery(7, 700, id=1)]})
    service = _build(users, notifier, deliveries)
    paid_until = _NOW + timedelta(days=10)
    user = User(
        telegram_id=7, status=UserStatus.ACTIVE, expires_at=paid_until + timedelta(days=30)
    )

    result = await service.revoke(user, MONTH, _NOW)

    assert result.expires_at == paid_until
    assert result.status is UserStatus.ACTIVE
    # доступ остался — видео забирать не за что
    assert notifier.deleted == []
    assert deliveries.deleted_ids == []


async def test_expire_due_marks_only_expired_and_returns_count() -> None:
    a = User(telegram_id=1, status=UserStatus.ACTIVE, expires_at=_NOW - timedelta(days=1))
    b = User(telegram_id=2, status=UserStatus.ACTIVE, expires_at=_NOW - timedelta(hours=1))
    users = _FakeUsers(expired=[a, b])
    notifier = _FakeNotifier()
    # У юзера 1 — две выданные видео, у юзера 2 — одна: при истечении их надо удалить.
    deliveries = _FakeDeliveries(
        {
            1: [VideoDelivery(1, 101, id=1), VideoDelivery(1, 102, id=2)],
            2: [VideoDelivery(2, 201, id=3)],
        }
    )
    service = _build(users, notifier, deliveries)

    count = await service.expire_due(_NOW)

    assert count == 2
    assert all(u.status is UserStatus.EXPIRED for u in users.upserted)
    assert {u.telegram_id for u in users.upserted} == {1, 2}
    # оба юзера уведомлены об истечении подписки
    assert {tid for tid, _ in notifier.messages} == {1, 2}
    # видео обоих юзеров удалены из чатов и записи о выдачах вычищены
    assert set(notifier.deleted) == {(1, 101), (1, 102), (2, 201)}
    assert set(deliveries.deleted_ids) == {1, 2, 3}


async def test_expire_due_no_expired_users() -> None:
    users = _FakeUsers(expired=[])
    service = _build(users)

    count = await service.expire_due(_NOW)

    assert count == 0
    assert users.upserted == []


class _KnownUsers(_FakeUsers):
    def __init__(self, user: User) -> None:
        super().__init__()
        self._user = user

    async def get_for_update(self, telegram_id: int) -> User | None:
        return self._user if telegram_id == self._user.telegram_id else None


async def test_grant_bonus_extends_without_touching_tariff_or_revenue() -> None:
    """Подарок продлевает срок, но не пишет `subscribe` и не меняет выбранный тариф."""
    current = _NOW + timedelta(hours=3)
    user = User(42, status=UserStatus.ACTIVE, expires_at=current, selected_tariff="1_day")
    users, notifier, events = _KnownUsers(user), _FakeNotifier(), FakeEvents()
    service = SubscriptionService(
        users, notifier, VideoRetentionService(_FakeDeliveries(), notifier), events
    )

    await service.grant_bonus(42, timedelta(days=1), _NOW, "referral", "🎁 сыйлық")
    await service.grant_bonus(404, timedelta(days=1), _NOW, "referral", "🎁 сыйлық")

    assert user.expires_at == current + timedelta(days=1)
    assert user.selected_tariff == "1_day"
    assert events.kinds_for(42) == [EventKind.BONUS]
    assert notifier.messages[0][0] == 42 and "сыйлық" in notifier.messages[0][1]


async def test_grant_bonus_keeps_pending_review_status() -> None:
    """Подарок не затирает «чек на проверке» — иначе заявка пропала бы с экрана."""
    user = User(42, status=UserStatus.PENDING_REVIEW)
    service = _build(_KnownUsers(user))

    await service.grant_bonus(42, timedelta(days=1), _NOW, "referral", "🎁")

    assert user.status is UserStatus.PENDING_REVIEW
    assert user.expires_at == _NOW + timedelta(days=1)
