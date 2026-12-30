"""Добавление фильма в каталог. Источник — бот-визард `/add` (FSM).

Сервис чист: знает только порты (репозиторий, хранилище постеров, обработчик картинок,
нотификатор), ничего про aiogram. Видео уже лежит в канале-архиве (его file_id приходит
готовым); постер приходит байтами, нормализуется через `ImageProcessor` и уходит в
`PosterStorage` (статика на VPS).
"""

from __future__ import annotations

import logging
from datetime import datetime
from html import escape

from app.application.ports.catalog_cache import CatalogCache
from app.application.ports.repositories import MovieRepository, SeasonRepository
from app.application.ports.search_ping import SearchPing
from app.application.ports.telegram import TelegramNotifier
from app.application.services.broadcast_service import BroadcastService
from app.application.services.channel_service import ChannelService
from app.application.services.poster_service import PosterService
from app.application.services.reengagement_service import ReengagementService
from app.application.services.seo_service import SeoBuilder
from app.domain.catalog.notifications import NotificationMode
from app.domain.entities.movie import Movie

logger = logging.getLogger(__name__)


class MovieIngestionService:
    def __init__(
        self,
        movies: MovieRepository,
        seasons: SeasonRepository,
        notifier: TelegramNotifier,
        posters: PosterService,
        catalog_cache: CatalogCache,
        broadcast: BroadcastService,
        channel: ChannelService,
        reengagement: ReengagementService,
        seo: SeoBuilder,
        search_ping: SearchPing,
    ) -> None:
        self._movies = movies
        self._seasons = seasons
        self._notifier = notifier
        self._posters = posters
        self._cache = catalog_cache
        self._broadcast = broadcast
        self._channel = channel
        self._reengagement = reengagement
        self._seo = seo
        self._search_ping = search_ping

    async def ingest(
        self,
        *,
        now: datetime,
        title_kk: str | None = None,
        title_ru: str | None = None,
        title_original: str | None = None,
        categories: list[str] | None = None,
        description: str | None = None,
        long_description: str | None = None,
        year: int | None,
        rating: float | None,
        notify: bool,
        video_file_id: str,
        poster_bytes: bytes | None = None,
        season_id: int | None = None,
        notification_mode: NotificationMode | None = None,
    ) -> Movie:
        """Нормализовать/сохранить постер (+ hero-баннер), записать фильм, уведомить админов.

        `video_file_id` — file_id видео в канале-архиве (отдаётся ТОЛЬКО боту).

        Два режима (сериалы):
        • `season_id=None` — самостоятельный фильм: `title_kk`/`categories`/`description`/
          `poster_bytes` ОБЯЗАТЕЛЬНЫ, постер нормализуется к 2:3 и сохраняется здесь же.
        • `season_id` задан — серия сезона: постер/название/категории/описание берутся с
          сезона (не спрашиваются заново на визарде), номер серии — следующий по счёту в
          сезоне, а `title_kk`, если не передан явно, — «<название сезона> — N-бөлім».
          `poster_bytes` в этом режиме не используется (сезон уже хранит свой постер).

        `long_description` — текст страницы на сайте. С сезона он НЕ берётся: у каждой серии
        своя страница, и один текст на всех сделал бы их дублями в поиске.

        Картинка у фильма/сезона одна: широкий баннер не запрашивается — hero строит фон
        из этого же постера. Битую картинку `ImageProcessor` отклонит (ValueError).

        `notify` — рассылать ли новинку В ЛИЧКИ. Решение принимает админ на каждом фильме
        (шаг визарда), а не код: каталог заливают пачками по десятку-другому за вечер, и
        безусловная рассылка превращала это в десятки пушей за день каждому подписчику —
        верный путь в блок. Кому именно уйдёт, решает не этот флаг, а тумблер в профиле
        (`BroadcastService.notify_new_movie` берёт только согласившихся).

        `notification_mode` задаёт выбор явно и имеет приоритет над `notify`: ALL —
        лички и канал, CHANNEL_ONLY — только канал, NONE — никаких объявлений,
        включая уведомление других админов. Если режим не передан, `notify=False`
        означает только канал, `notify=True` — лички и канал.
        """
        episode_number: int | None = None
        if season_id is not None:
            season = await self._seasons.get(season_id)
            if season is None:
                raise ValueError(f"Сезон #{season_id} не найден")
            poster_url = season.poster_url
            categories = categories if categories is not None else season.categories
            description = description if description is not None else season.description
            episode_number = len(await self._movies.list_by_season(season_id)) + 1
            title_kk = title_kk or f"{season.title_kk} — {episode_number}-бөлім"
        else:
            if (
                title_kk is None
                or description is None
                or categories is None
                or poster_bytes is None
            ):
                raise ValueError(
                    "Жеке фильмге title_kk/categories/description/poster_bytes міндетті"
                )
            poster_url = await self._posters.store(poster_bytes)

        movie = Movie(
            title_kk=title_kk,
            title_ru=title_ru,
            title_original=title_original,
            categories=categories,
            description=description,
            long_description=long_description,
            poster_url=poster_url,
            telegram_file_id=video_file_id,
            year=year,
            rating=rating,
            season_id=season_id,
            episode_number=episode_number,
        )
        saved = await self._movies.add(movie)
        # Сбрасываем ВЕСЬ кэш каталога (главная/чипы/страницы браузинга), иначе новинка не
        # видна до истечения TTL (invalidate чистит весь namespace catalog:*).
        await self._cache.invalidate()
        # До выбора режима: он про объявления людям, а страница на сайте есть у каждого фильма.
        try:
            await self._search_ping.submit([self._seo.movie_seo(saved).canonical_url])
        except Exception:
            logger.exception("Не удалось сообщить поисковикам о фильме #%s", saved.id)
        mode = notification_mode
        if mode is None:
            mode = NotificationMode.ALL if notify else NotificationMode.CHANNEL_ONLY
        if mode is NotificationMode.NONE:
            return saved
        # Тоже в try/except: notify_admins шлёт КАЖДОМУ из BOT_ADMIN_USER_IDS, а админ,
        # не нажавший /start (или заблокировавший бота), даёт 403 — и ронял бы /add уже
        # ПОСЛЕ сохранения в БД, попутно съедая рассылку ниже. Уведомление второстепенно.
        try:
            # Название экранируем: notify_admins шлёт HTML (см. порт).
            await self._notifier.notify_admins(
                f"✅ Фильм «{escape(saved.title_kk)}» добавлен. ID: {saved.id}"
            )
        except Exception:
            logger.exception("Не удалось уведомить админов о фильме #%s", saved.id)
        # В обоих режимах объявлений пост уходит в публичный канал.
        # Канал не настроен → publish сам вернёт False (no-op). Исключений публикатор не
        # бросает, но try/except оставляем: фильм уже в БД, и падать из-за витрины нельзя.
        try:
            if await self._channel.publish_new_movie(saved):
                logger.info("Новинка #%s опубликована в канале", saved.id)
        except Exception:
            logger.exception("Не удалось опубликовать новинку #%s в канале", saved.id)
        # Искавшим этот фильм — лично, и при «только канал»: пачку заливают без общей
        # рассылки, а тот, кто просил именно этот фильм, должен узнать.
        wishers: set[int] = set()
        try:
            wishers = await self._reengagement.notify_wishers(saved, now)
            if wishers:
                logger.info("Новинка #%s: написали %d искавшим", saved.id, len(wishers))
        except Exception:
            logger.exception("Не удалось написать искавшим новинку #%s", saved.id)
        # Рассылка в личку — только по выбору админа и в try/except: сбой рассылки НЕ
        # должен отменять добавление фильма (оно уже в БД). Очередь fail-open сама по себе.
        if mode is not NotificationMode.ALL:
            return saved
        try:
            queued = await self._broadcast.notify_new_movie(saved, exclude=wishers)
            logger.info("Рассылка о новинке #%s поставлена: %d адресатов", saved.id, queued)
        except Exception:
            logger.exception("Не удалось поставить рассылку о новинке #%s", saved.id)
        return saved
