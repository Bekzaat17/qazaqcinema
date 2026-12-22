"""Порт исходящих действий в Telegram, нужных доменным сервисам.

Реализуется адаптером поверх aiogram Bot (app/infrastructure/telegram). Здесь только
то, что инициируют сервисы: DM, пересылка чека админам и защищённая выдача видео.
Inline-результаты НЕ умеют protect_content, поэтому видео отдаётся через
`send_protected_video` (прямой send_video), а не inline-хендлером.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.application.ports.broadcast import BroadcastMessage
from app.domain.errors import AppError


class DeleteOutcome(StrEnum):
    """Исход удаления сообщения — три состояния, а не «да/нет».

    Разница между REFUSED и FAILED — вся суть ретраев: повторять есть смысл ТОЛЬКО у
    временного сбоя. Слепой повтор постоянного отказа лишь жжёт окно и лог.
    """

    DELETED = "deleted"    # удалено
    REFUSED = "refused"    # Telegram отказал НАВСЕГДА: >48 ч, сообщения уже нет, бот
                           # заблокирован. Повтор бессмыслен → строку сносим.
    FAILED = "failed"      # временный сбой: сеть, 5xx Telegram, неснятый флуд-лимит.
                           # Строку ОСТАВЛЯЕМ и пробуем в следующий прогон.


@dataclass(frozen=True, slots=True)
class ProofRef:
    """Ссылка на принятый чек в Telegram: file_id + КАК его слать (фото/документ).

    Kaspi отдаёт чек и картинкой, и PDF: картинку шлём как photo (инлайн-превью),
    PDF — как document. Тип определяем один раз при приёме и несём дальше (в чат
    админов), т.к. photo-file_id и document-file_id несовместимы — повторная отправка
    должна идти тем же способом, что и первая.
    """

    file_id: str
    is_document: bool


class RecipientUnreachableError(AppError):
    """Получатель недоступен для бота (не открыл чат / заблокировал → «chat not found»).

    Бросает адаптер `send_protected_video`, ловит `PlaybackService` — чтобы отдать
    понятный ответ («откройте бота»), а не пробросить сырую ошибку Telegram в 500.
    """


class TelegramTemporarilyUnavailableError(AppError):
    """Telegram не принял отправку СЕЙЧАС, но примет позже: флуд-лимит, сеть, 5xx.

    Отличается от `RecipientUnreachableError` тем, что дело не в получателе: чат открыт,
    права есть, виноват момент. Разница нужна ради ответа человеку — «откройте бота» и
    «попробуйте через минуту» лечатся по-разному, а до появления этого класса и то и
    другое приходило на фронт неотличимым 500 с общим «қате шықты».

    ⚠️ Почему это важно именно с публичным каналом: пост даёт всплеск одновременных
    «Көру», а у Telegram лимит ~30 msg/s глобально и ~1/s на чат. То есть выдача видео
    ломалась бы ровно в момент успешного поста — в худший из возможных.
    """


class AdminsUnreachableError(AppError):
    """Сообщение админам не дошло НИ ДО КОГО (все заблокировали бота либо список пуст).

    Бросает адаптер `notify_admins`. Нужен обращению в поддержку: там недоставка —
    не мелочь фоном, а повод честно сказать юзеру «не отправилось, попробуйте позже»,
    вместо бодрого «жіберілді» в пустоту.
    """


class TelegramNotifier(Protocol):
    async def notify_user(self, telegram_id: int, text: str) -> None:
        """Обычный текст пользователю. Недоставка → RecipientUnreachableError,
        временный сбой → TelegramTemporarilyUnavailableError.
        """
        ...

    async def notify_admins(
        self, text: str, *, user_id: int | None = None, username: str | None = None
    ) -> None:
        """Разослать текст всем админам (`BOT_ADMIN_USER_IDS`); доставка — независимая.

        Админ, не нажавший /start или заблокировавший бота, не должен глушить
        уведомление остальным, поэтому его ошибка лишь пишется в лог. Наверх летит
        `AdminsUnreachableError` — и только если не дошло НИ ДО КОГО.

        `text` — **HTML** (карточки админа содержат ссылку-хэндл, см. `domain/mention.py`):
        подставляемые данные вызывающий экранирует сам (`html.escape`), иначе `<` в
        названии фильма или в сообщении юзера сломает парсинг и сообщение не дойдёт.
        Если задан `user_id`, добавляется кнопка для ответа автору сообщения.
        """
        ...

    async def send_broadcast(self, chat_id: int, message: BroadcastMessage) -> None:
        """Отправить одно сообщение рассылки: фото+подпись или текст, опц. кнопка.

        Ошибки Telegram (RetryAfter/Forbidden) НЕ глушим — их обрабатывает worker
        (спит на RetryAfter, помечает заблокировавших). Глушим лишь отказ на самом
        фото (битый файл, подпись длиннее лимита) → фолбэк на текст.
        """
        ...

    async def send_protected_video(
        self, chat_id: int, file_id: str, caption: str | None = None
    ) -> int:
        """Видео в личку с protect_content=True; вернуть message_id отправленного сообщения.

        message_id нужен, чтобы запомнить выдачу (`VideoDeliveryRepository`) и удалить её,
        когда подписка истечёт (иначе видео осталось бы в чате навсегда).

        Бросает:
        • `RecipientUnreachableError` — чат с ботом закрыт/бот заблокирован (лечится
          человеком: открыть бота);
        • `TelegramTemporarilyUnavailableError` — флуд-лимит, сеть, 5xx (лечится
          повтором; флуд-лимит адаптер сперва пробует переждать сам).
        """
        ...

    async def delete_message(self, chat_id: int, message_id: int) -> DeleteOutcome:
        """Удалить своё сообщение; вернуть исход (см. `DeleteOutcome`).

        Исключений НЕ бросает — чистка идёт пачками, один мёртвый id не должен ронять
        остальные. Классификация ошибки Telegram (постоянная/временная) — забота адаптера:
        это единственное место, где знают про aiogram. Флуд-лимит адаптер сперва пробует
        переждать сам (пауза + повтор) и лишь потом отдаёт FAILED.
        """
        ...

    async def acknowledge_payment_proof(
        self, telegram_id: int, proof: bytes, caption: str, *, filename: str, content_type: str
    ) -> ProofRef:
        """Отправить пользователю его чек как подтверждение приёма; вернуть `ProofRef`.

        Двойная роль: даёт юзеру обратную связь «чек получен» и одновременно — так как
        Telegram на любой upload возвращает file_id — отдаёт стабильный bot-owned
        `file_id`, который вызывающий переиспользует для пересылки чека админам.
        `content_type`/`filename` — чтобы адаптер выбрал photo (картинка) или document
        (PDF-чек Kaspi) и вернул это в `ProofRef.is_document`.
        """
        ...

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
        """Переслать чек (фото или PDF-документ) ВСЕМ админам с кнопками ✅ / ❌.

        `access_open` — доступ человеку уже открыт (обычный случай), и кнопки значат не
        «выдать/не выдать», а «оставить/забрать». Админ обязан видеть это в карточке:
        иначе ❌ читается как «просто не выдам», хотя на деле отбирает работающую подписку.

        `notes` — что нашла автоматическая проверка чека («сома тарифтен аз», …): ради
        этого чек и пришёл к людям, и смотреть админу надо в первую очередь туда.

        Адресаты — чат модерации (`BOT_ADMIN_CHAT_ID`) и личка каждого из
        `BOT_ADMIN_USER_IDS`, без повторов; доставка независимая, как у `notify_admins`.
        Копий с кнопками получается несколько — это безопасно, потому что модерация
        идемпотентна (повтор → `ALREADY_HANDLED`, подписка не выдаётся дважды).

        `AdminsUnreachableError` — если чек не дошёл НИ ДО КОГО: молча глотать нельзя,
        юзеру уже сказано «чек принят», а модерировать его будет некому.
        """
        ...
