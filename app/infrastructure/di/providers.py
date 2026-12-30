"""Composition root (dishka). Здесь — и ТОЛЬКО здесь — домен/сервисы связываются
с конкретной инфраструктурой. Сервисы зависят от портов, а порты привязываются к
адаптерам тут (DIP).

Две области видимости:
  • APP     — синглтоны на всё приложение (config, движок БД, Bot, провайдеры оплаты);
  • REQUEST — на один апдейт/HTTP-запрос (сессия БД, репозитории, сервисы).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from pathlib import Path

from aiogram import Bot
from dishka import AsyncContainer, Provider, Scope, make_async_container, provide
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.application.ports.broadcast import BroadcastQueue
from app.application.ports.cards import CardRenderer
from app.application.ports.catalog_cache import CatalogCache
from app.application.ports.channel import ChannelMembership, ChannelPublisher
from app.application.ports.content import (
    ContentRepository,
    PostLogRepository,
    QuizAnswerRepository,
)
from app.application.ports.daily_log import DailyMovieLog
from app.application.ports.discussion import DiscussionGroup
from app.application.ports.images import ImageProcessor
from app.application.ports.lock import Lock
from app.application.ports.music import (
    AudioSender,
    LibraryRepository,
    MusicArchive,
    MusicRequestRepository,
    PlaylistRepository,
    RequestNotifier,
    TrackRepository,
)
from app.application.ports.music_charts import ChartSource
from app.application.ports.payments import PaymentProvider
from app.application.ports.rate_limit import RateLimiter
from app.application.ports.repositories import (
    ChannelMemberEventRepository,
    DailyReportRepository,
    FavoriteRepository,
    MilestoneRepository,
    MovieRepository,
    PaymentRepository,
    SearchQueryRepository,
    SeasonRepository,
    SeriesRepository,
    UserEventRepository,
    UserRepository,
    VideoDeliveryRepository,
)
from app.application.ports.riddles import PublicationGate, RiddleAnswerRepository
from app.application.ports.search_ping import SearchPing
from app.application.ports.security import InitDataVerifier
from app.application.ports.session import SessionStore
from app.application.ports.storage import PosterStorage
from app.application.ports.telegram import TelegramNotifier
from app.application.ports.wave import WaveStore
from app.application.services.activity_service import UserActivityService
from app.application.services.analytics_service import AnalyticsService
from app.application.services.auth_service import AuthService
from app.application.services.broadcast_service import BroadcastService
from app.application.services.catalog_service import CatalogService
from app.application.services.channel_service import ChannelService
from app.application.services.content_posting_service import ContentPostingService
from app.application.services.content_reminder_service import ContentReminderService
from app.application.services.content_seed_service import ContentSeedService
from app.application.services.daily_riddle_service import DailyRiddleService
from app.application.services.daily_service import DailyMovieService
from app.application.services.favorite_service import FavoriteService
from app.application.services.ingestion_service import MovieIngestionService
from app.application.services.milestone_service import MilestoneService
from app.application.services.moderation_service import PaymentModerationService
from app.application.services.music_catalog_service import MusicCatalogService
from app.application.services.music_delivery_service import MusicDeliveryService
from app.application.services.music_library_service import MusicLibraryService
from app.application.services.payment_service import PaymentService
from app.application.services.playback_service import PlaybackService
from app.application.services.playlist_service import PlaylistService
from app.application.services.poster_service import PosterService
from app.application.services.quiz_service import QuizService
from app.application.services.reengagement_service import ReengagementService
from app.application.services.referral_service import ReferralService
from app.application.services.riddle_announcement_service import RiddleAnnouncementService
from app.application.services.seo_service import SeoBuilder
from app.application.services.series_service import SeriesService
from app.application.services.stars_service import StarsPaymentService
from app.application.services.subscription_service import SubscriptionService
from app.application.services.support_access_service import SupportAccessService
from app.application.services.support_service import SupportService
from app.application.services.video_retention_service import VideoRetentionService
from app.application.services.wave_service import WaveService
from app.config.settings import AppConfig, load_config
from app.domain.channel.cards import style_for_channel
from app.domain.channel.content.kinds import ContentKind
from app.domain.channel.content.render import RENDERERS, ContentRenderer
from app.domain.entities.enums import PaymentMethod
from app.domain.payments.kaspi_receipt import ReceiptRules
from app.infrastructure.analytics.admin_filter import (
    AdminBlindEventRepository,
    AdminBlindSearchRepository,
)
from app.infrastructure.cache.broadcast import RedisBroadcastQueue
from app.infrastructure.cache.catalog import RedisCatalogCache
from app.infrastructure.cache.lock import RedisLock
from app.infrastructure.cache.membership import CachedChannelMembership
from app.infrastructure.cache.rate_limiter import RedisRateLimiter
from app.infrastructure.cache.session import RedisSessionStore
from app.infrastructure.db.content_repositories import (
    PgContentRepository,
    PgPostLogRepository,
    PgQuizAnswerRepository,
)
from app.infrastructure.db.engine import create_engine, create_sessionmaker
from app.infrastructure.db.repositories import (
    PgChannelMemberEventRepository,
    PgDailyMovieLog,
    PgDailyReportRepository,
    PgFavoriteRepository,
    PgMilestoneRepository,
    PgMovieRepository,
    PgPaymentRepository,
    PgSearchQueryRepository,
    PgSeasonRepository,
    PgSeriesRepository,
    PgUserEventRepository,
    PgUserRepository,
    PgVideoDeliveryRepository,
)
from app.infrastructure.db.repositories.audio_tags import TagQueue
from app.infrastructure.db.repositories.music import (
    PgLibraryRepository,
    PgMusicRequestRepository,
    PgPlaylistRepository,
    PgTrackRepository,
)
from app.infrastructure.db.repositories.music_report import PgMusicReports
from app.infrastructure.db.repositories.wave import PgWaveStore
from app.infrastructure.db.riddle_repositories import PgPublicationGate, PgRiddleAnswerRepository
from app.infrastructure.images.cards_pillow import PillowCardRenderer
from app.infrastructure.images.pillow import PillowImageProcessor
from app.infrastructure.indexnow import IndexNowPing
from app.infrastructure.music_charts import KworbCharts
from app.infrastructure.payments.kaspi import KaspiManualProvider
from app.infrastructure.payments.pdf_receipts import PypdfReceiptReader
from app.infrastructure.payments.stars import TelegramStarsProvider
from app.infrastructure.storage.local import LocalPosterStorage
from app.infrastructure.telegram.channel import (
    AiogramChannelMembership,
    AiogramChannelPublisher,
)
from app.infrastructure.telegram.discussion import AiogramDiscussionGroup
from app.infrastructure.telegram.init_data import TelegramInitDataVerifier
from app.infrastructure.telegram.music import (
    AiogramAudioSender,
    AiogramMusicArchive,
    AiogramRequestNotifier,
)
from app.infrastructure.telegram.notifier import AiogramNotifier
from app.infrastructure.telegram.tag_worker import TagWorker


class AppProvider(Provider):
    scope = Scope.APP
    publication_gate = provide(PgPublicationGate, provides=PublicationGate)

    @provide
    def config(self) -> AppConfig:
        return load_config()

    @provide
    def bot(self, config: AppConfig) -> Bot:
        return Bot(config.bot.token.get_secret_value())

    @provide
    def engine(self, config: AppConfig) -> AsyncEngine:
        return create_engine(config.db.dsn)

    @provide
    def sessionmaker(self, engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
        return create_sessionmaker(engine)

    @provide
    async def redis(self, config: AppConfig) -> AsyncIterator[Redis]:
        # APP-scope синглтон-пул к Redis. Фундамент под сессии/кэш/rate-limit/локи
        # . Закрывается при остановке контейнера (graceful).
        client = Redis.from_url(config.redis.dsn, decode_responses=True)
        try:
            yield client
        finally:
            await client.aclose()

    @provide
    def lock(self, redis: Redis) -> Lock:
        # Стейтлес-обёртка над APP-scope Redis → синглтон (анти-двойной-клик).
        return RedisLock(redis)

    @provide
    def rate_limiter(self, redis: Redis) -> RateLimiter:
        # Тоже стейтлес-обёртка над Redis (защита API от выкачки/спама).
        return RedisRateLimiter(redis)

    @provide
    def session_store(self, redis: Redis) -> SessionStore:
        # Серверные сессии Web App: initData → токен в Redis, TTL 24 ч.
        return RedisSessionStore(redis)

    @provide
    def catalog_cache(self, redis: Redis) -> CatalogCache:
        # Cache-aside каталога: namespace catalog:* (home/categories/browse),
        # инвалидация на /add чистит весь namespace.
        return RedisCatalogCache(redis)

    @provide
    def broadcast_queue(self, redis: Redis) -> BroadcastQueue:
        # Надёжная очередь рассылок: worker забирает пачками, соблюдая лимиты TG.
        return RedisBroadcastQueue(redis)

    @provide
    def seo_builder(self, config: AppConfig) -> SeoBuilder:
        # Стейтлес-сборщик SEO-метаданных публичных страниц (зависит лишь от адреса + @бота).
        return SeoBuilder(config.public_origin, config.bot.username)

    @provide
    def search_ping(self, config: AppConfig) -> SearchPing:
        return IndexNowPing(config.public_origin, config.indexnow_key)

    @provide
    def verifier(self, config: AppConfig) -> InitDataVerifier:
        return TelegramInitDataVerifier(config.bot.token)

    @provide
    def notifier(self, bot: Bot, config: AppConfig) -> TelegramNotifier:
        # media.root — постер рассылки уходит файлом с диска, как фото в канал.
        return AiogramNotifier(
            bot, config.bot.admin_chat_id, config.bot.admin_user_ids, config.media.root
        )

    @provide
    def channel_publisher(self, bot: Bot, config: AppConfig) -> ChannelPublisher:
        # APP-scope, как и нотификатор: состояния у публикатора нет, только Bot и id.
        # id = 0 → адаптер сам работает как no-op (см. `AiogramChannelPublisher`).
        return AiogramChannelPublisher(bot, config.bot.public_channel_id, config.media.root)

    @provide
    def channel_membership(self, bot: Bot, config: AppConfig, redis: Redis) -> ChannelMembership:
        # Гейт недельного бесплатного выбора. Спрашивается на каждый тап по «Көру», поэтому
        # поверх Telegram — кэш: без него листание каталога жгло бы лимиты бота.
        # id = 0 → адаптер отвечает «подписан» (dev и тесты не гейтим).
        return CachedChannelMembership(
            AiogramChannelMembership(bot, config.bot.public_channel_id), redis
        )

    @provide
    def audio_sender(self, bot: Bot) -> AudioSender:
        return AiogramAudioSender(bot)

    @provide
    def request_notifier(self, bot: Bot, config: AppConfig) -> RequestNotifier:
        return AiogramRequestNotifier(bot, config.bot.webapp_url)

    @provide
    def music_archive(self, bot: Bot, config: AppConfig) -> MusicArchive:
        return AiogramMusicArchive(bot, config.bot.music_channel_id)

    @provide
    def discussion_group(self, bot: Bot, config: AppConfig) -> DiscussionGroup:
        # Группа обсуждений канала: удалить ответ на жұмбақ, подтвердить в ветке. 0 → no-op.
        return AiogramDiscussionGroup(bot, config.bot.discussion_group_id)

    @provide
    def content_renderers(self) -> Mapping[ContentKind, ContentRenderer]:
        # Реестр рендереров (Strategy по форме поста) → карта для сервиса публикации.
        # Наполняется саморегистрацией модулей `domain/channel/content/render/*` при
        # импорте пакета; новая форма = новый модуль + декоратор, этот код не меняется.
        return {ContentKind(slug): RENDERERS.get(slug)() for slug in RENDERERS.slugs()}

    @provide
    def poster_storage(self, config: AppConfig) -> PosterStorage:
        return LocalPosterStorage(config.media)

    @provide
    def card_renderer(self, config: AppConfig) -> CardRenderer:
        """Карточки постов канала: шрифты из каталога контента, адрес канала — из env.

        Провайдер, а не сборка в CLI: конфиг читается в одном месте, и сидер с
        предпросмотром гарантированно рисуют одинаковые карточки.
        """
        return PillowCardRenderer(
            Path(config.media.content_root) / "fonts",
            style_for_channel(config.bot.public_channel_username),
        )

    @provide
    def image_processor(self) -> ImageProcessor:
        return PillowImageProcessor()

    @provide
    def payment_providers(
        self, config: AppConfig, bot: Bot
    ) -> Mapping[PaymentMethod, PaymentProvider]:
        # Новый способ = запись в этой карте, без правок PaymentService (OCP).
        return {
            PaymentMethod.KASPI: KaspiManualProvider(
                config.payments.kaspi_number,
                config.payments.kaspi_name,
                config.payments.kaspi_link,
                config.payments.kaspi_links_by_tariff,
            ),
            PaymentMethod.STARS: TelegramStarsProvider(bot),
        }


class RequestProvider(Provider):
    scope = Scope.REQUEST

    @provide
    async def session(self, maker: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    movies = provide(PgMovieRepository, provides=MovieRepository)
    users = provide(PgUserRepository, provides=UserRepository)
    payments = provide(PgPaymentRepository, provides=PaymentRepository)
    # Имя атрибута обязано быть уникальным в пределах класса: одноимённый провайдер ниже
    # (FavoriteService) просто затёр бы этот, и репозиторий из контейнера пропал бы.
    favorite_repo = provide(PgFavoriteRepository, provides=FavoriteRepository)
    deliveries = provide(PgVideoDeliveryRepository, provides=VideoDeliveryRepository)
    series_repo = provide(PgSeriesRepository, provides=SeriesRepository)
    season_repo = provide(PgSeasonRepository, provides=SeasonRepository)
    daily_reports_repo = provide(PgDailyReportRepository, provides=DailyReportRepository)
    # Движение в канале: здесь БЕЗ `AdminBlindEventRepository` — админ канала такой же
    # подписчик, и его уход из канала это ровно такой же минус, как чужой.
    channel_members_repo = provide(
        PgChannelMemberEventRepository, provides=ChannelMemberEventRepository
    )
    daily_movie_log = provide(PgDailyMovieLog, provides=DailyMovieLog)
    milestones_repo = provide(PgMilestoneRepository, provides=MilestoneRepository)
    content_repo = provide(PgContentRepository, provides=ContentRepository)
    post_log_repo = provide(PgPostLogRepository, provides=PostLogRepository)
    quiz_answers_repo = provide(PgQuizAnswerRepository, provides=QuizAnswerRepository)
    riddle_answers_repo = provide(PgRiddleAnswerRepository, provides=RiddleAnswerRepository)

    @provide
    def content_reminder(
        self, notifier: TelegramNotifier, lock: Lock, config: AppConfig
    ) -> ContentReminderService:
        recipient = config.bot.content_reminder_user_id
        if recipient and recipient not in config.bot.admin_user_ids:
            raise ValueError("Получатель напоминания должен быть администратором")
        return ContentReminderService(notifier, lock, recipient)

    @provide
    def events(self, session: AsyncSession, config: AppConfig) -> UserEventRepository:
        # Pg-адаптер в декораторе: события админов в журнал не попадают (служебные заходы
        # не должны выглядеть живой аудиторией). Фильтр — снаружи, чтобы запись отсекалась
        # до БД, а не вычиталась потом при подсчёте.
        return AdminBlindEventRepository(PgUserEventRepository(session), config.bot.admin_user_ids)

    @provide
    def searches(self, session: AsyncSession, config: AppConfig) -> SearchQueryRepository:
        # Тот же приём, что и с журналом событий: админ ищет то, что ЗАЛИВАЕТ, поэтому
        # его запросы иначе возглавили бы список «искали, но не нашли» — то есть очередь
        # на озвучку заполнилась бы уже готовящимся к заливке.
        return AdminBlindSearchRepository(
            PgSearchQueryRepository(session), config.bot.admin_user_ids
        )

    auth = provide(AuthService)
    # Фильм дня — общий источник правды витрины (hero) и выдачи (PlaybackService):
    # оба обязаны считать «сегодня бесплатен» одинаково, иначе кнопка «Тегін көру»
    # приводила бы к 403.
    daily = provide(DailyMovieService)
    catalog = provide(CatalogService)
    favorites = provide(FavoriteService)  # избранное («Таңдаулы»), без гейта подписки
    poster = provide(PosterService)  # картинка от админа → крупная + мелкая копии
    ingestion = provide(MovieIngestionService)
    series = provide(SeriesService)  # сериалы/сезоны — справочник для визарда /add и каталога
    playback = provide(PlaybackService)
    retention = provide(VideoRetentionService)  # чистка видео: ежечасный джоб + истечение
    subscription = provide(SubscriptionService)
    @provide
    def payment(
        self,
        providers: Mapping[PaymentMethod, PaymentProvider],
        payments: PaymentRepository,
        users: UserRepository,
        notifier: TelegramNotifier,
        subscription: SubscriptionService,
        config: AppConfig,
    ) -> PaymentService:
        # Автопроверка чеков Kaspi включается БИН-ом продавца: без него сверять получателя
        # не с чем, и все чеки идут людям, как раньше.
        seller_bin = config.payments.kaspi_seller_bin
        rules = ReceiptRules(seller_bin=seller_bin) if seller_bin else None
        return PaymentService(
            providers, payments, users, notifier, subscription, PypdfReceiptReader(), rules
        )

    moderation = provide(PaymentModerationService)
    support = provide(SupportService)  # обращения из Mini App → в личку админам
    support_access = provide(SupportAccessService)
    stars = provide(StarsPaymentService)
    activity = provide(UserActivityService)  # /start → юзер в БД + событие «пришёл»

    @provide
    def channel(
        self,
        publisher: ChannelPublisher,
        daily: DailyMovieService,
        posters: PosterStorage,
        config: AppConfig,
    ) -> ChannelService:
        # Из конфига — только @-имя бота для кнопки (как у BroadcastService: сервис
        # получает строку, а не весь AppConfig). Постер сервис берёт через PosterStorage.
        return ChannelService(publisher, daily, posters, config.bot.username)

    milestones = provide(MilestoneService)  # лента вех роста — команда /milestone

    tracks_repo = provide(PgTrackRepository, provides=TrackRepository)
    music_library_repo = provide(PgLibraryRepository, provides=LibraryRepository)
    playlists_repo = provide(PgPlaylistRepository, provides=PlaylistRepository)
    music_requests_repo = provide(PgMusicRequestRepository, provides=MusicRequestRepository)
    music_reports = provide(PgMusicReports)
    charts = provide(KworbCharts, provides=ChartSource)
    tag_queue = provide(TagQueue)
    tag_worker = provide(TagWorker)
    wave_store = provide(PgWaveStore)
    wave_service = provide(WaveService)

    @provide
    def waves(self, store: PgWaveStore) -> WaveStore:
        return store

    music_catalog = provide(MusicCatalogService)
    music_library = provide(MusicLibraryService)
    playlists = provide(PlaylistService)

    @provide
    def music_delivery(
        self, tracks: TrackRepository, sender: AudioSender, users: UserRepository,
        events: UserEventRepository, lock: Lock, config: AppConfig,
        playlists: PlaylistRepository,
    ) -> MusicDeliveryService:
        return MusicDeliveryService(
            tracks, sender, users, events, lock, config.bot.username, playlists
        )
    content_posting = provide(ContentPostingService)  # контент-план канала: ежечасный джоб
    content_seed = provide(ContentSeedService)  # заливка пула из YAML (tools/seed_content)
    riddle_announcement = provide(RiddleAnnouncementService)

    @provide
    def daily_riddle(
        self, items: ContentRepository, log: PostLogRepository, answers: RiddleAnswerRepository,
        stats: QuizAnswerRepository, publisher: ChannelPublisher, gate: PublicationGate,
        config: AppConfig,
    ) -> DailyRiddleService:
        return DailyRiddleService(
            items, log, answers, stats, publisher, gate, config.bot.admin_user_ids,
        )

    @provide
    def quiz(
        self,
        items: ContentRepository,
        log: PostLogRepository,
        answers: QuizAnswerRepository,
        publisher: ChannelPublisher,
        config: AppConfig,
    ) -> QuizService:
        # admin_ids — примитив из конфига (как у AnalyticsService): админы не в статистике.
        return QuizService(items, log, answers, publisher, config.bot.admin_user_ids)

    @provide
    def analytics(
        self,
        users: UserRepository,
        events: UserEventRepository,
        movies: MovieRepository,
        reports: DailyReportRepository,
        milestones: MilestoneRepository,
        searches: SearchQueryRepository,
        members: ChannelMemberEventRepository,
        channel: ChannelMembership,
        config: AppConfig,
    ) -> AnalyticsService:
        # admin_ids — примитив из конфига (как webapp_url у рассылок), поэтому явный
        # метод: сервис получает список id, а не весь AppConfig.
        return AnalyticsService(
            users,
            events,
            movies,
            reports,
            milestones,
            searches,
            members,
            channel,
            config.bot.admin_user_ids,
        )

    @provide
    def broadcast(
        self,
        queue: BroadcastQueue,
        users: UserRepository,
        posters: PosterStorage,
        config: AppConfig,
    ) -> BroadcastService:
        # webapp_url — примитив (как kaspi_number у провайдера), поэтому явный метод,
        # а не auto-wire: сервис получает чистую строку, не весь конфиг.
        return BroadcastService(queue, users, posters, config.bot.webapp_url)

    @provide
    def reengagement(
        self,
        queue: BroadcastQueue,
        users: UserRepository,
        payments: PaymentRepository,
        searches: SearchQueryRepository,
        lock: Lock,
        config: AppConfig,
    ) -> ReengagementService:
        return ReengagementService(
            queue, users, payments, searches, lock, config.bot.webapp_url
        )

    @provide
    def referrals(
        self, users: UserRepository, subscriptions: SubscriptionService, config: AppConfig
    ) -> ReferralService:
        return ReferralService(users, subscriptions, config.bot.username)


def build_container() -> AsyncContainer:
    return make_async_container(AppProvider(), RequestProvider())
