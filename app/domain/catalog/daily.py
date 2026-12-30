"""Фильм дня — какой фильм сегодня открыт всем бесплатно. Чистые функции.

Hero главной И ЕСТЬ фильм дня: лучшее место экрана обещает конкретное — вот это кино
сегодня можно посмотреть бесплатно. Курируемая карточка на этом месте упиралась в
пэйволл и не обещала ничего.

Правил два. Новинки 30 суток бесплатно не раздаются (`rotation_cutoff`): они — главный
повод купить подписку. И фильмы не повторяются, пока в пуле есть не показанные; когда
показаны все, выходит тот, кого не было дольше всех.

Раньше повторов избегала перестановка круга по номеру суток, без памяти о показах. Она
держалась на неизменной длине каталога, а каждая заливка пересобирала порядок заново — и
один фильм выходил трижды за квартал. Поэтому теперь показы записываются
(`DailyMovieLog`), и запись же держит фильм неизменным внутри суток.

Граница суток — **местная полночь (Asia/Almaty)**, а не UTC: «сегодня бесплатно» человек
читает по своим часам, и таймер «қалды» обязан сходиться с его вечером. Контейнеры живут
в UTC, поэтому зона задана явно (та же причина, что у `REPORT_TZ` в scheduler).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from random import Random
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Almaty")

# Сколько суток с заливки фильм считается новинкой и в ротацию не входит.
NEW_RELEASE_DAYS = 30


def local_day(now: datetime) -> date:
    """МЕСТНЫЕ сутки — ключ журнала фильмов дня."""
    return now.astimezone(TZ).date()


def rotation_cutoff(now: datetime) -> datetime:
    """В ротацию идут фильмы, залитые РАНЬШЕ этого момента."""
    return now - timedelta(days=NEW_RELEASE_DAYS)


def free_until(now: datetime) -> datetime:
    """Когда фильм дня сменится: ближайшая местная полночь.

    Отдаём наружу (в DTO главной), чтобы обратный отсчёт на фронте не пересчитывал
    часовой пояс сам: правило суток живёт в одном месте — здесь.
    """
    return datetime.combine(local_day(now) + timedelta(days=1), time.min, tzinfo=TZ)


def pick_daily_id(
    ids: Sequence[int], last_shown: Mapping[int, date], day: date
) -> int | None:
    """id фильма дня: случайный из не показанных, иначе — показанный раньше всех.

    Случайность засеяна сутками: один и тот же день при тех же данных даёт один ответ.
    """
    if not ids:
        return None
    unseen = [movie_id for movie_id in ids if movie_id not in last_shown]
    if unseen:
        return Random(day.toordinal()).choice(unseen)
    return min(ids, key=lambda movie_id: (last_shown[movie_id], movie_id))
