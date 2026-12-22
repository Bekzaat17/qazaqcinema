"""Адаптер исходящих уведомлений поверх aiogram Bot (реализует TelegramNotifier).

Постер рассылки уходит файлом из тома `uploads` (`telegram/media.py`) — по URL Telegram
его не скачает, поэтому адаптеру нужен медиа-корень.
"""

from __future__ import annotations

import asyncio
import logging
from html import escape
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)

from app.application.ports.broadcast import BroadcastMessage
from app.application.ports.telegram import (
    AdminsUnreachableError,
    DeleteOutcome,
    ProofRef,
    RecipientUnreachableError,
    TelegramTemporarilyUnavailableError,
)

# Переиспользуем фабрику клавиатуры модерации, чтобы формат callback-data (pay:approve|
# reject:<id>) жил в одном месте — тут её пишем, в bot/handlers/moderation.py читаем.
from app.bot.keyboards.contact import contact_keyboard
from app.bot.keyboards.moderation import moderation_keyboard
from app.domain.mention import mention_html
from app.infrastructure.telegram.media import photo_from_disk

logger = logging.getLogger(__name__)


def _broadcast_keyboard(message: BroadcastMessage) -> InlineKeyboardMarkup | None:
    """Inline-кнопка «Көру» (открывает Web App в личке). None — если кнопка не задана."""
    if not (message.button_text and message.button_url):
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=message.button_text, web_app=WebAppInfo(url=message.button_url)
                )
            ]
        ]
    )


