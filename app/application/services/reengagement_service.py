"""Личные письма, которые возвращают человека: конец суток и «ваш фильм появился».

Обе рассылки узкие и по поводу — в отличие от `BroadcastService`, который пишет всей
базе. Письмо уходит через ту же очередь (`BroadcastQueue`), так что лимиты Telegram
соблюдает worker, а не этот сервис.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta

from app.application.ports.broadcast import BroadcastMessage, BroadcastQueue
from app.application.ports.lock import Lock
from app.application.ports.repositories import (
    PaymentRepository,
    SearchQueryRepository,
    UserRepository,
)
from app.domain.catalog.daily import TZ
from app.domain.catalog.wishes import wish_matches
from app.domain.entities.movie import Movie
from app.domain.subscription.reminders import DAY_PASS, reminder_window
from app.domain.tariffs.catalog import TARIFFS, full_price, offered_tariffs
from app.domain.tariffs.tariff import Tariff

MONTH = "1_month"
# Сколько живёт ненайденный запрос: через два месяца человек уже нашёл фильм в другом
# месте, и письмо «появился» было бы шумом.
WISH_HORIZON = timedelta(days=60)
# Не чаще одного письма «появился» на человека за этот срок: франшизу заливают пачкой
# («Гарри Поттер» — восемь фильмов за вечер), и искавший получил бы восемь писем подряд.
WISH_COOLDOWN = timedelta(hours=12)

_DAY_PASS_PROMO = (
    "⏳ Тәуліктік қолжетімділік 2 сағаттан кейін аяқталады.\n\n"
    "🎁 Бір ай — небәрі {price} ₸ (әдеттегі баға {full} ₸). Ұсыныс {until} дейін, "
    "бір рет қана."
)
_DAY_PASS_MONTH = (
    "⏳ Тәуліктік қолжетімділік 2 сағаттан кейін аяқталады.\n\n"
    "Бір айлық жазылым — {price} ₸, тәулігіне ~{per_day} ₸. Күн сайын төлеуден әлдеқайда тиімді."
)
_OFFER_BUTTON = "🎁 Бір айға ауысу"
_WISH = "🔔 Сіз іздеген фильм қосылды: «{title}»\n\nКөру үшін төмендегі батырманы басыңыз 👇"
_WISH_BUTTON = "▶️ Көру"
_MONTHS_KK_DATIVE = (
    "қаңтарға", "ақпанға", "наурызға", "сәуірге", "мамырға", "маусымға",
    "шілдеге", "тамызға", "қыркүйекке", "қазанға", "қарашаға", "желтоқсанға",
)


def _with_param(url: str, key: str, value: str | int) -> str:
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{key}={value}"


def _price(value: int) -> str:
    return f"{value:,}".replace(",", " ")


class ReengagementService:
    def __init__(
        self,
        queue: BroadcastQueue,
        users: UserRepository,
        payments: PaymentRepository,
        searches: SearchQueryRepository,
        lock: Lock,
        webapp_url: str,
    ) -> None:
        self._queue = queue
        self._users = users
        self._payments = payments
        self._searches = searches
        self._lock = lock
        self._webapp_url = webapp_url

    async def remind_day_pass_ending(self, now: datetime) -> int:
        """За 2 часа до конца суток — предложить месяц (акционный, если он ещё положен)."""
        if not self._webapp_url:
            return 0
        start, end = reminder_window(now)
        groups: dict[str, list[int]] = {}
        for telegram_id in await self._users.list_tariff_ending(DAY_PASS, start, end):
            month = _month_offer(now, await self._payments.used_tariffs(telegram_id))
            if month is not None:
                groups.setdefault(month.slug, []).append(telegram_id)
        button = _with_param(self._webapp_url, "offer", 1)
        queued = 0
        for slug, audience in groups.items():
            message = BroadcastMessage(
                text=_day_pass_text(TARIFFS[slug]), button_text=_OFFER_BUTTON, button_url=button
            )
            queued += await self._queue.enqueue(message, audience)
        return queued

    async def notify_wishers(self, movie: Movie, now: datetime) -> set[int]:
        """Написать тем, кто искал этот фильм и не нашёл. Вернуть, кому написали.

        Серии сезона — только на первой: иначе каждая новая серия слала бы то же письмо.
        Пачка фильмов одной франшизы — одно письмо человеку (`WISH_COOLDOWN`).
        """
        if movie.id is None or not self._webapp_url:
            return set()
        if movie.episode_number is not None and movie.episode_number > 1:
            return set()
        titles = (movie.title_kk, movie.title_ru, movie.title_original)
        misses = await self._searches.recent_misses(now - WISH_HORIZON)
        matched = sorted({user for user, query in misses if wish_matches(query, titles)})
        cooldown = int(WISH_COOLDOWN.total_seconds())
        audience = {
            user for user in matched if await self._lock.acquire(f"wish_dm:{user}", cooldown)
        }
        if not audience:
            return set()
        message = BroadcastMessage(
            text=_WISH.format(title=movie.title_kk),
            button_text=_WISH_BUTTON,
            button_url=_with_param(self._webapp_url, "m", movie.id),
        )
        await self._queue.enqueue(message, sorted(audience))
        return audience


def _month_offer(now: datetime, used: Collection[str]) -> Tariff | None:
    """Какой месяц этому человеку продаётся сейчас: акционный или обычный."""
    return next((t for t in offered_tariffs(now, used) if MONTH in (t.slug, t.replaces)), None)


def _day_pass_text(month: Tariff) -> str:
    full = full_price(month)
    if full is not None and month.available_until is not None:
        return _DAY_PASS_PROMO.format(
            price=_price(month.price_kzt), full=_price(full), until=_until_kk(month.available_until)
        )
    per_day = round(month.price_kzt / month.duration.days)
    return _DAY_PASS_MONTH.format(price=_price(month.price_kzt), per_day=per_day)


def _until_kk(moment: datetime) -> str:
    """«31 қаңтарға» — последний день акции (граница `available_until` — полночь после)."""
    last_day = (moment.astimezone(TZ) - timedelta(seconds=1)).date()
    return f"{last_day.day} {_MONTHS_KK_DATIVE[last_day.month - 1]}"
