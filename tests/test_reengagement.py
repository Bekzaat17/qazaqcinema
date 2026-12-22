"""Личные письма-возвраты: конец суток (предложить месяц) и «ваш фильм появился»."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.application.ports.broadcast import BroadcastMessage
from app.application.services.reengagement_service import ReengagementService
from app.domain.catalog.wishes import wish_matches
from app.domain.entities.movie import Movie
from app.domain.subscription.reminders import reminder_window

from tests.fakes import FakeSearches

_NOW = datetime(2026, 12, 22, 12, 7, 30, tzinfo=UTC)
_URL = "https://c.example/"


class _Queue:
    def __init__(self) -> None:
        self.sent: list[tuple[BroadcastMessage, list[int]]] = []

    async def enqueue(self, message: BroadcastMessage, recipient_ids: list[int]) -> int:
        self.sent.append((message, list(recipient_ids)))
        return len(recipient_ids)


class _Users:
    def __init__(self, ending: list[int]) -> None:
        self.ending = ending
        self.asked: list[tuple[str, datetime, datetime]] = []

    async def list_tariff_ending(self, tariff: str, start: datetime, end: datetime) -> list[int]:
        self.asked.append((tariff, start, end))
        return self.ending


class _Payments:
    def __init__(self, used: dict[int, set[str]]) -> None:
        self._used = used

    async def used_tariffs(self, user_id: int) -> set[str]:
        return self._used.get(user_id, set())


class _Lock:
    def __init__(self) -> None:
        self.held: set[str] = set()

    async def acquire(self, key: str, ttl_seconds: int) -> bool:
        if key in self.held:
            return False
        self.held.add(key)
        return True


def _service(
    queue: _Queue, users: _Users, used: dict[int, set[str]] | None = None,
    searches: FakeSearches | None = None, lock: _Lock | None = None,
) -> ReengagementService:
    return ReengagementService(
        queue, users, _Payments(used or {}), searches or FakeSearches(),  # type: ignore[arg-type]
        lock or _Lock(), _URL,
    )


# ── окно напоминания ─────────────────────────────────────────────────────────
def test_reminder_window_is_aligned_to_quarter_hour() -> None:
    """Запоздавший прогон смотрит то же окно, что и вовремя: соседние окна стыкуются."""
    start, end = reminder_window(_NOW)
    assert start == datetime(2026, 12, 22, 14, 0, tzinfo=UTC)
    assert end - start == timedelta(minutes=15)
    assert reminder_window(_NOW + timedelta(minutes=8))[0] == end


async def test_day_pass_reminder_offers_promo_once_and_month_after() -> None:
    queue, users = _Queue(), _Users([1, 2])
    service = _service(queue, users, used={2: {"1_month_promo"}})

    assert await service.remind_day_pass_ending(_NOW) == 2

    assert users.asked[0][0] == "1_day"
    by_audience = {tuple(ids): message for message, ids in queue.sent}
    promo, regular = by_audience[(1,)], by_audience[(2,)]
    assert "990" in promo.text and "1 290" in promo.text and "31 қаңтарға" in promo.text
    assert "990" not in regular.text and "1 290" in regular.text
    assert promo.button_url == f"{_URL}?offer=1"


async def test_day_pass_reminder_after_promo_end_offers_regular_month() -> None:
    queue = _Queue()
    await _service(queue, _Users([1])).remind_day_pass_ending(datetime(2027, 3, 1, tzinfo=UTC))
    assert "990" not in queue.sent[0][0].text


async def test_day_pass_reminder_silent_without_audience() -> None:
    queue = _Queue()
    assert await _service(queue, _Users([])).remind_day_pass_ending(_NOW) == 0
    assert queue.sent == []


# ── «сообщим, когда появится» ────────────────────────────────────────────────
def test_wish_matches_by_word_prefixes_ignoring_language_words() -> None:
    assert wish_matches("гринч", ["Гринч — похититель Рождества"])
    assert wish_matches("один дома қазақша", [None, "Один дома 2", "Home Alone 2"])
    assert wish_matches("грин", ["Гринч"])          # запрос, набранный не до конца
    assert not wish_matches("мультфильм", ["Гринч"])  # одни служебные слова — не фильм
    assert not wish_matches("ле", ["Лео"])            # слишком общий префикс
    assert not wish_matches("один дома", ["Один"])    # нужны ВСЕ слова запроса


def _movie(**kw: object) -> Movie:
    base: dict[str, object] = {
        "id": 7, "title_kk": "Гринч", "title_ru": "Гринч", "title_original": "The Grinch",
        "categories": [], "description": "", "poster_url": "", "telegram_file_id": "f",
    }
    base.update(kw)
    return Movie(**base)  # type: ignore[arg-type]


async def test_notify_wishers_writes_only_to_those_who_searched_it() -> None:
    searches = FakeSearches()
    await searches.add(1, "гринч", 0)
    await searches.add(1, "гринч", 0)   # один человек — одно письмо
    await searches.add(2, "the grinch", 0)
    await searches.add(3, "шрек", 0)
    await searches.add(4, "гринч", 3)   # нашёл — писать незачем
    queue = _Queue()

    wishers = await _service(queue, _Users([]), searches=searches).notify_wishers(_movie(), _NOW)

    assert wishers == {1, 2}
    message, audience = queue.sent[0]
    assert audience == [1, 2]
    assert "Гринч" in message.text and message.button_url == f"{_URL}?m=7"


async def test_notify_wishers_skips_later_episodes() -> None:
    searches = FakeSearches()
    await searches.add(1, "гринч", 0)
    queue = _Queue()
    service = _service(queue, _Users([]), searches=searches)
    assert await service.notify_wishers(_movie(episode_number=2, season_id=1), _NOW) == set()
    assert queue.sent == []


async def test_franchise_batch_sends_one_wish_dm_per_person() -> None:
    """Восемь «Гарри Поттеров» за вечер — искавшему одно письмо, а не восемь."""
    searches = FakeSearches()
    await searches.add(1, "гарри поттер", 0)
    queue, lock = _Queue(), _Lock()
    service = _service(queue, _Users([]), searches=searches, lock=lock)

    first = await service.notify_wishers(_movie(id=1, title_kk="Гарри Поттер 1"), _NOW)
    second = await service.notify_wishers(_movie(id=2, title_kk="Гарри Поттер 2"), _NOW)

    assert (first, second) == ({1}, set())
    assert len(queue.sent) == 1