class AiogramNotifier:
    def __init__(
        self, bot: Bot, admin_chat_id: int, admin_user_ids: list[int], media_root: str
    ) -> None:
        self._bot = bot
        self._admin_chat_id = admin_chat_id
        self._admin_user_ids = admin_user_ids
        self._media_root = Path(media_root)

    async def notify_user(self, telegram_id: int, text: str) -> None:
        try:
            # Ответ поддержки — обычный текст: символы < и & не должны стать разметкой.
            await self._bot.send_message(telegram_id, text, parse_mode=None)
        except TelegramForbiddenError as exc:
            raise RecipientUnreachableError(str(exc)) from exc
        except TelegramBadRequest as exc:
            if "chat not found" in str(exc).lower():
                raise RecipientUnreachableError(str(exc)) from exc
            raise
        except (TelegramNetworkError, TelegramServerError, TelegramRetryAfter) as exc:
            raise TelegramTemporarilyUnavailableError(str(exc)) from exc

    def _admin_recipients(self) -> list[int]:
        """Кому уходит карточка чека: чат модерации + личка КАЖДОГО админа, без повторов.

        Дедупликация обязательна: в проде `BOT_ADMIN_CHAT_ID` — это личка одного из
        админов, то есть он же есть и в `BOT_ADMIN_USER_IDS`; без сверки он получал бы
        два одинаковых чека с двумя парами кнопок. Порядок сохраняем (чат модерации
        первым) — так номера чеков в основном чате идут ровной лентой.
        """
        recipients: list[int] = []
        for chat_id in (self._admin_chat_id, *self._admin_user_ids):
            # 0 — «чат модерации не задан» (дефолт конфига, .env.test): не адресат.
            if chat_id and chat_id not in recipients:
                recipients.append(chat_id)
        return recipients

    async def notify_admins(
        self, text: str, *, user_id: int | None = None, username: str | None = None
    ) -> None:
        # Каждому админу — НЕЗАВИСИМО: 403 от одного (не нажал /start, заблокировал бота)
        # не имеет права лишить уведомления остальных. Наверх молчим, только если не дошло
        # ни до кого — тогда вызывающий вправе сказать это юзеру.
        keyboard = contact_keyboard(user_id) if user_id is not None else None
        delivered = 0
        for admin_id in self._admin_user_ids:
            try:
                # HTML — карточки админа содержат ссылку-хэндл (`domain/mention.py`);
                # подставляемые данные экранирует вызывающий (порт это оговаривает).
                await self._bot.send_message(
                    admin_id, text, parse_mode="HTML", reply_markup=keyboard
                )
                delivered += 1
            except TelegramAPIError:
                logger.warning("Не доставлено админу %s", admin_id, exc_info=True)
        if delivered == 0:
            raise AdminsUnreachableError(
                f"Ни один из {len(self._admin_user_ids)} админов не получил сообщение"
            )

    async def send_broadcast(self, chat_id: int, message: BroadcastMessage) -> None:
        keyboard = _broadcast_keyboard(message)
        photo = photo_from_disk(self._media_root, message.photo_path)
        if photo is not None:
            try:
                await self._bot.send_photo(
                    chat_id, photo, caption=message.text, reply_markup=keyboard
                )
                return
            except TelegramBadRequest:
                # Битый файл либо подпись длиннее лимита → шлём текстом, чтобы не потерять
                # уведомление (как это делает публикация в канал). RetryAfter/Forbidden
                # сюда не попадают (это отдельные классы) — их обрабатывает worker.
                logger.warning("Постер %s не ушёл в рассылку, шлём текстом", photo.path)
        await self._bot.send_message(chat_id, message.text, reply_markup=keyboard)

    async def send_protected_video(
        self, chat_id: int, file_id: str, caption: str | None = None
    ) -> int:
        """Видео с protect_content; флуд-лимит пережидаем, временные сбои — наверх.

        Разбираем ВСЕ исходы, а не только отказ получателя: иначе `RetryAfter`
        (флуд-лимит), сеть и 5xx Telegram уходят наверх необработанными, FastAPI отдаёт
        500, и человек, нажавший «Көру», видит общее «қате шықты», не понимая, придёт
        видео или нет. Для главного действия продукта это дорого, особенно на всплеске
        одновременных запросов после поста в канале.

        Флуд-лимит пережидаем и повторяем (как `delete_message` ниже): названную самим
        Telegram паузу — обычно секунды — ждать дешевле, чем гонять человека нажимать
        заново. Не помогло → `TRY_LATER` наверх, а не 500.
        """
        # protect_content=True — ядро безопасности: получатель не может скачать/переслать.
        for attempt in (1, 2):
            try:
                message = await self._bot.send_video(
                    chat_id, file_id, caption=caption, protect_content=True
                )
            except TelegramForbiddenError as exc:
                # Юзер не открыл чат с ботом / заблокировал → понятный сигнал наверх, не 500.
                raise RecipientUnreachableError(str(exc)) from exc
            except TelegramRetryAfter as exc:
                if attempt == 2:
                    # Переждали и снова упёрлись — честно говорим «позже», а не 500.
                    logger.warning("Повторный флуд-лимит на выдаче видео в чат %s", chat_id)
                    raise TelegramTemporarilyUnavailableError(str(exc)) from exc
                await asyncio.sleep(exc.retry_after + 1)
            except (TelegramNetworkError, TelegramServerError) as exc:
                # Сеть до Telegram или его 5xx. Не наша вина и не вина юзера — повторяемо.
                logger.warning("Временный сбой выдачи видео в чат %s: %s", chat_id, exc)
                raise TelegramTemporarilyUnavailableError(str(exc)) from exc
            except TelegramBadRequest as exc:
                if "chat not found" in str(exc).lower():
                    raise RecipientUnreachableError(str(exc)) from exc
                raise  # прочий BadRequest (напр. битый file_id) — настоящая ошибка, пусть всплывёт
            else:
                return message.message_id  # запоминаем выдачу → удалим при истечении подписки
        raise TelegramTemporarilyUnavailableError("не удалось отправить видео")

    async def delete_message(self, chat_id: int, message_id: int) -> DeleteOutcome:
        """Удалить своё сообщение; классифицировать отказ (см. `DeleteOutcome`).

        Исход возвращаем наверх, а причину пишем в лог: глушить отказ `suppress`
        нельзя — главный из них, «сообщение старше 48 часов», выглядел бы как успех, и
        чистка выданных видео молча не работала бы.

        Классификация — здесь, потому что это единственный слой, знающий aiogram:
          • BadRequest / Forbidden → REFUSED. Постоянно: >48 ч, сообщения уже нет, бот
            заблокирован. Ретраить нечего — вызывающий сносит строку.
          • RetryAfter → сначала пробуем переждать сами (пауза + повтор); не помогло → FAILED.
          • Network / 5xx → FAILED. Не поймать их — уронить весь джоб чистки.
        """
        for attempt in (1, 2):
            try:
                await self._bot.delete_message(chat_id, message_id)
                return DeleteOutcome.DELETED
            except TelegramRetryAfter as exc:
                if attempt == 2:
                    logger.warning("Повторный флуд-лимит на удалении в чате %s", chat_id)
                    return DeleteOutcome.FAILED
                await asyncio.sleep(exc.retry_after + 1)
            except (TelegramBadRequest, TelegramForbiddenError) as exc:
                logger.warning(
                    "Отказ удаления сообщения %s в чате %s (не повторяем): %s",
                    message_id,
                    chat_id,
                    exc,
                )
                return DeleteOutcome.REFUSED
            except (TelegramNetworkError, TelegramServerError) as exc:
                logger.warning(
                    "Временный сбой удаления %s в чате %s (повторим позже): %s",
                    message_id,
                    chat_id,
                    exc,
                )
                return DeleteOutcome.FAILED
        return DeleteOutcome.FAILED

    async def acknowledge_payment_proof(
        self, telegram_id: int, proof: bytes, caption: str, *, filename: str, content_type: str
    ) -> ProofRef:
        # Отправляем чек обратно юзеру (подтверждение приёма); ответ Telegram содержит
        # file_id (bot-owned) — его переиспользуем для пересылки чека админам.
        # Картинку шлём как photo (инлайн-превью), PDF-чек Kaspi — как document.
        payload = BufferedInputFile(proof, filename)
        if content_type.startswith("image/"):
            message = await self._bot.send_photo(telegram_id, payload, caption=caption)
            if not message.photo:
                raise RuntimeError("Telegram did not return a photo file_id")
            return ProofRef(message.photo[-1].file_id, is_document=False)
        message = await self._bot.send_document(telegram_id, payload, caption=caption)
        if message.document is None:
            raise RuntimeError("Telegram did not return a document file_id")
        return ProofRef(message.document.file_id, is_document=True)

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
        # «Чек №N» — первой строкой и крупно (номер = request_id, тот же в кнопках ниже):
        # админ сверяет чек с его кнопками по номеру, не путается в стопке заявок.
        # Хэндл — ссылкой (HTML), чтобы написать автору чека в один тап; тариф наш, но
        # экранируем и его — подпись целиком идёт как HTML.
        # Последняя строка — состояние доступа: под работающей подпиской ❌ её отключает,
        # и знать об этом надо ДО нажатия.
        state = (
            "⚡️ Қолжетімділік ашық — ❌ оны жабады"
            if access_open
            else "⏳ Қолжетімділік жабық — шешім күтуде"
        )
        caption = (
            f"🧾 Чек №{request_id}\n"
            f"Пайдаланушы: {mention_html(user_id, username)} (id {user_id})\n"
            f"Тариф: {escape(tariff_title)}\n"
            + "".join(f"⚠️ {escape(note)}\n" for note in notes)
            + state
        )
        keyboard = moderation_keyboard(request_id, access_open=access_open)
        keyboard.inline_keyboard.extend(contact_keyboard(user_id).inline_keyboard)
        # Копия — каждому админу, доставка независимая (как в `notify_admins`): админ, не
        # нажавший /start или заблокировавший бота, не должен оставить остальных без чека.
        # Одобрение идемпотентно (`PaymentModerationService` отдаёт ALREADY_HANDLED), так
        # что несколько живых копий с кнопками подписку дважды не выдадут.
        delivered = 0
        for chat_id in self._admin_recipients():
            try:
                # Тем же способом, что приняли: PDF → document, картинка → photo
                # (photo-file_id и document-file_id несовместимы).
                if proof.is_document:
                    await self._bot.send_document(
                        chat_id,
                        proof.file_id,
                        caption=caption,
                        parse_mode="HTML",
                        reply_markup=keyboard,
                    )
                else:
                    await self._bot.send_photo(
                        chat_id,
                        proof.file_id,
                        caption=caption,
                        parse_mode="HTML",
                        reply_markup=keyboard,
                    )
                delivered += 1
            except TelegramAPIError:
                logger.warning("Чек №%s не доставлен в чат %s", request_id, chat_id, exc_info=True)
        if delivered == 0:
            # Молчать нельзя: юзер уже получил «чек принят», а модерировать его некому.
            # Ошибка наверх → статус PENDING_REVIEW не проставится (см. `PaymentService`).
            raise AdminsUnreachableError(f"Чек №{request_id} не дошёл ни до одного админа")
