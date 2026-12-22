"""Команда /start — приветствие + кнопка открытия Web App."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from html import escape

from aiogram import Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import Message
from dishka import FromDishka
from dishka.integrations.aiogram import inject

from app.application.services.activity_service import UserActivityService
from app.application.services.catalog_service import CatalogService
from app.application.services.music_delivery_service import (
    LinkDelivery,
    MusicDeliveryService,
    SendOutcome,
)
from app.application.services.referral_service import ReferralService
from app.bot.handlers.music import MUSIC_GREETING
from app.bot.keyboards.common import movie_keyboard, music_keyboard, webapp_keyboard
from app.config.settings import AppConfig
from app.domain.analytics.source import link_movie_id
from app.domain.music.links import parse_music_link

logger = logging.getLogger(__name__)

router = Router(name="start")

GREETING = (
    "Сәлем! 🎬\n\n"
    "QazaqCinema — қазақша дубляжбен сирек мультфильмдер мен аниме.\n"
    "Кинотеатрды ашу үшін төмендегі батырманы бас 👇"
)

MOVIE_INVITE = "🎬 <b>{title}</b>\n\nКөру үшін төмендегі батырманы басыңыз 👇"

TRACK_SENT = (
    "🎧 Ән жоғарыда — ойнатыңыз, экран сөніп тұрса да тыңдалады.\n\n"
    "Ұқсас әндер, плейлист жинау және досқа бөлісу — төмендегі батырма 👇"
)
PLAYLIST_SENT = (
    "🎧 «{title}» плейлисінің {count} әні жоғарыда. Telegram оларды ретімен ойнатады — "
    "экран сөніп тұрса да.\n\nӨзіңізге сақтау және басқа плейлистер — төмендегі батырма 👇"
)
LINK_NOT_FOUND = "Бұл ән каталогтан табылмады 😕 Бірақ басқа әндер көп — қараңыз 👇"
LINK_TRY_LATER = "Telegram қазір бос емес — сәлден кейін төмендегі батырмадан тыңдаңыз 👇"


def _link_reply(delivery: LinkDelivery) -> str:
    if delivery.outcome is SendOutcome.SENT:
        if delivery.playlist_title is not None:
            return PLAYLIST_SENT.format(title=escape(delivery.playlist_title), count=delivery.count)
        return TRACK_SENT
    if delivery.outcome is SendOutcome.NOT_FOUND:
        return LINK_NOT_FOUND
    return LINK_TRY_LATER



@router.message(CommandStart())
@inject
async def handle_start(
    message: Message,
    command: CommandObject,
    config: FromDishka[AppConfig],
    activity: FromDishka[UserActivityService],
    catalog: FromDishka[CatalogService],
    music_delivery: FromDishka[MusicDeliveryService],
    referrals: FromDishka[ReferralService],
) -> None:
    # Фиксируем контакт: до этого юзер попадал в БД только открыв Mini App, и нажавшие
    # /start (в т.ч. пришедшие из поиска/SEO) в статистике не существовали.
    # Под try/except намеренно: приветствие — основной сценарий команды, и недоступная
    # БД не должна оставлять человека вообще без ответа (то же правило, что у авто-рассылки
    # новинок в `MovieIngestionService.ingest`).
    if message.from_user is not None:
        try:
            first_contact = await activity.register_start(
                message.from_user.id, message.from_user.username, datetime.now(UTC),
                command.args,
            )
            if first_contact:
                await referrals.register(message.from_user.id, command.args)
        except Exception:
            logger.exception("Не удалось зафиксировать /start юзера %s", message.from_user.id)
    # Ссылка на фильм из канала или с сайта (`start=[<источник>-]m_<id>`): отвечаем кнопкой
    # на сам фильм. Mini App откроется ИЗ ЧАТА — только так «Чатқа өту» после выдачи видео
    # возвращает человека сюда, к видео (см. `movie_start_url`).
    url = config.bot.webapp_url
    music = parse_music_link(command.args)
    if music is not None and message.from_user is not None and (
        music.track_id is not None or music.playlist_code is not None
    ):
        # Ссылка с сайта на песню или плейлист: человек уже нажал «Start», поэтому песня
        # приходит сразу, а Mini App — кнопкой под ней для тех, кому нужно больше.
        delivery = await music_delivery.send_link(message.from_user.id, music, datetime.now(UTC))
        await message.answer(
            _link_reply(delivery),
            parse_mode="HTML",
            reply_markup=music_keyboard(url, delivery.track_id, music.playlist_code),
        )
        return
    if music is not None:
        await message.answer(
            MUSIC_GREETING,
            parse_mode="HTML",
            reply_markup=music_keyboard(url, music.track_id, music.playlist_code),
        )
        return
    movie_id = link_movie_id(command.args)
    movie = await catalog.get_movie(movie_id) if movie_id is not None and url else None
    if movie is not None and movie.id is not None:
        await message.answer(
            MOVIE_INVITE.format(title=escape(movie.title_kk)),
            parse_mode="HTML",
            reply_markup=movie_keyboard(url, movie.id),
        )
        return
    await message.answer(GREETING, reply_markup=webapp_keyboard(url))
