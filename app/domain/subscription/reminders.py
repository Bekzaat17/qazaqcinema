"""Напоминание о конце суточного доступа: когда и кому.

Сутки — 88% покупок, а после конца суток повторно платит лишь каждый пятый. За пару
часов до конца человек ещё смотрит, и предложение месяца приходит вовремя, а не когда
доступ уже закрыт и интерес остыл.

Окно считается от `now`, округлённого вниз до шага джоба: джоб идёт по крону
(`*/15`), поэтому окна соседних прогонов стыкуются без дыр и пересечений, а перезапуск
бота посреди четверти не шлёт письмо второй раз.
"""

from __future__ import annotations

from datetime import datetime, timedelta

# Чей конец срока напоминаем: только суточный доступ. Месячным про «бітеді» пишет
# `expire_due` по факту, а продление месяца — отдельный разговор.
DAY_PASS = "1_day"
LEAD = timedelta(hours=2)
STEP = timedelta(minutes=15)


def reminder_window(now: datetime) -> tuple[datetime, datetime]:
    """[начало, конец) сроков окончания, о которых пишем в этот прогон."""
    step = int(STEP.total_seconds())
    floored = datetime.fromtimestamp(int(now.timestamp()) // step * step, tz=now.tzinfo)
    start = floored + LEAD
    return start, start + STEP
