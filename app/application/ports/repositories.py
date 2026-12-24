"""Порты репозиториев (DIP). Сервисы зависят от этих Protocol, не от инфраструктуры.

Интерфейсы намеренно мелкие и раздельные (ISP): MovieRepository ≠ UserRepository ≠
PaymentRepository. Реализации — в app/infrastructure/db/repositories/.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import date, datetime
from typing import Literal, Protocol

from app.domain.analytics.events import ChannelMemberChange, EventKind
from app.domain.analytics.milestone import Milestone
from app.domain.analytics.report import DailyReport, PromotionStats
from app.domain.analytics.search import SearchDemand
from app.domain.entities.delivery import VideoDelivery
from app.domain.entities.enums import PaymentStatus
from app.domain.entities.movie import Movie
from app.domain.entities.season import Season
from app.domain.entities.series import Series
from app.domain.entities.subscription import PaymentRequest
from app.domain.entities.user import User

# Сортировка каталога — контракт между роутером, сервисом и репозиторием.
# Значения — белый список: репозиторий маппит их в колонки, сырую строку в SQL не пускаем.
# newest→по новизне (id), popular→по баллу популярности (тот же, что у полки «Танымал»).
SortField = Literal["year", "rating", "views", "newest", "popular"]
SortDir = Literal["asc", "desc"]


class MovieRepository(Protocol):
    async def add(self, movie: Movie) -> Movie: ...
    async def get(self, movie_id: int) -> Movie | None: ...
    async def list_all(self, category: str | None = None) -> list[Movie]: ...
    async def search(self, query: str) -> list[Movie]: ...
    async def list_rotation_ids(self, created_before: datetime | None = None) -> list[int]:
        """id фильмов (стабильный порядок) — пул выбора фильма дня.

        `created_before` — взять только добавленные РАНЬШЕ этого момента. Пул обязан быть
        неизменным внутри суток: выбор считается через `divmod` по длине каталога, и
        всякая новинка иначе сдвигала бы сегодняшнее бесплатное кино.

        Только id: кого показать сегодня, решает чистая функция `daily.pick_daily_id`,
        а карточку победителя достаёт `get`.
        """
        ...

    async def list_recent(self, limit: int) -> list[Movie]: ...
    async def list_popular(self, limit: int) -> list[Movie]: ...
    async def list_page(
        self,
        *,
        categories: list[str],
        sort: SortField,
        direction: SortDir,
        limit: int,
        offset: int,
        year: int | None = None,
    ) -> tuple[list[Movie], int]:
        """Страница витрины по фильтрам и сортировке + total тем же фильтром.

        `year` — год выпуска (страницы-хабы вида `/catalog/2024`); None → без фильтра.
        """
        ...
    async def category_counts(self) -> dict[str, int]: ...
    async def year_counts(self) -> dict[int, int]:
        """Сколько фильмов в каждом году выпуска. Один `GROUP BY`, без строк.

        Нужен и страницам `/catalog/<год>` (существует ли такая), и их перечислению в
        sitemap. Фильмы без года в счётчики не попадают: страницы «без года» нет.
        """
        ...

    async def list_related(
        self, *, categories: list[str], exclude_id: int, limit: int
    ) -> list[Movie]:
        """Фильмы, делящие с данным хотя бы одну категорию; больше общих категорий — выше.

        Отдельный запрос, а не фильтрация выгруженного каталога: блок «похожих» рисуется
        на КАЖДОЙ странице фильма, и краулер обходит их все — выгрузка витрины ради шести
        ссылок росла бы линейно с базой на каждый хит.
        """
        ...

    async def list_by_title_prefix(self, prefixes: Sequence[str]) -> list[Movie]:
        """Фильмы, чьё название (русское, иначе казахское) начинается с одного из `prefixes`.

        Кандидаты в части одной истории; окончательно их отбирает `domain/catalog/franchise`.
        """
        ...

    async def increment_play_count(self, movie_id: int) -> None: ...
    async def count_all(self) -> int:
        """Размер каталога — знаменатель для нормировки метрик отчёта (не растёт с базой:

        один `COUNT`, без выгрузки строк — в отличие от `list_rotation_ids`, которому
        нужны сами id.
        """
        ...

    async def list_by_season(self, season_id: int) -> list[Movie]:
        """Серии одного сезона, по возрастанию `episode_number` — эпизод-лист сериала.

        Двойное назначение: визард `/add` берёт отсюда последнюю серию, чтобы
        предзаполнить название/категории/описание новой (не печатать заново), а
        каталог — чтобы показать список серий на карточке сезона.
        """
        ...


class SeriesRepository(Protocol):
    """Сериал — только группировка сезонов (см. `domain/entities/series.Series`)."""

    async def add(self, series: Series) -> Series: ...
    async def get(self, series_id: int) -> Series | None: ...
    async def list_all(self) -> list[Series]: ...


class SeasonRepository(Protocol):
    """Сезон — держатель постера, общего на все свои серии (ISP: не смешан с Movie)."""

    async def add(self, season: Season) -> Season: ...
    async def get(self, season_id: int) -> Season | None: ...
    async def list_by_series(self, series_id: int) -> list[Season]: ...


class UserRepository(Protocol):
    async def get(self, telegram_id: int) -> User | None: ...
    async def get_for_update(self, telegram_id: int) -> User | None:
        """Прочитать и заблокировать карточку до upsert или завершения запроса.

        Ручные гранты из разных админских копий не должны перезаписывать друг друга.
        """
        ...

    async def upsert(self, user: User) -> User: ...
    async def list_expired(self, now: datetime) -> list[User]: ...
    async def list_tariff_ending(
        self, tariff: str, start: datetime, end: datetime
    ) -> list[int]:
        """Кому из купивших `tariff` срок кончается в [start, end) и кому можно написать."""
        ...
    async def set_referrer(self, telegram_id: int, referrer_id: int) -> bool:
        """Запомнить пригласившего; False — уже записан другой (ставится один раз)."""
        ...
    async def claim_referral_reward(self, telegram_id: int, now: datetime) -> int | None:
        """Забрать награду за приглашение атомарно: id пригласившего или None (нечего/уже)."""
        ...
    async def release_referral_reward(self, telegram_id: int) -> None:
        """Вернуть награду, если подарок выдать не удалось (следующий просмотр повторит)."""
        ...
    async def referral_stats(self, referrer_id: int) -> tuple[int, int]:
        """(сколько пришло по ссылке, сколько из них уже посмотрели и принесли награду)."""
        ...
    async def list_notifiable(self) -> list[int]: ...

    async def list_weekly_pickers(self, week: date, now: datetime) -> list[int]:
        """Кому сказать, что открылась новая неделя: те, кто брал фильм на `week`.

        Именно они, а не «все подряд»: человек уже один раз выбрал — значит механика ему
        нужна, и напоминание для него не спам. Рассылать всем, кто когда-либо открывал
        приложение, значило бы еженедельно дёргать людей, которым это неинтересно.

        Отсекаются: подписчики (им выбор не нужен), отключившие рассылки и те, у кого не
        открыт чат с ботом (письмо им физически не дойдёт).
        """
        ...

    async def list_weekly_idle(self, week: date, since_week: date, now: datetime) -> list[int]:
        """Кому напомнить, что окно закрывается: на `week` выбор не потрачен.

        Но ТОЛЬКО среди тех, кто пользовался им НЕДАВНО — начиная с `since_week`. Без
        нижней границы письмо «успейте взять» капало бы каждую субботу вечно всякому, кто
        однажды выбрал фильм и ушёл; без верхней (`weekly_week IS NOT NULL`) это была бы
        рассылка всей базе. Те же отсечения, что у `list_weekly_pickers`.
        """
        ...
    async def set_notifications(self, telegram_id: int, enabled: bool) -> None: ...

    async def set_bot_started(self, telegram_id: int, at: datetime | None) -> None:
        """Отметить открытый чат с ботом (`at`=время /start) либо снять факт (`at`=None).

        Без открытого чата бот не вправе написать первым — значит видео не дойдёт, и
        фронт обязан позвать человека в бота ДО того, как тот потратит подарок.
        """
        ...

    async def claim_free_view(self, telegram_id: int, movie_id: int, now: datetime) -> bool:
        """Забрать право на подарочный первый фильм; True — забрали именно мы.

        Обязана быть АТОМАРНОЙ (условный UPDATE, а не SELECT+UPDATE): два параллельных
        тапа по «Көру» иначе прошли бы проверку одновременно и раздали два подарка.
        """
        ...

    async def release_free_view(self, telegram_id: int, movie_id: int) -> None:
        """Вернуть право, если подаренное видео не доставлено (юзер не открыл чат с ботом).

        Сверять `movie_id`: за время неудачной отправки подарок мог уйти другим фильмом.
        """
        ...

    async def claim_weekly_pick(self, telegram_id: int, movie_id: int, week: date) -> bool:
        """Забрать недельный бесплатный выбор; True — забрали именно мы.

        `week` — ключ окна (понедельник, см. `domain/subscription/weekly`), а не срок:
        «прошлая неделя» и «не выбирал ни разу» одинаково означают «свободно», и обе
        ситуации обязано ловить ОДНО условие запроса.

        Атомарность — как у `claim_free_view` и по той же причине: два тапа по «Көру» на
        плохой связи иначе раздали бы два разных фильма на одну неделю.
        """
        ...

    async def release_weekly_pick(self, telegram_id: int, movie_id: int, week: date) -> None:
        """Вернуть выбор, если видео не доставлено (чат с ботом не открыт).

        Сверять И фильм, И неделю: слепой сброс стёр бы выбор, сделанный уже после
        неудачной отправки, — и человек получил бы на этой неделе два фильма.
        """
        ...

    # ── Счётчики для ежедневного отчёта (агрегаты считает БД, строки наружу не тащим) ──
    # `exclude` — кого не учитывать (админы: они пользуются кинотеатром служебно, и в
    # отчёте их присутствие завышало бы аудиторию; см. `AdminBlindEventRepository`).
    async def count_all(self, exclude: Collection[int] = ()) -> int: ...
    async def count_created_since(self, since: datetime, exclude: Collection[int] = ()) -> int: ...
    async def count_active(self, now: datetime, exclude: Collection[int] = ()) -> int: ...

    async def count_premium(self, exclude: Collection[int] = ()) -> int:
        """Сколько в базе владельцев Telegram Premium — прокси платёжеспособности.

        Величина СТОКОВАЯ (сколько их сейчас), как `count_all`: признак приходит в
        initData на каждом входе и может смениться в любой момент, поэтому «сколько
        стало Premium за день» из него не выводится и не считается.
        """
        ...

    async def count_returned(
        self, cohort_start: datetime, cohort_end: datetime, since: datetime, until: datetime,
        exclude: Collection[int] = (),
    ) -> int:
        """Сколько людей, ЗАВЕДЁННЫХ в `[cohort_start, cohort_end)`, заходили в `[since, until)`.

        Единственная метрика, которой у отчёта не было вообще: вернулся человек или нет.
        Без неё рост «всего юзеров» не отличить от протекающего ведра — а по живым
        данным именно ведро и протекало (79% посмотревших не вернулись ни разу).

        Считается джойном `users` × `user_events` в БД (один `COUNT(DISTINCT)`, строки
        наружу не идут) — стоимость не растёт с базой, как и у прочих счётчиков отчёта.
        Живёт в `UserRepository`, а не в `UserEventRepository`, потому что когорту
        задаёт дата РЕГИСТРАЦИИ: ведущая таблица здесь `users`.
        """
        ...


class FavoriteRepository(Protocol):
    """Избранное («Таңдаулы») — личный список, к правам доступа отношения не имеет.

    `add`/`remove` идемпотентны и возвращают, изменилось ли состояние: по этому же
    признаку двигается денормализованный `movies.favorites_count`, который участвует в
    сортировке «Танымал» (`domain/catalog/popularity.py`).
    """

    async def add(self, user_id: int, movie_id: int) -> bool: ...
    async def remove(self, user_id: int, movie_id: int) -> bool: ...
    async def list_for_user(self, user_id: int) -> list[Movie]: ...

    async def list_ids(self, user_id: int) -> list[int]:
        """Только id — фронт красит ими звёзды в лентах и каталоге.

        Отдельно от карточек фильма намеренно: ответы каталога кэшируются в Redis одни на
        всех, персональный флаг внутри них утёк бы между пользователями.
        """
        ...


class UserEventRepository(Protocol):
    """Значимые действия пользователей (`domain/analytics/events.EventKind`).

    Порт отдельный от `UserRepository` (ISP): здесь только запись факта и агрегаты,
    ничего про профиль и доступ.
    """

    async def add(self, user_id: int, kind: EventKind, meta: str | None = None) -> None:
        """Записать событие. **Fail-open**: сбой записи не должен ронять основной сценарий.

        Аналитика — побочная запись: не выданное видео или не заведённая подписка
        куда хуже, чем дырка в статистике. Деградация — в адаптере (тот же принцип,
        что у Redis-адаптеров), поэтому вызывающему не нужен try/except.
        """
        ...

    async def count(self, kind: EventKind, since: datetime, until: datetime) -> int: ...

    async def count_unique_users(self, kind: EventKind, since: datetime, until: datetime) -> int:
        """Сколько РАЗНЫХ людей сделали это за период (открытия кинотеатра «по головам»)."""
        ...


class ChannelMemberEventRepository(Protocol):
    """Подписки и отписки публичного канала (`domain/analytics/events.ChannelMemberChange`).

    Порт отдельный от `UserEventRepository` (ISP и разные таблицы): там журнал наших
    пользователей, здесь — движение в канале, где человек может быть нам вообще незнаком.
    """

    async def add(self, user_id: int, change: ChannelMemberChange) -> None:
        """Записать движение. **Fail-open**, как у журнала событий: сбой записи не должен
        ронять обработку апдейта (деградация — в адаптере)."""
        ...

    async def count(
        self, change: ChannelMemberChange, since: datetime, until: datetime
    ) -> int: ...


class SearchQueryRepository(Protocol):
    """Спрос, высказанный словами (`domain/analytics/search`).

    Отдельный мелкий порт (ISP): к профилю, доступу и воронке отношения не имеет —
    здесь только «что спрашивали» и агрегаты по этому. Запись, как и у журнала
    событий, **fail-open**: аналитика спроса не вправе уронить сам поиск.
    """

    async def add(self, user_id: int, query: str, found: int) -> None:
        """Записать запрос (уже нормализованный) и сколько по нему нашлось.

        `found = 0` — та самая заявка на контент, ради которой порт существует.
        """
        ...

    async def count(self, since: datetime, until: datetime) -> int: ...

    async def count_missing(self, since: datetime, until: datetime) -> int:
        """...из них с пустым результатом — сколько раз каталог не ответил на спрос."""
        ...

    async def top(self, since: datetime, until: datetime, limit: int) -> list[SearchDemand]:
        """Самые частые запросы за период — что вообще ищут (по убыванию частоты)."""
        ...

    async def top_missing(
        self, since: datetime, until: datetime, limit: int
    ) -> list[SearchDemand]:
        """Самые частые запросы БЕЗ результата — очередь на озвучку, по убыванию частоты.

        Главный метод порта: остальные описывают, как пользуются каталогом, а этот —
        чего в каталоге нет. Второй ключ сортировки — число разных людей: один
        упорный посетитель, перебирающий написания, не должен обгонять запрос,
        который спросили пятеро.
        """
        ...

    async def recent_misses(self, since: datetime) -> list[tuple[int, str]]:
        """Пары (юзер, запрос) без результата с `since` — тех, кому можно написать.

        Для «сообщим, когда появится»: отключившие рассылки и не открывшие чат с ботом
        сюда не попадают.
        """
        ...


class DailyReportRepository(Protocol):
    """История ежедневных снимков (`daily_reports`) — фундамент ретро-аналитики.

    Показатели акций рассчитываются отдельно для сообщения, без записи в снимок.
    """

    async def promotions(
        self, since: datetime, until: datetime, exclude: Collection[int]
    ) -> PromotionStats: ...

    async def save(self, report: DailyReport) -> None:
        """Upsert по `day`: повторный прогон отчёта за тот же день перезаписывает

        строку, а не плодит дубликаты (misfire/ручной перезапуск джоба — не редкость).
        """
        ...

    async def list_range(self, start: date, end: date) -> list[DailyReport]:
        """Снимки за диапазон дат (обе границы включительно), по возрастанию `day`.

        Единственный потребитель — еженедельный дайджест (`domain/analytics/
        weekly_report`): агрегирует уже посчитанное и сохранённое `save`, вместо
        повторного похода к `user_events` с более широким окном.
        """
        ...


class MilestoneRepository(Protocol):
    """Лента вех роста — см. `domain/analytics/milestone`."""

    async def add(self, label: str, occurred_at: datetime, created_by: int) -> Milestone: ...
    async def list_recent(self, limit: int) -> list[Milestone]: ...

    async def list_between(self, since: datetime, until: datetime) -> list[Milestone]:
        """Вехи внутри `[since, until)`, по возрастанию времени — контекст дайджеста."""
        ...


class PaymentRepository(Protocol):
    async def add(self, request: PaymentRequest) -> PaymentRequest: ...
    async def get(self, request_id: int) -> PaymentRequest | None: ...
    async def set_status(
        self, request_id: int, status: PaymentStatus, reviewed_at: datetime
    ) -> PaymentRequest | None: ...

    async def mark_granted(self, request_id: int, at: datetime) -> None:
        """Отметить, что по заявке открыли доступ, не дожидаясь модератора."""
        ...

    async def count_rejected(self, user_id: int) -> int:
        """Сколько чеков этого человека уже отклонили — за всю историю.

        По этому числу решается, открывать ли доступ авансом: без такого счётчика отказ
        ничего не значил бы — тот же скриншот можно залить снова и снова смотреть.
        """
        ...

    async def receipt_used(self, receipt_no: str) -> bool:
        """Присылали ли уже чек Kaspi с этим номером (в любой заявке, любого статуса)."""
        ...

    async def used_tariffs(self, user_id: int) -> set[str]:
        """Тарифы, на которые у человека есть НЕ отклонённые заявки.

        По ним гасится акция «один раз на человека»: отклонённая заявка право не тратит —
        человек ошибся файлом и должен суметь заплатить ещё раз.
        """
        ...

    async def list_pending_aged(
        self, older_than: datetime, newer_than: datetime
    ) -> list[PaymentRequest]:
        """Нерешённые заявки, созданные в окне (`newer_than`, `older_than`].

        Окно, а не «старше N часов», потому что напоминание ежечасное: без верхней
        границы одна забытая заявка капала бы в админ-чат каждый час до скончания века.
        """
        ...


class VideoDeliveryRepository(Protocol):
    """Учёт выданных видео-сообщений — чтобы удалять их по возрасту и при истечении подписки.

    Мелкий отдельный порт (ISP): к User/Movie/Payment отношения не имеет.
    """

    async def add(self, user_id: int, chat_id: int, message_id: int) -> None: ...
    async def list_for_user(self, user_id: int) -> list[VideoDelivery]: ...

    async def list_due(
        self, older_than: datetime, now: datetime, limit: int
    ) -> list[VideoDelivery]:
        """Выдачи старше `older_than`, у которых подошёл срок попытки. Не более `limit`.

        Именно ПАЧКОЙ (limit), а не целиком: таблица растёт с трафиком, тянуть её в память
        одним списком незачем — вызывающий крутит цикл, пока пачки не кончатся.

        `now` фильтрует по `next_attempt_at`: строки, отложенные после сбоя, в выборку не
        попадают, пока их срок не наступит. Это и не даёт циклу зациклиться на сбойной
        пачке, и не даёт ей забить голову очереди, вытеснив свежие выдачи.
        """
        ...

    async def delete_many(self, ids: list[int]) -> None:
        """Удалить строки разобранной пачки по id."""
        ...

    async def reschedule(self, ids: list[int], next_attempt_at: datetime) -> None:
        """Отложить повтор: attempts += 1, next_attempt_at = срок (временный сбой)."""
        ...
