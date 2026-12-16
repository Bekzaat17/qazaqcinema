"""Музыка через бота: любой слушатель присылает или пересылает аудио — оно в каталоге.

Так каталог растёт сам: музыка у людей сейчас живёт в Telegram-каналах и чатах, и
переслать её боту — одно действие. Хендлер стоит ДО `fallback`: иначе аудио в личке
ловил бы шаблон «откройте профиль».

Альбом (до 10 треков одной пересылкой) приходит отдельными сообщениями; отвечаем на
первое из них, иначе человек получил бы десять одинаковых ответов подряд.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from html import escape

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, ReactionTypeEmoji
from dishka import FromDishka
from dishka.integrations.aiogram import inject

from app.application.ports.lock import Lock
from app.application.ports.rate_limit import RateLimiter
from app.application.ports.repositories import UserRepository
from app.application.services.music_catalog_service import (
    IngestOutcome,
    IngestResult,
    MusicCatalogService,
    RenameOutcome,
)
from app.bot.keyboards.common import MUSIC_RENAME_PREFIX, music_keyboard
from app.bot.security import is_admin
from app.config.music import CHART_KEYS
from app.config.settings import AppConfig
from app.domain.music.track import AudioUpload, track_key, track_name

logger = logging.getLogger(__name__)

router = Router(name="music")

# Сутки на человека: живой слушатель столько не перешлёт, а спам-скрипт упрётся.
_UPLOADS_PER_DAY = 300
_ALBUM_WINDOW_SECONDS = 120

MUSIC_GREETING = (
    "🎧 <b>QazaqMusic</b> — бәріміз бірге толтыратын музыка.\n\n"
    "• Ән тыңдаңыз, өз плейлистіңізді жинаңыз, досыңызбен бөлісіңіз.\n"
    "• Экран сөніп тұрса да тыңдау үшін — «Telegram-да тыңдау»: ән осы чатқа келеді.\n"
    "• Каталогта жоқ ән сізде бар ма? Оны осы чатқа жіберіңіз немесе кез келген "
    "каналдан қайта жіберіңіз (forward) — ол бірден бәріне ашылады."
)

class MusicRename(StatesGroup):
    """Ждём «Орындаушы — Атауы» после кнопки «✏️ Атын түзету»."""

    waiting = State()


RENAME_PROMPT = (
    "✏️ Әннің дұрыс атын осылай жазыңыз:\n"
    "<b>Орындаушы — Атауы</b>\n\n"
    "Мысалы: Қайрат Нұртас — Ауру"
)

_RENAME_REPLIES = {
    RenameOutcome.RENAMED: "✅ Аты түзетілді. Енді іздеуде жаңа атымен шығады.",
    RenameOutcome.NOT_FOUND: "Бұл ән табылмады.",
    RenameOutcome.FORBIDDEN: "Атын тек әнді қосқан адам түзете алады.",
    RenameOutcome.BAD_FORMAT: "Орындаушы мен атауын сызықшамен бөліп жазыңыз: Қайрат Нұртас — Ауру",
}

_REPLIES = {
    IngestOutcome.EXISTING: "👌 Бұл ән каталогта бар — «Менің музыкам» бөліміне қостым.",
    IngestOutcome.HIDDEN: "Бұл ән каталогтан алынып тасталған, қайта қосылмайды.",
    IngestOutcome.NOT_MUSIC: "Бұл аудио тым қысқа — ән емес сияқты 🙂",
}


def _upload(message: Message) -> AudioUpload | None:
    audio = message.audio
    if audio is None:
        return None
    return AudioUpload(
        file_id=audio.file_id,
        file_unique_id=audio.file_unique_id,
        duration_sec=audio.duration,
        title=audio.title,
        performer=audio.performer,
        file_name=audio.file_name,
        file_size=audio.file_size,
        mime_type=audio.mime_type,
    )


def channel_upload(message: Message, config: AppConfig) -> AudioUpload | None:
    bot = config.bot
    if (
        message.chat.type != ChatType.CHANNEL
        or message.chat.id not in bot.music_source_ids
        or message.chat.id == bot.music_channel_id
        or message.has_protected_content
        or message.forward_origin is not None
        or not bot.music_import_user_id
        or not is_admin(bot.music_import_user_id, bot.admin_user_ids)
    ):
        return None
    upload = _upload(message)
    if upload is None:
        return None
    name = track_name(upload)
    return upload if track_key(name.performer, name.title) in CHART_KEYS else None


async def _archive_import(
    message: Message, config: AppConfig, users: UserRepository, music: MusicCatalogService,
    limiter: RateLimiter,
) -> None:
    """Обрабатываем только помеченные загрузки с Mac, никогда не копируем их повторно."""
    bot = config.bot
    if (
        message.chat.type != ChatType.CHANNEL
        or not bot.music_channel_id
        or message.chat.id != bot.music_channel_id
        or message.chat.username
        or message.forward_origin
        or message.caption != "#qzimport"
        or not message.audio
        or message.audio.file_name != "qazaqmusic-import.mp3"
    ):
        return
    admin = bot.music_import_user_id
    if not admin and len(bot.admin_user_ids) == 1:
        admin = bot.admin_user_ids[0]
    upload = _upload(message)
    if upload is None:
        return
    name = track_name(upload)
    label = f"{name.performer} — {name.title}"[:450]
    if not is_admin(admin, bot.admin_user_ids) or await users.get(admin) is None:
        status = "#qzerror admin"
    elif track_key(name.performer, name.title) not in CHART_KEYS:
        status = "#qzerror chart"
    elif not await limiter.hit(f"music_upload:{admin}", _UPLOADS_PER_DAY, 86400):
        status = "#qzerror limit"
    else:
        result = await music.ingest(upload, admin, datetime.now(UTC), archive_id=message.message_id)
        if result.outcome in (IngestOutcome.ADDED, IngestOutcome.EXISTING):
            status = f"#u{admin} #qzok"
        else:
            status = f"#qzerror {result.outcome.value}"
    await message.edit_caption(caption=f"{label}\n{status}", parse_mode=None)


@router.channel_post(F.audio)
@inject
async def receive_channel_audio(
    message: Message,
    config: FromDishka[AppConfig],
    users: FromDishka[UserRepository],
    music: FromDishka[MusicCatalogService],
    limiter: FromDishka[RateLimiter],
) -> None:
    if message.chat.id == config.bot.music_channel_id:
        await _archive_import(message, config, users, music, limiter)
        return
    upload = channel_upload(message, config)
    if upload is None:
        return
    admin = config.bot.music_import_user_id
    if await users.get(admin) is None:
        logger.error("Администратор импорта музыки не зарегистрирован")
        return
    result = await music.ingest(upload, admin, datetime.now(UTC))
    logger.info("Канал %s, пост %s: %s", message.chat.id, message.message_id, result.outcome.value)


def _reply_text(result: IngestResult, album: bool) -> str:
    if result.outcome is IngestOutcome.ADDED and result.track is not None:
        if album:
            return (
                "✅ Әндер каталогқа қосылып жатыр — бәрі «Менің музыкам» бөлімінде болады. "
                "Рақмет! 🙌"
            )
        name = f"{escape(result.track.performer)} — {escape(result.track.title)}"
        return (
            f"✅ Каталогқа қосылды: <b>{name}</b>\n"
            "Енді оны барлығы тыңдай алады. «Менің музыкам» бөлімінде де тұр 🎧"
        )
    return _REPLIES[result.outcome]


@router.message(
    F.chat.type == ChatType.PRIVATE, F.audio, StateFilter(None),
)
@inject
async def receive_audio(
    message: Message,
    config: FromDishka[AppConfig],
    music: FromDishka[MusicCatalogService],
    limiter: FromDishka[RateLimiter],
    lock: FromDishka[Lock],
) -> None:
    upload = _upload(message)
    if upload is None or message.from_user is None:
        return
    user_id = message.from_user.id
    if not await limiter.hit(f"music_upload:{user_id}", _UPLOADS_PER_DAY, 86400):
        await message.answer("Бүгінге жеткілікті 🙂 Ертең жалғастырыңыз.")
        return
    result = await music.ingest(upload, user_id, datetime.now(UTC))
    await _confirm_audio(message, config, result, upload, lock)


async def _confirm_audio(
    message: Message, config: AppConfig, result: IngestResult, upload: AudioUpload, lock: Lock,
) -> None:
    album = message.media_group_id is not None
    # Сигнал для импортёра на Mac. Обычные загрузки сохраняют кнопки под ответом.
    if (
        not album
        and upload.file_name == "qazaqmusic-import.mp3"
        and result.outcome in (IngestOutcome.ADDED, IngestOutcome.EXISTING)
    ):
        await message.react([ReactionTypeEmoji(emoji="👍")])
        return
    if album and not await lock.acquire(
        f"music_album:{message.media_group_id}", _ALBUM_WINDOW_SECONDS
    ):
        return
    track_id = result.track.id if result.track and not album else None
    await message.answer(
        _reply_text(result, album),
        parse_mode="HTML",
        reply_markup=music_keyboard(
            config.bot.webapp_url, track_id, rename=result.outcome is IngestOutcome.ADDED
        ),
    )


@router.callback_query(F.data.startswith(MUSIC_RENAME_PREFIX))
async def rename_start(callback: CallbackQuery, state: FSMContext) -> None:
    raw = (callback.data or "").removeprefix(MUSIC_RENAME_PREFIX)
    if not raw.isdigit() or not isinstance(callback.message, Message):
        await callback.answer()
        return
    await state.set_state(MusicRename.waiting)
    await state.update_data(track_id=int(raw))
    await callback.answer()
    await callback.message.answer(RENAME_PROMPT, parse_mode="HTML")


@router.message(MusicRename.waiting, F.text)
@inject
async def rename_finish(
    message: Message,
    state: FSMContext,
    config: FromDishka[AppConfig],
    music: FromDishka[MusicCatalogService],
) -> None:
    if message.from_user is None or message.text is None:
        return
    if message.text.startswith("/"):
        # Команда посреди ввода — человек передумал; не выдаём «/start» за название.
        await state.clear()
        return
    data = await state.get_data()
    outcome = await music.rename(
        int(data.get("track_id", 0)),
        message.from_user.id,
        is_admin(message.from_user.id, config.bot.admin_user_ids),
        message.text,
    )
    # Одна попытка: иначе человек, нажавший кнопку и забывший о ней, получал бы ответ
    # про формат названия на любой следующий вопрос боту.
    await state.clear()
    await message.answer(_RENAME_REPLIES[outcome])


@router.message(Command("trackname"))
@inject
async def admin_rename(
    message: Message,
    command: CommandObject,
    config: FromDishka[AppConfig],
    music: FromDishka[MusicCatalogService],
) -> None:
    """Админ правит любой трек: `/trackname <id> Орындаушы — Атауы`."""
    if message.from_user is None or not is_admin(message.from_user.id, config.bot.admin_user_ids):
        return
    raw_id, _, name = (command.args or "").strip().partition(" ")
    raw_id = raw_id.removeprefix("t_")
    if not raw_id.isdigit():
        await message.answer("Қолдану: /trackname <id> Орындаушы — Атауы")
        return
    outcome = await music.rename(int(raw_id), message.from_user.id, True, name)
    await message.answer(_RENAME_REPLIES[outcome])


@router.message(
    F.chat.type == ChatType.PRIVATE, F.document.mime_type.startswith("audio/"), StateFilter(None),
)
async def receive_audio_document(message: Message) -> None:
    # Файлом присланный mp3 у Telegram — документ без длительности и без плеера: слушать
    # его в чате нельзя, поэтому в каталог такой не берём, а подсказываем, как переслать.
    await message.answer(
        "Бұл файл құжат ретінде келді. Әнді «Музыка» ретінде жіберіңіз немесе "
        "каналдан қайта жіберіңіз (forward) — сонда каталогқа қосамын 🎧"
    )


@router.message(Command("music"), F.chat.type == ChatType.PRIVATE)
@inject
async def music_command(message: Message, config: FromDishka[AppConfig]) -> None:
    await message.answer(
        MUSIC_GREETING, parse_mode="HTML", reply_markup=music_keyboard(config.bot.webapp_url)
    )


@router.message(Command("trackhide"))
@inject
async def hide_track(
    message: Message,
    command: CommandObject,
    config: FromDishka[AppConfig],
    music: FromDishka[MusicCatalogService],
) -> None:
    """Убрать трек из каталога по жалобе: `/trackhide <id>` (id виден в ссылке t_<id>)."""
    if message.from_user is None or not is_admin(message.from_user.id, config.bot.admin_user_ids):
        return
    raw = (command.args or "").strip().removeprefix("t_")
    if not raw.isdigit():
        await message.answer("Қолдану: /trackhide <id>")
        return
    hidden = await music.hide(int(raw))
    await message.answer("✅ Ән каталогтан алынды." if hidden else "Мұндай ән табылмады.")
