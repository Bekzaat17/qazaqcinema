"""Фиксация пользователя при контакте с ботом (/start).

До этого юзер появлялся в БД только после открытия Mini App (`AuthService`), поэтому
нажавшие /start и не дошедшие до кинотеатра были невидимы — ни в статистике, ни как
аудитория рассылок. Хендлер бота остаётся тонким: вся логика «завести/обновить» здесь.
"""

from __future__ import annotations

from datetime import datetime

from app.application.ports.repositories import (
    SearchQueryRepository,
    UserEventRepository,
    UserRepository,
)
from app.domain.analytics.events import EventKind, HandoffOutcome
from app.domain.analytics.search import normalize_query
from app.domain.analytics.source import link_source
from app.domain.entities.user import User


class UserActivityService:
    def __init__(
        self,
        users: UserRepository,
        events: UserEventRepository,
        searches: SearchQueryRepository,
    ) -> None:
        self._users = users
        self._events = events
        self._searches = searches

    async def register_start(
        self, telegram_id: int, username: str | None, now: datetime, payload: str | None = None
    ) -> bool:
        """Нажал /start: завести юзера (если новый), освежить хэндл, записать событие.

        Вернуть True, если это первый настоящий контакт: юзера не было, либо он только
        открывал Mini App (запись есть), но чата с ботом и подарочного фильма у него ещё не
        было. Только такого можно засчитать приглашённым: друг по ссылке часто жмёт кнопку
        меню раньше START, и строка к /start уже заведена.

        Здесь же фиксируем главный технический факт — чат с ботом открыт. Telegram не даёт
        боту написать первым, поэтому до /start кинотеатр для человека витрина без выдачи:
        видео уходит только в личку. Mini App читает этот факт и зовёт в бота ЗАРАНЕЕ,
        а не показывает ошибку после того, как подарок уже потрачен.

        `payload` — то, что пришло после `/start`; в журнал идёт только метка источника.
        """
        user = await self._users.get(telegram_id)
        first_contact = user is None or (
            user.bot_started_at is None and user.free_view_used_at is None
        )
        if user is None:
            # Новый: статус NEW, подписки нет. Только здесь можно слать «пустого» User —
            # для существующего это затёрло бы `status`/`expires_at` (upsert пишет их
            # из переданного объекта) и отобрало бы у человека оплаченную подписку.
            await self._users.upsert(User(telegram_id=telegram_id, username=username))
        elif username is not None and username != user.username:
            # Хэндл мог появиться или смениться — он единственный способ админа ответить
            # на чек/обращение (та же причина, что в `AuthService.authenticate`).
            user.username = username
            await self._users.upsert(user)
        # Отдельным точечным UPDATE, а не через upsert: факт внешний по отношению к
        # карточке юзера (см. `UserRepository.set_bot_started`), и для НОВОГО юзера он
        # обязан идти после upsert — строки до неё ещё нет.
        await self._users.set_bot_started(telegram_id, now)
        await self._events.add(telegram_id, EventKind.START, meta=link_source(payload))
        return first_contact

    async def register_write_access(
        self, telegram_id: int, now: datetime, source: str
    ) -> None:
        """Боту разрешили писать в личку — тот же итог, что и /start, но без ухода в чат.

        Telegram даёт два пути к праву написать первым: кнопка START в чате и нативный
        попап `requestWriteAccess()` внутри Mini App. Второй короче на целый экран, и
        именно им теперь открывается кинотеатр для пришедших из поиска — раньше каждый
        третий останавливался здесь и не получал ни одного фильма.

        `source`: "auto" — разрешение уже было, узнали из initData при входе;
        "prompt" — человек только что нажал «Разрешить» в попапе.
        """
        await self._users.set_bot_started(telegram_id, now)
        await self._events.add(telegram_id, EventKind.WRITE_ACCESS, meta=source)

    async def register_paywall(self, telegram_id: int, movie_id: int | None) -> None:
        """Человек упёрся в пэйволл: смотреть хочет, а доступа и подарка уже нет.

        Ключевая точка отказа воронки. Событие есть и в `PlaybackService`, но туда
        попадают лишь те, у кого доступ протух между открытием карточки и нажатием
        «Көру» — единицы. Обычный путь короче: фронт знает про отсутствие доступа сам
        и рисует пэйволл, не спрашивая сервер. Поэтому счётчик и стоял на нуле всё
        время, пока метрика считалась собранной.
        """
        await self._events.add(
            telegram_id, EventKind.PAYWALL, meta=str(movie_id) if movie_id else None
        )

    async def register_checkout(self, telegram_id: int, tariff: str, method: str) -> None:
        """Человек выбрал тариф и способ и нажал «оплатить» (meta = «тариф:способ»).

        Между пэйволлом и чеком люди теряются в девяти случаях из десяти, а увидеть, на
        каком шаге — до этого события было нечем: ни выбор тарифа, ни переход к оплате
        не оставляли следа.
        """
        await self._events.add(telegram_id, EventKind.CHECKOUT, meta=f"{tariff}:{method}")

    async def register_handoff(
        self, telegram_id: int, outcome: HandoffOutcome, platform: str, launch: str | None = None
    ) -> None:
        """Уход из Mini App в чат за видео: попытка и, если не вышло, застревание.

        Меряет последний шаг воронки, на котором сервер слеп: видео он отправил, а дошёл
        ли до него человек — зависит от нативного клиента Telegram, который на просьбу
        закрыть Mini App может не отреагировать (⚠️ у `WebApp.close()` нет ни ответа, ни
        ошибки). Разбивка по платформе и нужна затем, чтобы чинить это по фактам, а не по
        догадкам: `STUCK` к `TRY` в пределах одной платформы — доля сломанных уходов.

        `launch` — прямая ссылка (`direct`) или чат бота (`chat`): дорога в чат у них разная,
        и ломалась именно первая. Старый фронт его не шлёт — тогда в `meta` два поля.
        """
        meta = f"{outcome.value}:{platform}" + (f":{launch}" if launch else "")
        await self._events.add(telegram_id, EventKind.HANDOFF, meta=meta)

    async def register_search(self, telegram_id: int, query: str, found: int) -> None:
        """Человек искал в каталоге — и вот что нашёл (`found = 0` = не нашёл ничего).

        Пишет ФРОНТ, а не серверный `/api/movies/search`, и это принципиально. Поиск
        на фронте дебаунсится на 300 мс, то есть один человек, набирая «кунг фу панда»,
        отправляет серверу «кун», «кунг ф», «кунг фу пан» — префиксы недонабранного
        слова. Записывай мы каждый такой запрос, топ спроса состоял бы из огрызков, а
        очередь на озвучку — из них же с нулевым результатом. «На чём человек
        ОСТАНОВИЛСЯ» знает только клиент (по паузе в наборе), поэтому факт приходит
        оттуда — та же причина, по которой оттуда приходит `paywall`: сервер об этой
        развилке не узнаёт по своим запросам.

        Слишком короткий запрос отбрасывает `normalize_query` — спроса в одной букве нет.
        """
        normalized = normalize_query(query)
        if not normalized:
            return
        await self._searches.add(telegram_id, normalized, max(found, 0))
