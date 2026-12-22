"""Фоновый планировщик (apscheduler). Все задачи — через REQUEST-scope dishka.

1. `expire_due` (15 мин) — гасит просроченные подписки: ACTIVE → EXPIRED + уведомление +
   чистка выданных видео. Доступ к контенту от этого джоба НЕ зависит (`has_active_access`
   считает `expires_at` в реальном времени на каждом запросе) — джоб лишь приводит статус
   и чат в порядок.
2. `purge_stale_videos` (1 час) — сносит выданные видео старше 40 ч. Главный механизм
   защиты контента: Telegram не даёт боту удалить сообщение старше 48 ч, поэтому выдачи
   надо забирать ЗАРАНЕЕ, не дожидаясь конца подписки (см. `VideoRetentionService`).

3. `daily_report` (раз в сутки, 22:00 по Алматы) — короткая сводка админам в личку:
   сколько всего людей, сколько активных подписок, сколько заходов/просмотров за день.
   Окно отчёта — скользящее (см. `domain/analytics/report.day_window`), поэтому час
   можно двигать свободно: дыр в сутках это не создаёт. Тем же вызовом `AnalyticsService.
   daily_report` пишет снимок в `daily_reports` (upsert по дню) — история накапливается
   сама, отдельного джоба на запись нет.

4. `weekly_report` (раз в неделю, воскресенье 22:10 по Алматы) — дайджест за 7 суток
   с сравнением к предыдущим 7 (в %), нормировкой на размер каталога и вехами роста
   за период (`domain/analytics/weekly_report`). Считает НЕ `user_events` заново, а
   агрегирует уже сохранённые снимки `daily_reports` — 10-минутный сдвиг от
   `daily_report` гарантирует, что сегодняшний снимок к этому моменту уже записан.

5. `daily_channel_post` (раз в сутки, 10:00 по Алматы) — пост про фильм дня в ПУБЛИЧНЫЙ
   канал-витрину. Фильм берётся у того же `DailyMovieService`, что рисует hero главной
   и пускает `PlaybackService`, иначе пост обещал бы одно кино, а приложение открывало
   другое. Канал не настроен (`BOT_PUBLIC_CHANNEL_ID=0`) → публикация no-op, джоб
   остаётся зарегистрированным (отключать его руками не нужно).

6. `content_post` (ежечасно, :00) — контент-план канала: спрашивает у
   сетки `plan.slot_for(now)`, есть ли слот на этот час (қара сөз по воскресеньям, квиз
   по понедельникам/четвергам…), берёт следующий элемент пула по ротации и публикует.
   Один джоб на все рубрики: расписание — данные в `plan.py`, а не набор крон-строк.
   Идемпотентность — `slot_key` UNIQUE в журнале, поэтому misfire-окно широкое (50 мин):
   бот, перезапущенный в 19:20, опубликует воскресный пост, а не пропустит неделю.

8. `weekly_pick_open` (понедельник 11:00 по Алматы) и 9. `weekly_pick_closing` (суббота
   11:00) — два письма в неделю про недельный бесплатный выбор: окно открылось и окно
   скоро закроется. Ровно два и ни одним больше; аудитория у обоих узкая (см.
   `BroadcastService`) — пишем тем, кто механикой уже пользовался, а не всей базе.
   11:00, а не 10:00: в 10:00 в канал уходит фильм дня, и два сообщения об одном
   приложении подряд читаются как спам.

7. `quiz_results` (ежечасно, :00) — разбор закрывшихся квизов: снять кнопки с поста,
   опубликовать ответ и статистику ответом на него. Отдельный джоб от `content_post`
   (другая ответственность), но тот же час: квиз закрывается в 21:00, и разбор уходит
   ровно тогда, когда обещано в посте.

8. `holiday_post_HHMM` — поздравления с праздниками. Джобов столько, сколько РАЗЛИЧНЫХ
   времён в календаре (`domain/channel/holidays.POST_TIMES`: 00:01 для Нового года,
   09:00 для остальных); все зовут один обработчик, а он спрашивает у календаря, какой
   сегодня праздник. Так «во сколько поздравлять» остаётся данными: новая дата —
   строка в справочнике, кода не касается. В праздник обычный слот сетки молчит.

9. `holiday_calendar_review` (раз в год, 1 декабря 10:00) — напоминание админам сверить
   календарь праздников: список по официальному календарю (закон меняется) и даты айтов по
   ДУМК. Машинную часть — чего в справочнике не хватает — считает `holidays.review_notes`.

11. `day_pass_reminder` (каждые 15 мин) — за 2 часа до конца суточного доступа предложить
   месяц (акционный, пока он положен). См. `ReengagementService`.

10. `pending_proofs_reminder` (ежечасно, :05) — напоминание админам о чеках, по которым
   решения так и нет. Доступ человеку открыт с момента загрузки чека, поэтому забытая
   заявка — это не «человек ждёт», а неснятый вопрос к оплате. Берёт заявки, чей возраст
   попал в окно ОДНОГО прогона (12–13 ч), а не «все старше 12 ч»: без верхней границы
   одна забытая заявка капала бы в чат каждый час до скончания века.

Джобы дёргают сервисы через REQUEST-scope контейнер (сессия БД + репозитории живут именно
там). Запуск/остановка — в `main.py`. Планировщик поднимает ТОЛЬКО процесс бота (api и
worker его не заводят) — поэтому отчёт уходит один раз, сколько бы реплик API ни было.
То же и про пост в канал: дубль там увидели бы все подписчики.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from html import escape

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from dishka import AsyncContainer

from app.application.ports.music import MusicRequestRepository
from app.application.ports.music_charts import ChartSource
from app.application.ports.repositories import PaymentRepository
from app.application.ports.telegram import AdminsUnreachableError, TelegramNotifier
from app.application.services.analytics_service import AnalyticsService
from app.application.services.broadcast_service import BroadcastService
from app.application.services.channel_service import ChannelService
from app.application.services.content_posting_service import ContentPostingService
from app.application.services.content_reminder_service import ContentReminderService
from app.application.services.quiz_service import QuizService
from app.application.services.reengagement_service import ReengagementService
from app.application.services.subscription_service import SubscriptionService
from app.application.services.video_retention_service import VideoRetentionService
from app.domain.analytics.music_report import render_music_report
from app.domain.analytics.report import render_report
from app.domain.analytics.search import MISSING_TOP
from app.domain.analytics.weekly_report import render_weekly_report
from app.domain.catalog.daily import TZ
from app.domain.channel.holidays import POST_TIMES as HOLIDAY_POST_TIMES
from app.domain.channel.holidays import review_notes
from app.domain.subscription.reminders import STEP as DAY_PASS_STEP
from app.infrastructure.db.repositories.music_report import PgMusicReports
from app.infrastructure.db.repositories.wave import PgWaveStore
from app.infrastructure.telegram.tag_worker import TagWorker

logger = logging.getLogger(__name__)

EXPIRE_INTERVAL_MINUTES = 15
DAY_PASS_STEP_MINUTES = int(DAY_PASS_STEP.total_seconds() // 60)
# Раз в час: выдача живёт 40 ч, до потолка Telegram (48 ч) остаётся запас в 8 часов —
# поэтому пропуск даже нескольких прогонов не превращает видео в неудаляемое.
PURGE_VIDEOS_INTERVAL_MINUTES = 60
# Отчёт — данные: когда и по какому времени. Часовой пояс задан ЯВНО (не «время сервера»):
# контейнеры живут в UTC, и без него «22:00» пришло бы в 3 утра по Казахстану.
REPORT_TZ = TZ
REPORT_HOUR = 22
REPORT_MINUTE = 0
# Сверка календаря праздников — 1 декабря: год ещё не кончился, ДУМК к этому времени
# обычно публикует даты айтов, и до Жаңа жыл есть месяц на правки.
CALENDAR_REVIEW_MONTH = 12
CALENDAR_REVIEW_DAY = 1
CALENDAR_REVIEW_HOUR = 10
# 10 минут после дневного отчёта того же дня — сегодняшний снимок `daily_reports`
# к этому моменту уже точно записан (weekly_report только читает историю, не считает
# заново). Воскресенье — просто конец недели, окно самого отчёта скользящее и от
# дня запуска не зависит.
WEEKLY_REPORT_DAY_OF_WEEK = "sun"
WEEKLY_REPORT_HOUR = 22
WEEKLY_REPORT_MINUTE = 10
# Пост про фильм дня в публичный канал — утром по Алматы (данные: крутить здесь).
# 10:00, а не в местную полночь, когда фильм фактически меняется: пост, ушедший в 00:00,
# к подъёму аудитории утонул бы под ночными сообщениями других каналов, а «бүгін тегін»
# должно попасть на глаза, пока день ещё не прошёл. Тот же `REPORT_TZ`: контейнеры в UTC,
# и без явной зоны «10:00» пришло бы в 5 утра по Казахстану.
DAILY_POST_HOUR = 10
DAILY_POST_MINUTE = 0
# Недельный выбор: письмо об открытии окна (понедельник) и о его закрытии (суббота).
# Час общий и НЕ 10:00 — в 10:00 уходит пост про фильм дня, и два сообщения об одном
# приложении подряд человек читает как спам.
WEEKLY_PICK_HOUR = 11
WEEKLY_PICK_OPEN_DAY = "mon"
WEEKLY_PICK_CLOSING_DAY = "sat"
# Через сколько часов нерешённый чек попадает в напоминание админам. Половина суток:
# доступ по нему уже работает, и вопрос «оплата настоящая?» не должен висеть сутками.
PENDING_REMINDER_HOURS = 12
# Минута часа для этого напоминания. Не :00 — там уже `content_post` и `quiz_results`,
# а очередь из трёх задач в одну секунду ничем не лучше разнесённой.
PENDING_REMINDER_MINUTE = 5


async def _expire_due_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        service = await request_container.get(SubscriptionService)
        count = await service.expire_due(datetime.now(UTC))
    if count:
        logger.info("Подписка истекла у %d пользователей → EXPIRED", count)




async def _purge_stale_videos_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        service = await request_container.get(VideoRetentionService)
        # Пачками внутри; число разобранных логирует сам сервис.
        await service.purge_stale(datetime.now(UTC))


async def _daily_report_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        analytics = await request_container.get(AnalyticsService)
        notifier: TelegramNotifier = await request_container.get(TelegramNotifier)
        now = datetime.now(UTC)
        report = await analytics.daily_report(now, REPORT_TZ)
        # Спрос — живой запрос по журналу поисков, не часть снимка (см. `SearchSummary`).
        demand = await analytics.search_demand(now, MISSING_TOP)
        # Вчерашний снимок — только ради прироста канала за сутки. Дельту не храним: это
        # производная, как и проценты (см. `render_report`).
        previous = await analytics.previous_report(report.day)
        promotions = await analytics.promotions(now)
        try:
            await notifier.notify_admins(render_report(report, demand, previous, promotions))
        except AdminsUnreachableError:
            # Никто из админов не получил сводку (не нажал /start / заблокировал бота).
            # Это не повод ронять джоб — цифры не потеряны, они всегда в БД.
            logger.warning("Ежедневный отчёт не доставлен ни одному админу")


async def _music_tags_job(container: AsyncContainer) -> None:
    async with container() as scope:
        worker = await scope.get(TagWorker)
        await worker.run()


async def _music_requests_job(container: AsyncContainer) -> None:
    async with container() as scope:
        requests = await scope.get(MusicRequestRepository)
        closed = await requests.reconcile(datetime.now(UTC))
        logger.info("QazaqMusic: закрыто устаревших заявок %d", closed)


async def _music_digest_job(container: AsyncContainer) -> None:
    async with container() as scope:
        now = datetime.now(UTC)
        source = await scope.get(ChartSource)
        # Не держим транзакцию и блокировку Postgres во время запросов к чартам.
        updates = await source.fetch(now.astimezone(REPORT_TZ).date())
        store = await scope.get(PgWaveStore)
        if await store.refresh(now, updates):
            logger.info("QazaqMusic: ночные подборки обновлены")


async def _music_report_job(container: AsyncContainer) -> None:
    # Даже при догоняющем запуске окно заканчивается ровно в 22:00 Алматы.
    until = datetime.now(REPORT_TZ).replace(
        hour=REPORT_HOUR, minute=REPORT_MINUTE, second=0, microsecond=0,
    )
    async with container() as scope:
        reports = await scope.get(PgMusicReports)
        report = await reports.daily(until.astimezone(UTC))
        notifier = await scope.get(TelegramNotifier)
        try:
            await notifier.notify_admins(render_music_report(report))
        except AdminsUnreachableError:
            logger.warning("Отчёт QazaqMusic не доставлен ни одному админу")


async def _weekly_report_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        analytics = await request_container.get(AnalyticsService)
        notifier: TelegramNotifier = await request_container.get(TelegramNotifier)
        report = await analytics.weekly_report(datetime.now(UTC), REPORT_TZ, MISSING_TOP)
        try:
            await notifier.notify_admins(render_weekly_report(report))
        except AdminsUnreachableError:
            logger.warning("Еженедельный дайджест не доставлен ни одному админу")


async def _content_post_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        posting = await request_container.get(ContentPostingService)
        if await posting.post_slot(datetime.now(UTC)):
            logger.info("Пост контент-плана опубликован в канале")


async def _holiday_post_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        posting = await request_container.get(ContentPostingService)
        if await posting.post_holiday(datetime.now(UTC)):
            logger.info("Поздравление с праздником опубликовано в канале")


async def _holiday_calendar_review_job(container: AsyncContainer) -> None:
    """Раз в год напомнить админам сверить календарь праздников на следующий год.

    Машина проверяет заполненность (даты айтов), человек — сам список: закон о праздниках
    меняется, и пропущенная поправка означает поздравление в неверную дату.
    """
    async with container() as request_container:
        notifier: TelegramNotifier = await request_container.get(TelegramNotifier)
        notes = review_notes(datetime.now(UTC))
        lines = [
            "🗓 <b>Мереке күнтізбесін сверить</b>",
            "",
            "1. Список праздников — по официальному календарю (закон меняется).",
            "2. Ораза/Құрбан айт на следующий год — по muftyat.kz.",
        ]
        if notes:
            lines += ["", "<b>Что не заполнено:</b>", *(f"• {escape(note)}" for note in notes)]
        lines += ["", "Файлы: <code>domain/channel/holidays.py</code>, "
                  "<code>content/holidays.yaml</code>"]
        try:
            await notifier.notify_admins("\n".join(lines))
        except AdminsUnreachableError:
            logger.warning("Напоминание о календаре праздников не доставлено админам")


async def _pending_proofs_reminder_job(container: AsyncContainer) -> None:
    """Напомнить админам о чеках, по которым решения нет `PENDING_REMINDER_HOURS` часов.

    Окно РОВНО одного прогона (12–13 ч назад), а не «все старше 12 ч»: джоб ежечасный, и
    без верхней границы каждая забытая заявка повторялась бы в чате каждый час — админы
    перестали бы читать эти письма на второй день.
    """
    now = datetime.now(UTC)
    async with container() as request_container:
        payments = await request_container.get(PaymentRepository)
        notifier: TelegramNotifier = await request_container.get(TelegramNotifier)
        aged = await payments.list_pending_aged(
            older_than=now - timedelta(hours=PENDING_REMINDER_HOURS),
            newer_than=now - timedelta(hours=PENDING_REMINDER_HOURS + 1),
        )
        if not aged:
            return
        lines = [
            f"⏳ <b>Шешілмеген чектер</b> ({PENDING_REMINDER_HOURS} сағат)",
            "",
            *(
                f"• №{request.id} · id {request.user_id} · {escape(request.tariff)}"
                for request in aged
            ),
            "",
            "Доступ ашық — ❌ басылмаса, ол жабылмайды.",
        ]
        try:
            await notifier.notify_admins("\n".join(lines))
        except AdminsUnreachableError:
            logger.warning("Напоминание о висящих чеках не доставлено админам")
        logger.info("Напоминание о висящих чеках: %d", len(aged))


async def _quiz_results_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        quiz = await request_container.get(QuizService)
        if count := await quiz.publish_due_results(datetime.now(UTC)):
            logger.info("Опубликовано разборов квиза: %d", count)


async def _daily_channel_post_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        channel = await request_container.get(ChannelService)
        # Исключений публикатор не бросает (деградация в адаптере), поэтому своего
        # try/except тут нет: джоб не может упасть из-за недоступного канала.
        if await channel.publish_daily_movie(datetime.now(UTC)):
            logger.info("Фильм дня опубликован в канале")


async def _weekly_pick_open_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        broadcast = await request_container.get(BroadcastService)
        if count := await broadcast.notify_weekly_pick_open(datetime.now(UTC)):
            logger.info("Письмо об открытии недельного выбора: %d адресатов", count)


async def _weekly_pick_closing_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        broadcast = await request_container.get(BroadcastService)
        if count := await broadcast.notify_weekly_pick_closing(datetime.now(UTC)):
            logger.info("Письмо о закрытии недельного выбора: %d адресатов", count)


async def _content_reminder_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        service = await request_container.get(ContentReminderService)
        if await service.remind(datetime.now(UTC)):
            logger.info("Напоминание о пополнении каталога доставлено")


async def _day_pass_reminder_job(container: AsyncContainer) -> None:
    async with container() as request_container:
        service = await request_container.get(ReengagementService)
        queued = await service.remind_day_pass_ending(datetime.now(UTC))
        if queued:
            logger.info("Напоминание о конце суток: %d адресатов", queued)


def build_scheduler(
    container: AsyncContainer, *,
    content_reminder_hour: int = 12, content_reminder_minute: int = 45,
) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        _music_tags_job, "interval", minutes=2, args=[container], id="music_tags",
        max_instances=1, coalesce=True, next_run_time=datetime.now(UTC) + timedelta(seconds=20),
    )
    scheduler.add_job(
        _expire_due_job,
        "interval",
        minutes=EXPIRE_INTERVAL_MINUTES,
        args=[container],
        id="expire_due",
    )
    scheduler.add_job(
        _day_pass_reminder_job,
        CronTrigger(minute=f"*/{DAY_PASS_STEP_MINUTES}", timezone=REPORT_TZ),
        args=[container],
        id="day_pass_reminder",
        # Окно считается от начала четверти (`reminder_window`), поэтому запоздавший
        # прогон шлёт ровно тем же людям, что и вовремя, а не теряет четверть.
        misfire_grace_time=DAY_PASS_STEP_MINUTES * 60 - 60,
        coalesce=True,
    )
    scheduler.add_job(
        _purge_stale_videos_job,
        "interval",
        minutes=PURGE_VIDEOS_INTERVAL_MINUTES,
        args=[container],
        id="purge_stale_videos",
    )
    scheduler.add_job(
        _daily_report_job,
        CronTrigger(hour=REPORT_HOUR, minute=REPORT_MINUTE, timezone=REPORT_TZ),
        args=[container],
        id="daily_report",
        # Бот перезапустился в 22:05 — отчёт за день всё равно уйдёт (в пределах часа),
        # а не пропадёт до завтра; coalesce не даёт послать его дважды.
        misfire_grace_time=3600,
        coalesce=True,
    )
    # Разносим две сводки, чтобы не запускать обе агрегации одновременно.
    scheduler.add_job(
        _music_report_job,
        CronTrigger(hour=REPORT_HOUR, minute=2, timezone=REPORT_TZ),
        args=[container],
        id="music_daily_report",
        misfire_grace_time=3600,
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        _weekly_report_job,
        CronTrigger(
            day_of_week=WEEKLY_REPORT_DAY_OF_WEEK,
            hour=WEEKLY_REPORT_HOUR,
            minute=WEEKLY_REPORT_MINUTE,
            timezone=REPORT_TZ,
        ),
        args=[container],
        id="weekly_report",
        misfire_grace_time=3600,
        coalesce=True,
    )
    scheduler.add_job(
        _daily_channel_post_job,
        CronTrigger(hour=DAILY_POST_HOUR, minute=DAILY_POST_MINUTE, timezone=REPORT_TZ),
        args=[container],
        id="daily_channel_post",
        # Бот перезапустился в 10:05 — пост всё равно уйдёт (в пределах часа), а
        # `coalesce` не даст опубликовать его дважды: дубль в публичном канале виден
        # всем подписчикам, в отличие от повторного отчёта в личку админа.
        misfire_grace_time=3600,
        coalesce=True,
    )
    scheduler.add_job(
        _content_post_job,
        CronTrigger(minute=0, timezone=REPORT_TZ),
        args=[container],
        id="content_post",
        # Меньше часа: следующий запуск сам проверит свой слот, а слоты в сетке стоят на
        # разные часы, поэтому 50 минут догоняют пропущенный час, не задевая следующий.
        misfire_grace_time=3000,
        coalesce=True,
    )
    # По одному джобу на КАЖДОЕ различное время из календаря праздников (сейчас 00:01 и
    # 09:00): ежечасный `content_post` стреляет в :00 и «поздравить первым, пока лента
    # пустая» не поймал бы. Во сколько поздравлять — данные, а не третий джоб в коде.
    for hour, minute in HOLIDAY_POST_TIMES:
        scheduler.add_job(
            _holiday_post_job,
            CronTrigger(hour=hour, minute=minute, timezone=REPORT_TZ),
            args=[container],
            id=f"holiday_post_{hour:02d}{minute:02d}",
            # Как у поста в канал: рестарт внутри окна догоняет поздравление, а
            # `coalesce` + UNIQUE slot_key не дают отправить его дважды.
            misfire_grace_time=3000,
            coalesce=True,
        )
    scheduler.add_job(
        _holiday_calendar_review_job,
        CronTrigger(
            month=CALENDAR_REVIEW_MONTH,
            day=CALENDAR_REVIEW_DAY,
            hour=CALENDAR_REVIEW_HOUR,
            timezone=REPORT_TZ,
        ),
        args=[container],
        id="holiday_calendar_review",
        # Сутки: напоминание раз в год, и пропустить его из-за рестарта бота нельзя —
        # следующего шанса не будет до декабря.
        misfire_grace_time=86400,
        coalesce=True,
    )
    scheduler.add_job(
        _weekly_pick_open_job,
        CronTrigger(day_of_week=WEEKLY_PICK_OPEN_DAY, hour=WEEKLY_PICK_HOUR, timezone=REPORT_TZ),
        args=[container],
        id="weekly_pick_open",
        # Час: опоздавшее на полдня письмо «жаңа апта» уже не про эту новость, а следующая
        # неделя наступит и без него. Догонять сутками тут нечего.
        misfire_grace_time=3600,
        coalesce=True,
    )
    scheduler.add_job(
        _weekly_pick_closing_job,
        CronTrigger(day_of_week=WEEKLY_PICK_CLOSING_DAY, hour=WEEKLY_PICK_HOUR, timezone=REPORT_TZ),
        args=[container],
        id="weekly_pick_closing",
        # Тут запас больше: письмо зовёт успеть до воскресенья, и даже к вечеру субботы
        # оно ещё полезно — в отличие от «жаңа апта», которое к тому времени протухает.
        misfire_grace_time=21600,
        coalesce=True,
    )
    scheduler.add_job(
        _pending_proofs_reminder_job,
        CronTrigger(minute=PENDING_REMINDER_MINUTE, timezone=REPORT_TZ),
        args=[container],
        id="pending_proofs_reminder",
        # Окно прогона узкое (12–13 ч), поэтому пропущенный час = потерянное напоминание
        # по этим заявкам. Полчаса догона хватает на рестарт, а `coalesce` не даёт
        # отправить накопившиеся запуски пачкой.
        misfire_grace_time=1800,
        coalesce=True,
    )
    scheduler.add_job(
        _quiz_results_job,
        CronTrigger(minute=0, timezone=REPORT_TZ),
        args=[container],
        id="quiz_results",
        # Разбор идемпотентен по `result_posted_at` — догонять можно смело.
        misfire_grace_time=3000,
        coalesce=True,
    )
    scheduler.add_job(
        _content_reminder_job,
        CronTrigger(
            hour=content_reminder_hour, minute=content_reminder_minute, timezone=REPORT_TZ
        ),
        args=[container],
        id="content_reminder",
        misfire_grace_time=1800,
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        _music_digest_job, CronTrigger(hour=3, minute=30, timezone=REPORT_TZ),
        args=[container], id="music_digest", misfire_grace_time=3600,
        coalesce=True, max_instances=1,
    )
    scheduler.add_job(
        _music_requests_job, CronTrigger(hour=4, minute=15, timezone=REPORT_TZ),
        args=[container], id="music_requests", next_run_time=datetime.now(UTC),
        coalesce=True, max_instances=1, misfire_grace_time=3600,
    )
    return scheduler
