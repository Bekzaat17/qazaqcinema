from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app.domain.analytics.events import ChannelMemberChange, EventKind
from app.domain.analytics.report import DailyReport, PromotionStats
from app.domain.entities.enums import PaymentMethod, PaymentStatus, UserStatus
from app.domain.entities.movie import Movie
from app.domain.entities.subscription import PaymentRequest
from app.domain.entities.user import User
from app.infrastructure.db.models import (
    DailyReportModel,
    PaymentRequestModel,
    UserEventModel,
    UserModel,
    VideoDeliveryModel,
)
from app.infrastructure.db.repositories import (
    PgChannelMemberEventRepository,
    PgDailyMovieLog,
    PgDailyReportRepository,
    PgMilestoneRepository,
    PgMovieRepository,
    PgPaymentRepository,
    PgSearchQueryRepository,
    PgUserEventRepository,
    PgUserRepository,
    PgVideoDeliveryRepository,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


def _movie(title_kk: str, category: str, file_id: str, title_ru: str | None = None) -> Movie:
    return Movie(
        title_kk=title_kk,
        description="описание",
        categories=[category],
        poster_url="/posters/x.jpg",
        telegram_file_id=file_id,
        title_ru=title_ru,
    )


async def test_movie_add_and_get(session: AsyncSession) -> None:
    repo = PgMovieRepository(session)
    saved = await repo.add(
        Movie(
            title_kk="Арыстан Патша",
            title_ru="Король Лев",
            description="d",
            long_description="Ұзақ мәтін.\n\nДлинный текст.",
            categories=["disney"],
            poster_url="/posters/u.jpg",
            telegram_file_id="fid",
            year=1994,
            rating=8.5,
        )
    )
    assert saved.id is not None
    assert saved.created_at is not None  # проставлен server_default

    got = await repo.get(saved.id)
    assert got is not None
    assert got.title_kk == "Арыстан Патша"
    assert got.title_ru == "Король Лев"
    assert got.long_description == "Ұзақ мәтін.\n\nДлинный текст."
    assert got.telegram_file_id == "fid"


async def test_movie_list_and_search(session: AsyncSession) -> None:
    repo = PgMovieRepository(session)
    await repo.add(_movie("Арыстан Патша", "disney", "f1", title_ru="Король Лев"))
    await repo.add(_movie("Наруто", "anime", "f2"))

    assert len(await repo.list_all()) == 2
    assert len(await repo.list_all("anime")) == 1

    by_ru = await repo.search("король")  # по русскому названию
    assert [m.title_kk for m in by_ru] == ["Арыстан Патша"]

    by_kk = await repo.search("арыстан")  # по казахскому
    assert [m.title_kk for m in by_kk] == ["Арыстан Патша"]

    by_partial = await repo.search("нар")  # частичный ввод
    assert [m.title_kk for m in by_partial] == ["Наруто"]


async def test_movie_search_tolerates_typo_in_short_title(session: AsyncSession) -> None:
    """«шрик» обязан находить «Шрек».

    Триграммной похожести здесь не хватает: similarity('шрек','шрик') = 0.25 при пороге
    0.3 — на коротком слове одна опечатка выбивает сразу два общих триграмма. Ловит
    levenshtein по началу названия.
    """
    repo = PgMovieRepository(session)
    await repo.add(_movie("Шрек", "disney", "f1", title_ru="Шрек"))
    await repo.add(_movie("Наруто", "anime", "f2"))

    assert [m.title_kk for m in await repo.search("шрик")] == ["Шрек"]


async def test_movie_search_typo_works_regardless_of_case(session: AsyncSession) -> None:
    """levenshtein регистр НЕ приводит сам (в отличие от similarity) — снимаем его явно."""
    repo = PgMovieRepository(session)
    await repo.add(_movie("Шрек", "disney", "f1", title_ru="Шрек"))

    assert [m.title_kk for m in await repo.search("ШРИК")] == ["Шрек"]


async def test_movie_search_typo_matches_prefix(session: AsyncSession) -> None:
    """Сравниваем НАЧАЛО названия: «шрик» против всей строки «Шрек 2» дало бы 3 правки."""
    repo = PgMovieRepository(session)
    await repo.add(_movie("Шрек 2", "disney", "f1", title_ru="Шрек 2"))

    assert [m.title_kk for m in await repo.search("шрик")] == ["Шрек 2"]


async def test_movie_search_ignores_typos_in_very_short_queries(session: AsyncSession) -> None:
    """На 1–3 буквах допуск не работает: «кот» иначе притащил бы «кит», «код» и «рот»."""
    repo = PgMovieRepository(session)
    await repo.add(_movie("Кит", "disney", "f1", title_ru="Кит"))

    assert await repo.search("кот") == []


async def test_movie_search_puts_exact_match_above_fuzzy(session: AsyncSession) -> None:
    """Точно набранное — выше исправленного: иначе опечатка перебивала бы прямое попадание."""
    repo = PgMovieRepository(session)
    await repo.add(_movie("Шрик", "disney", "f1", title_ru="Шрик"))   # ровно то, что ввели
    await repo.add(_movie("Шрек", "disney", "f2", title_ru="Шрек"))   # найдено по опечатке

    assert [m.title_kk for m in await repo.search("шрик")] == ["Шрик", "Шрек"]


async def test_movie_search_still_finds_long_title_typos(session: AsyncSession) -> None:
    """Регрессия: старый путь через similarity никуда не делся."""
    repo = PgMovieRepository(session)
    await repo.add(_movie("Гарфилд", "disney", "f1", title_ru="Гарфилд"))

    assert [m.title_kk for m in await repo.search("гарфилт")] == ["Гарфилд"]


async def test_movie_rotation_pool_is_ordered_and_cuts_off_new_releases(
    session: AsyncSession,
) -> None:
    """Фильтра по баннеру нет намеренно: hero строится и из постера."""
    repo = PgMovieRepository(session)
    first = await repo.add(_movie("Бірінші", "disney", "f1"))
    second = await repo.add(_movie("Екінші", "anime", "f2"))

    assert await repo.list_rotation_ids() == [first.id, second.id]
    assert await repo.list_rotation_ids(datetime.now(UTC) - timedelta(days=30)) == []


async def test_daily_movie_log_keeps_the_first_choice_until_replaced(
    session: AsyncSession,
) -> None:
    movies = PgMovieRepository(session)
    first = (await movies.add(_movie("Бірінші", "disney", "f1"))).id
    second = (await movies.add(_movie("Екінші", "anime", "f2"))).id
    assert first and second
    log = PgDailyMovieLog(session)
    day = date(2026, 8, 19)
    assert await log.get(day) is None

    assert await log.claim(day, first) == first
    assert await log.claim(day, second) == first  # проигравший гонку получает чужой выбор
    await log.replace(day, second)
    assert await log.get(day) == second

    await log.claim(day + timedelta(days=3), second)
    assert await log.last_shown() == {second: day + timedelta(days=3)}


def _rated(title_kk: str, file_id: str, rating: float | None) -> Movie:
    return Movie(
        title_kk=title_kk,
        description="d",
        categories=["film"],
        poster_url="/p.jpg",
        telegram_file_id=file_id,
        rating=rating,
    )


async def test_movie_list_recent_and_popular(session: AsyncSession) -> None:
    repo = PgMovieRepository(session)
    a = await repo.add(_movie("A", "disney", "f1"))
    b = await repo.add(_movie("B", "anime", "f2"))
    c = await repo.add(_movie("C", "film", "f3"))  # новейший (больший id)

    assert [m.title_kk for m in await repo.list_recent(2)] == ["C", "B"]  # новизна + обрезка

    assert a.id and b.id and c.id
    await repo.increment_play_count(c.id)
    await repo.increment_play_count(c.id)
    await repo.increment_play_count(b.id)

    popular = await repo.list_popular(3)
    assert [m.title_kk for m in popular] == ["C", "B", "A"]  # по просмотрам (C=2,B=1,A=0)
    got = await repo.get(c.id)
    assert got is not None and got.play_count == 2  # счётчик доехал до домена


async def test_movie_list_popular_falls_back_to_rating(session: AsyncSession) -> None:
    repo = PgMovieRepository(session)
    for title, fid, rating in [("Low", "l", 6.0), ("High", "h", 9.0), ("NoRating", "n", None)]:
        await repo.add(_rated(title, fid, rating))

    # просмотров нет у всех → сортировка проваливается на rating (NULLS LAST)
    assert [m.title_kk for m in await repo.list_popular(3)] == ["High", "Low", "NoRating"]


async def test_movie_list_page_filters_and_paginates(session: AsyncSession) -> None:
    repo = PgMovieRepository(session)
    for i in range(5):
        await repo.add(_movie(f"D{i}", "disney", f"d{i}"))
    for i in range(3):
        await repo.add(_movie(f"A{i}", "anime", f"a{i}"))

    items, total = await repo.list_page(
        categories=["anime"], sort="year", direction="desc", limit=10, offset=0
    )
    assert total == 3
    assert all("anime" in m.categories for m in items)

    first, total = await repo.list_page(
        categories=[], sort="year", direction="desc", limit=4, offset=0
    )
    assert total == 8 and len(first) == 4
    second, _ = await repo.list_page(
        categories=[], sort="year", direction="desc", limit=4, offset=4
    )
    assert len(second) == 4
    assert {m.id for m in first}.isdisjoint({m.id for m in second})  # страницы не пересекаются


async def test_movie_list_page_sorts_by_rating_nulls_last(session: AsyncSession) -> None:
    repo = PgMovieRepository(session)
    for title, fid, rating in [("R6", "r6", 6.0), ("R9", "r9", 9.0), ("RN", "rn", None)]:
        await repo.add(_rated(title, fid, rating))

    desc_items, _ = await repo.list_page(
        categories=[], sort="rating", direction="desc", limit=10, offset=0
    )
    assert [m.title_kk for m in desc_items] == ["R9", "R6", "RN"]
    asc_items, _ = await repo.list_page(
        categories=[], sort="rating", direction="asc", limit=10, offset=0
    )
    assert [m.title_kk for m in asc_items] == ["R6", "R9", "RN"]  # без оценки всё равно в конце


async def test_movie_count_all(session: AsyncSession) -> None:
    """Размер каталога — знаменатель для нормировки метрик отчёта."""
    repo = PgMovieRepository(session)
    assert await repo.count_all() == 0

    await repo.add(_movie("a", "anime", "1"))
    await repo.add(_movie("b", "disney", "2"))

    assert await repo.count_all() == 2


async def test_movie_category_counts(session: AsyncSession) -> None:
    repo = PgMovieRepository(session)
    await repo.add(_movie("a", "anime", "1"))
    await repo.add(_movie("b", "anime", "2"))
    await repo.add(_movie("c", "disney", "3"))

    assert await repo.category_counts() == {"anime": 2, "disney": 1}


async def test_movie_multi_category(session: AsyncSession) -> None:
    """Фильм в нескольких категориях: находится по любой из них, считается в каждой."""
    repo = PgMovieRepository(session)
    await repo.add(
        Movie(
            title_kk="Мұзды өлке",
            description="d",
            categories=["disney", "fantasy", "girls"],
            poster_url="/p.jpg",
            telegram_file_id="f1",
        )
    )
    await repo.add(_movie("Наруто", "anime", "f2"))

    # overlap-фильтр: фильм всплывает по КАЖДОЙ своей категории
    for slug in ("disney", "fantasy", "girls"):
        items, total = await repo.list_page(
            categories=[slug], sort="year", direction="desc", limit=10, offset=0
        )
        assert total == 1 and items[0].title_kk == "Мұзды өлке"

    # мультивыбор чипов disney|anime → оба фильма (по одному разу, без дублей)
    items, total = await repo.list_page(
        categories=["disney", "anime"], sort="year", direction="desc", limit=10, offset=0
    )
    assert total == 2

    # каждая категория мультикатегорийного фильма прибавляет +1 к своему счётчику
    assert await repo.category_counts() == {"disney": 1, "fantasy": 1, "girls": 1, "anime": 1}


async def test_user_upsert_overwrites(session: AsyncSession) -> None:
    repo = PgUserRepository(session)
    await repo.upsert(User(telegram_id=10, username="neo"))
    await repo.upsert(User(telegram_id=10, username="trinity", status=UserStatus.ACTIVE))

    got = await repo.get(10)
    assert got is not None
    assert got.username == "trinity"
    assert got.status is UserStatus.ACTIVE


async def test_user_notifications_default_and_toggle(session: AsyncSession) -> None:
    repo = PgUserRepository(session)
    await repo.upsert(User(telegram_id=1, username="a"))  # notifications_enabled default True
    await repo.upsert(User(telegram_id=2, username="b"))

    assert set(await repo.list_notifiable()) == {1, 2}  # оба по умолчанию в аудитории

    await repo.set_notifications(1, enabled=False)       # тумблер выключил
    assert await repo.list_notifiable() == [2]           # ушёл из аудитории
    got = await repo.get(1)
    assert got is not None and got.notifications_enabled is False


async def test_upsert_preserves_notifications_flag(session: AsyncSession) -> None:
    # Критичный инвариант: upsert (логин/activate/expire/reject) НЕ сбрасывает opt-out.
    repo = PgUserRepository(session)
    await repo.upsert(User(telegram_id=7, username="neo"))
    await repo.set_notifications(7, enabled=False)  # юзер отписался от рассылок

    # повторный upsert с default-True в объекте (напр. смена статуса при оплате)
    await repo.upsert(User(telegram_id=7, username="neo", status=UserStatus.ACTIVE))

    got = await repo.get(7)
    assert got is not None
    assert got.status is UserStatus.ACTIVE           # статус обновился
    assert got.notifications_enabled is False        # но выбор по рассылкам сохранён


async def test_user_list_expired(session: AsyncSession) -> None:
    repo = PgUserRepository(session)
    now = datetime.now(UTC)
    await repo.upsert(
        User(telegram_id=1, status=UserStatus.ACTIVE, expires_at=now - timedelta(days=1))
    )
    await repo.upsert(
        User(telegram_id=2, status=UserStatus.ACTIVE, expires_at=now + timedelta(days=1))
    )

    expired = await repo.list_expired(now)
    assert [user.telegram_id for user in expired] == [1]


async def test_payment_lifecycle(session: AsyncSession) -> None:
    await PgUserRepository(session).upsert(User(telegram_id=5))
    repo = PgPaymentRepository(session)

    created = await repo.add(
        PaymentRequest(
            user_id=5, tariff="1_month", method=PaymentMethod.KASPI, proof_file_id="pf"
        )
    )
    assert created.id is not None
    assert created.status is PaymentStatus.PENDING
    assert created.created_at is not None

    updated = await repo.set_status(created.id, PaymentStatus.APPROVED, datetime.now(UTC))
    assert updated is not None
    assert updated.status is PaymentStatus.APPROVED
    assert updated.reviewed_at is not None


async def test_payment_receipt_fields_round_trip_and_mark_tariffs_used(
    session: AsyncSession,
) -> None:
    """Номер чека виден как «уже присылали», а отклонённая заявка акцию не тратит."""
    await PgUserRepository(session).upsert(User(telegram_id=31))
    repo = PgPaymentRepository(session)
    now = datetime.now(UTC)

    auto = await repo.add(
        PaymentRequest(
            user_id=31,
            tariff="1_month_promo",
            method=PaymentMethod.KASPI,
            status=PaymentStatus.APPROVED,
            reviewed_at=now,
            receipt_no="19205646952",
            receipt_amount=990,
            auto_approved=True,
        )
    )
    stored = await repo.get(auto.id)  # type: ignore[arg-type]
    assert stored is not None
    assert (stored.receipt_no, stored.receipt_amount, stored.auto_approved) == (
        "19205646952", 990, True
    )
    assert stored.reviewed_at is not None
    assert await repo.receipt_used("19205646952")
    assert not await repo.receipt_used("1")

    rejected = await repo.add(
        PaymentRequest(user_id=31, tariff="1_day", method=PaymentMethod.KASPI)
    )
    await repo.set_status(rejected.id, PaymentStatus.REJECTED, now)  # type: ignore[arg-type]
    assert await repo.used_tariffs(31) == {"1_month_promo"}


async def test_payment_grant_mark_reject_count_and_pending_window(
    session: AsyncSession,
) -> None:
    """Три ручки разового пути: отметка выдачи, счётчик отказов и окно напоминания."""
    users = PgUserRepository(session)
    for telegram_id in (21, 22):
        await users.upsert(User(telegram_id=telegram_id))
    repo = PgPaymentRepository(session)
    now = datetime.now(UTC)

    granted = await repo.add(
        PaymentRequest(user_id=21, tariff="1_month", method=PaymentMethod.KASPI)
    )
    assert granted.id is not None
    await repo.mark_granted(granted.id, now)
    assert (await repo.get(granted.id)).granted_at is not None  # type: ignore[union-attr]

    # Счётчик отказов — только по своему человеку: по нему решается, открывать ли доступ.
    rejected = await repo.add(
        PaymentRequest(user_id=21, tariff="1_day", method=PaymentMethod.KASPI)
    )
    assert rejected.id is not None
    await repo.set_status(rejected.id, PaymentStatus.REJECTED, now)
    assert await repo.count_rejected(21) == 1
    assert await repo.count_rejected(22) == 0

    # Окно напоминания: берём заявку возрастом 12–13 ч и не берём свежую.
    old_row = PaymentRequestModel(
        user_id=22,
        tariff="1_day",
        method=PaymentMethod.KASPI.value,
        status=PaymentStatus.PENDING.value,
        created_at=now - timedelta(hours=12, minutes=30),
    )
    session.add(old_row)
    await session.commit()

    aged = await repo.list_pending_aged(
        older_than=now - timedelta(hours=12), newer_than=now - timedelta(hours=13)
    )

    assert [request.user_id for request in aged] == [22]


async def _seed_delivery(
    session: AsyncSession, user_id: int, message_id: int, created_at: datetime
) -> int:
    """Выдача с ЯВНЫМ created_at: обычный `add` ставит now() (server_default) и состарить
    запись через него нельзя, а чистка по возрасту — ровно про created_at."""
    row = VideoDeliveryModel(
        user_id=user_id, chat_id=user_id, message_id=message_id, created_at=created_at
    )
    session.add(row)
    await session.commit()
    return row.id


async def test_delivery_list_due_respects_cutoff_and_limit(session: AsyncSession) -> None:
    await PgUserRepository(session).upsert(User(telegram_id=7))
    repo = PgVideoDeliveryRepository(session)
    now = datetime.now(UTC)
    old_a = await _seed_delivery(session, 7, 101, now - timedelta(hours=41))
    old_b = await _seed_delivery(session, 7, 102, now - timedelta(hours=50))
    await _seed_delivery(session, 7, 103, now - timedelta(hours=1))  # свежая — не трогать

    cutoff = now - timedelta(hours=40)
    due = await repo.list_due(cutoff, now, 10)

    assert {d.message_id for d in due} == {101, 102}
    assert {d.id for d in due} == {old_a, old_b}
    assert all(d.attempts == 0 for d in due)  # ещё не пробовали

    # limit режет пачку (ORDER BY id → стабильно первая)
    assert [d.id for d in await repo.list_due(cutoff, now, 1)] == [old_a]


async def test_delivery_reschedule_hides_row_until_due(session: AsyncSession) -> None:
    """Ключевой инвариант: отложенная строка выпадает из list_due до наступления срока.

    Именно это не даёт циклу чистки зациклиться на сбойной пачке и забить голову очереди.
    """
    await PgUserRepository(session).upsert(User(telegram_id=9))
    repo = PgVideoDeliveryRepository(session)
    now = datetime.now(UTC)
    row = await _seed_delivery(session, 9, 301, now - timedelta(hours=41))
    cutoff = now - timedelta(hours=40)

    await repo.reschedule([row], now + timedelta(hours=1))

    assert await repo.list_due(cutoff, now, 10) == []          # срок не подошёл — скрыта
    later = await repo.list_due(cutoff, now + timedelta(hours=2), 10)  # час спустя — видна
    assert [d.id for d in later] == [row]
    assert later[0].attempts == 1                              # попытка засчитана

    await repo.reschedule([], now)  # пустой список — no-op, не падаем


async def test_delivery_delete_many_removes_only_given_ids(session: AsyncSession) -> None:
    await PgUserRepository(session).upsert(User(telegram_id=8))
    repo = PgVideoDeliveryRepository(session)
    now = datetime.now(UTC)
    doomed = await _seed_delivery(session, 8, 201, now - timedelta(hours=41))
    kept = await _seed_delivery(session, 8, 202, now - timedelta(hours=41))

    await repo.delete_many([doomed])

    assert [d.id for d in await repo.list_for_user(8)] == [kept]
    await repo.delete_many([])  # пустой список — no-op, не падаем
    assert len(await repo.list_for_user(8)) == 1


# ── Журнал событий и счётчики отчёта (Фаза «фундамент аналитики») ──────────────


async def test_user_counters_ignore_excluded_ids(session: AsyncSession) -> None:
    """Счётчики отчёта: активные — по факту `expires_at > now`, админы — мимо кассы."""
    users = PgUserRepository(session)
    now = datetime.now(UTC)
    await users.upsert(User(telegram_id=1))  # админ
    await users.upsert(
        User(telegram_id=2, status=UserStatus.ACTIVE, expires_at=now + timedelta(days=1))
    )
    # Статус ACTIVE, но срок уже вышел: джоб гашения ходит раз в 15 минут, а отчёт
    # обязан показывать правду на момент отправки — такой юзер активным не считается.
    await users.upsert(
        User(telegram_id=3, status=UserStatus.ACTIVE, expires_at=now - timedelta(minutes=1))
    )

    assert await users.count_all() == 3
    assert await users.count_all(exclude=[1]) == 2
    assert await users.count_active(now) == 1
    assert await users.count_created_since(now - timedelta(minutes=5)) == 3
    assert await users.count_created_since(now + timedelta(minutes=5)) == 0


async def test_premium_and_returned_counts(session: AsyncSession) -> None:
    """`count_premium` — сток, `count_returned` — когорта «зарегистрировался и вернулся».

    Возврат обязан считаться по `OPEN` и ТОЛЬКО внутри окна: если бы в счёт шли
    события того же дня, что и регистрация, метрика показывала бы «вернулись все» —
    первый вход человека тоже пишет `open`.
    """
    users = PgUserRepository(session)
    events = PgUserEventRepository(session)
    await users.upsert(User(telegram_id=1, is_premium=True))
    await users.upsert(User(telegram_id=2, is_premium=True))
    await users.upsert(User(telegram_id=3))

    assert await users.count_premium() == 2
    assert await users.count_premium(exclude=[1]) == 1

    now = datetime.now(UTC)
    # Когорта — все трое (заведены только что); «вернулись» — те, у кого есть `open`.
    await events.add(1, EventKind.OPEN)
    await events.add(2, EventKind.START)  # /start возвратом не считается
    cohort = (now - timedelta(minutes=5), now + timedelta(minutes=5))
    window = (now - timedelta(minutes=5), now + timedelta(minutes=5))

    assert await users.count_returned(*cohort, *window) == 1
    assert await users.count_returned(*cohort, *window, exclude=[1]) == 0
    # Окно возврата в будущем — не вернулся никто, хотя когорта та же.
    future = (now + timedelta(minutes=5), now + timedelta(hours=1))
    assert await users.count_returned(*cohort, *future) == 0


async def test_search_queries_group_into_demand(session: AsyncSession) -> None:
    """Топ спроса и очередь на озвучку (`found = 0`) — из одной таблицы, разными предикатами."""
    users = PgUserRepository(session)
    await users.upsert(User(telegram_id=1))
    await users.upsert(User(telegram_id=2))
    searches = PgSearchQueryRepository(session)
    now = datetime.now(UTC)

    await searches.add(1, "шрек", found=2)
    await searches.add(2, "шрек", found=2)
    await searches.add(1, "гарри поттер", found=0)
    await searches.add(2, "гарри поттер", found=0)
    await searches.add(1, "наруто", found=0)

    window = (now - timedelta(minutes=5), now + timedelta(minutes=5))
    assert await searches.count(*window) == 5
    assert await searches.count_missing(*window) == 3

    top = await searches.top(*window, limit=10)
    assert [(d.query, d.hits, d.people) for d in top[:2]] == [
        ("гарри поттер", 2, 2),
        ("шрек", 2, 2),
    ]

    # Очередь на озвучку: только ненайденное, найденный «шрек» сюда не попадает.
    queue = await searches.top_missing(*window, limit=10)
    assert [(d.query, d.hits, d.people) for d in queue] == [
        ("гарри поттер", 2, 2),
        ("наруто", 1, 1),
    ]

    future = (now + timedelta(minutes=5), now + timedelta(hours=1))
    assert await searches.top_missing(*future, limit=10) == []


async def test_user_event_counts_by_kind_and_window(session: AsyncSession) -> None:
    users = PgUserRepository(session)
    await users.upsert(User(telegram_id=1))
    await users.upsert(User(telegram_id=2))
    events = PgUserEventRepository(session)
    now = datetime.now(UTC)

    await events.add(1, EventKind.OPEN)
    await events.add(1, EventKind.OPEN)  # тот же человек — уникальных всё ещё один
    await events.add(2, EventKind.OPEN)
    await events.add(2, EventKind.PLAY, meta="7")

    window = (now - timedelta(minutes=5), now + timedelta(minutes=5))
    assert await events.count(EventKind.OPEN, *window) == 3
    assert await events.count_unique_users(EventKind.OPEN, *window) == 2
    assert await events.count(EventKind.PLAY, *window) == 1
    # За пределами окна не считаем ничего.
    future = (now + timedelta(minutes=5), now + timedelta(hours=1))
    assert await events.count(EventKind.OPEN, *future) == 0


async def test_channel_member_events_count_by_change_and_window(
    session: AsyncSession,
) -> None:
    """Подписки и отписки считаются порознь, и человека из `users` для этого не нужно:
    на канал подписываются и те, кто бота ни разу не открывал."""
    members = PgChannelMemberEventRepository(session)
    now = datetime.now(UTC)

    await members.add(777, ChannelMemberChange.JOIN)
    await members.add(778, ChannelMemberChange.JOIN)
    await members.add(779, ChannelMemberChange.LEAVE)

    window = (now - timedelta(minutes=5), now + timedelta(minutes=5))
    assert await members.count(ChannelMemberChange.JOIN, *window) == 2
    assert await members.count(ChannelMemberChange.LEAVE, *window) == 1
    future = (now + timedelta(minutes=5), now + timedelta(hours=1))
    assert await members.count(ChannelMemberChange.JOIN, *future) == 0


def _report(**overrides: object) -> DailyReport:
    base: dict[str, object] = {
        "day": date(2026, 8, 13),
        "users_total": 10,
        "users_new": 1,
        "subs_active": 2,
        "catalog_size": 5,
        "opens_total": 3,
        "opens_unique": 2,
        "starts": 4,
        "plays": 1,
        "free_plays": 0,
        "daily_plays": 0,
        "paywalls": 1,
        "subscribes": 1,
        "expires": 0,
    }
    base.update(overrides)
    return DailyReport(**base)  # type: ignore[arg-type]


async def test_daily_report_save_is_upsert_by_day(session: AsyncSession) -> None:
    """Повторный прогон отчёта за тот же день перезаписывает строку, не плодит дубликат."""
    repo = PgDailyReportRepository(session)

    await repo.save(_report(catalog_size=5))
    await repo.save(_report(catalog_size=9))  # тот же day=2026-08-13, каталог подрос

    rows = (await session.execute(select(func.count()).select_from(DailyReportModel))).scalar()
    assert rows == 1
    saved = await session.get(DailyReportModel, date(2026, 8, 13))
    assert saved is not None and saved.catalog_size == 9


async def test_daily_report_list_range_is_inclusive_and_ordered(session: AsyncSession) -> None:
    repo = PgDailyReportRepository(session)
    await repo.save(_report(day=date(2026, 8, 13)))
    await repo.save(_report(day=date(2026, 8, 15)))
    await repo.save(_report(day=date(2026, 8, 20)))  # за пределами диапазона

    rows = await repo.list_range(date(2026, 8, 13), date(2026, 8, 15))

    assert [r.day for r in rows] == [date(2026, 8, 13), date(2026, 8, 15)]


async def test_milestone_add_and_list_recent(session: AsyncSession) -> None:
    repo = PgMilestoneRepository(session)
    now = datetime.now(UTC)
    await repo.add("Фильм дня іске қосылды", now, created_by=1)
    await repo.add("Сыйлық фильм тоқтатылды", now + timedelta(minutes=1), created_by=1)

    recent = await repo.list_recent(10)

    # Свежее — первым.
    assert [m.label for m in recent] == ["Сыйлық фильм тоқтатылды", "Фильм дня іске қосылды"]
    assert recent[0].created_by == 1


async def test_milestone_list_between_respects_window(session: AsyncSession) -> None:
    repo = PgMilestoneRepository(session)
    now = datetime.now(UTC)
    await repo.add("Ескі веха", now - timedelta(days=10), created_by=1)
    await repo.add("Осы аптадағы веха", now - timedelta(days=1), created_by=1)

    window = await repo.list_between(now - timedelta(days=7), now)

    assert [m.label for m in window] == ["Осы аптадағы веха"]


# ── похожие фильмы: правило «больше общих категорий — выше» живёт в SQL ────────
async def _seed_related(session: AsyncSession) -> PgMovieRepository:
    repo = PgMovieRepository(session)
    await repo.add(
        Movie(
            title_kk="Текущий",
            description="d",
            categories=["disney", "kids"],
            poster_url="/posters/a.jpg",
            telegram_file_id="f1",
        )
    )
    await repo.add(
        Movie(
            title_kk="Одна общая",
            description="d",
            categories=["disney"],
            poster_url="/posters/b.jpg",
            telegram_file_id="f2",
        )
    )
    await repo.add(
        Movie(
            title_kk="Две общие",
            description="d",
            categories=["disney", "kids"],
            poster_url="/posters/c.jpg",
            telegram_file_id="f3",
        )
    )
    await repo.add(
        Movie(
            title_kk="Ни одной",
            description="d",
            categories=["anime"],
            poster_url="/posters/d.jpg",
            telegram_file_id="f4",
        )
    )
    return repo


async def test_list_related_ranks_by_number_of_shared_categories(
    session: AsyncSession,
) -> None:
    repo = await _seed_related(session)

    found = await repo.list_related(categories=["disney", "kids"], exclude_id=1, limit=6)

    assert [m.title_kk for m in found] == ["Две общие", "Одна общая"]


async def test_list_related_excludes_the_movie_itself(session: AsyncSession) -> None:
    repo = await _seed_related(session)

    found = await repo.list_related(categories=["disney", "kids"], exclude_id=1, limit=6)

    assert all(m.id != 1 for m in found)


async def test_list_related_respects_the_limit(session: AsyncSession) -> None:
    """Подвал карточки — перелинковка, а не второй каталог."""
    repo = await _seed_related(session)

    found = await repo.list_related(categories=["disney", "kids"], exclude_id=1, limit=1)

    assert len(found) == 1


async def test_title_prefix_ignores_case_and_falls_back_to_kazakh_title(
    session: AsyncSession,
) -> None:
    repo = await _seed_related(session)

    assert [m.title_kk for m in await repo.list_by_title_prefix(["одна"])] == ["Одна общая"]
    assert await repo.list_by_title_prefix(["%"]) == []
    assert await repo.list_by_title_prefix([]) == []


async def test_list_page_sorted_by_newest_puts_the_last_added_first(
    session: AsyncSession,
) -> None:
    """Порядок SEO-страниц: свежее выше, и он стабилен между запросами."""
    repo = await _seed_related(session)

    items, total = await repo.list_page(
        categories=[], sort="newest", direction="desc", limit=10, offset=0
    )

    assert total == 4
    assert [m.title_kk for m in items] == ["Ни одной", "Две общие", "Одна общая", "Текущий"]


# ── фильтр по году и порядок «популярное» ──────────────────────────────────────
async def _seed_years(session: AsyncSession) -> PgMovieRepository:
    repo = PgMovieRepository(session)
    for title, year in (("A", 2024), ("B", 2024), ("C", 2023), ("D", None)):
        movie = _movie(title, "disney", f"fid-{title}")
        movie.year = year
        await repo.add(movie)
    return repo


async def test_list_page_filters_by_year(session: AsyncSession) -> None:
    repo = await _seed_years(session)

    items, total = await repo.list_page(
        categories=[], sort="newest", direction="desc", limit=10, offset=0, year=2024
    )

    assert total == 2
    assert {m.title_kk for m in items} == {"A", "B"}


async def test_year_counts_skips_movies_without_a_year(session: AsyncSession) -> None:
    """Страницы «без года» не существует — в счётчики такие строки попадать не должны."""
    repo = await _seed_years(session)

    assert await repo.year_counts() == {2024: 2, 2023: 1}


async def test_list_page_by_popularity_puts_the_most_played_first(
    session: AsyncSession,
) -> None:
    repo = PgMovieRepository(session)
    quiet = await repo.add(_movie("Тихий", "disney", "fid-q"))
    loud = await repo.add(_movie("Смотрят", "disney", "fid-l"))
    assert loud.id is not None
    for _ in range(3):
        await repo.increment_play_count(loud.id)

    items, _ = await repo.list_page(
        categories=[], sort="popular", direction="desc", limit=10, offset=0
    )

    titles = [m.title_kk for m in items]
    assert titles[0] == "Смотрят"
    assert quiet.title_kk in titles


async def test_popular_order_falls_back_to_rating_on_a_cold_start(
    session: AsyncSession,
) -> None:
    """Пока счётчики по нулям, «популярное» не должно быть просто каталогом."""
    repo = PgMovieRepository(session)
    unrated = _movie("Без оценки", "disney", "fid-1")
    rated = _movie("С оценкой", "disney", "fid-2")
    rated.rating = 9.0
    await repo.add(unrated)
    await repo.add(rated)

    items, _ = await repo.list_page(
        categories=[], sort="popular", direction="desc", limit=10, offset=0
    )

    assert [m.title_kk for m in items] == ["С оценкой", "Без оценки"]


async def test_day_pass_ending_window_and_referrals(session: AsyncSession) -> None:
    """Кому кончаются сутки в окне; пригласивший ставится раз, награда забирается раз."""
    users = PgUserRepository(session)
    now = datetime.now(UTC)
    soon = now + timedelta(hours=2, minutes=5)
    later = now + timedelta(hours=5)
    seed = ((1, soon, "1_day"), (2, soon, "1_month"), (3, later, "1_day"))
    for telegram_id, expires, tariff in seed:
        await users.upsert(
            User(telegram_id, status=UserStatus.ACTIVE, expires_at=expires, selected_tariff=tariff)
        )
    for telegram_id in (1, 2, 3):
        await users.set_bot_started(telegram_id, now)
    window = (now + timedelta(hours=2), now + timedelta(hours=2, minutes=15))
    assert await users.list_tariff_ending("1_day", *window) == [1]

    assert await users.set_referrer(2, 1)
    assert not await users.set_referrer(2, 3)              # ставится один раз
    assert await users.set_referrer(3, 1)
    assert await users.claim_referral_reward(2, now) == 1
    assert await users.claim_referral_reward(2, now) is None
    assert await users.claim_referral_reward(1, now) is None  # его никто не приглашал
    assert await users.referral_stats(1) == (2, 1)


async def test_recent_misses_only_reachable_people(session: AsyncSession) -> None:
    users = PgUserRepository(session)
    now = datetime.now(UTC)
    for telegram_id in (1, 2, 3):
        await users.upsert(User(telegram_id=telegram_id))
    await users.set_bot_started(1, now)
    await users.set_bot_started(2, now)
    await users.set_notifications(2, False)
    searches = PgSearchQueryRepository(session)
    await searches.add(1, "гринч", found=0)
    await searches.add(1, "гринч", found=0)
    await searches.add(1, "шрек", found=2)
    await searches.add(2, "гринч", found=0)   # отключил рассылки
    await searches.add(3, "гринч", found=0)   # чата с ботом нет

    assert await searches.recent_misses(now - timedelta(minutes=5)) == [(1, "гринч")]


async def test_promotions_count_people_and_only_approved_payments(session: AsyncSession) -> None:
    end = datetime(2026, 12, 23, 17, tzinfo=UTC)
    start = end - timedelta(days=1)
    before = start - timedelta(seconds=1)
    for uid in range(1, 7):
        session.add(UserModel(telegram_id=uid, referred_by=1 if uid in (2, 3, 6) else None))
    await session.flush()
    for uid, at in [(2, start), (2, start), (3, before), (3, start), (4, start), (6, start)]:
        session.add(UserEventModel(user_id=uid, kind="start", meta="ref", created_at=at))
    for uid in (1, 1, 2, 6):
        session.add(UserEventModel(user_id=uid, kind="bonus", meta="referral", created_at=start))
    session.add(UserEventModel(user_id=4, kind="bonus", meta="other", created_at=start))
    for uid, status, at in [
        (1, "approved", start), (2, "pending", None), (3, "rejected", start),
        (4, "approved", end), (5, "approved", start), (6, "approved", start),
    ]:
        session.add(PaymentRequestModel(
            user_id=uid, status=status, method="kaspi", created_at=before, reviewed_at=at,
            tariff="1_month" if uid == 5 else "1_month_promo",
        ))
    await session.flush()
    repo = PgDailyReportRepository(session)
    assert await repo.promotions(start, end, [6]) == PromotionStats(1, 2, 1)
    assert await repo.promotions(start, end, []) == PromotionStats(2, 3, 2)
