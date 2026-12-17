"""Суточный отчёт QazaqMusic. Telegram подтверждает выдачу, но не нажатие Play."""

from dataclasses import dataclass
from datetime import datetime
from html import escape

from app.domain.analytics.percent import change
from app.domain.music.chart import ChartEntry


@dataclass(frozen=True, slots=True)
class MusicReport:
    until: datetime
    visitors: int
    opens: int
    previous_visitors: int
    previous_opens: int
    week: int
    previous_week: int
    returning: int
    recipients: int
    sent: int
    uploads: int
    added: int
    catalog: int
    history_days: int
    top: tuple[ChartEntry, ...]


def _trend(current: int, previous: int) -> str:
    if current == previous:
        return "өзгеріс жоқ"
    percent = change(current, previous)
    suffix = f", {percent:+d}%" if percent else ""
    return f"{current - previous:+d}{suffix}"


def render_music_report(r: MusicReport) -> str:
    def daily(value: int, previous: int) -> str:
        return f" ({_trend(value, previous)})" if r.history_days >= 2 else ""

    lines = [
        f"🎧 <b>QazaqMusic · {r.until:%d.%m.%Y}</b>",
        f"Соңғы 24 сағат · Алматы уақытымен {r.until:%H:%M}",
        "",
        "<b>Алдыңғы тәулікпен салыстыру</b>" if r.history_days >= 2 else "<b>Аудитория</b>",
        f"👥 Кіргендер — <b>{r.visitors}</b> адам{daily(r.visitors, r.previous_visitors)}",
    ]
    if r.history_days >= 8:
        lines.append(f"↩️ Соның ішінде алдыңғы 7 күнде де кіргендер — {r.returning} адам")
    lines.append(f"📱 Бөлімді ашу саны — <b>{r.opens}</b>{daily(r.opens, r.previous_opens)}")
    if r.history_days >= 14:
        lines.append(
            f"📅 Соңғы 7 күнде — {r.week} адам "
            f"(алдыңғы 7 күнмен салыстырғанда {_trend(r.week, r.previous_week)})"
        )
    elif r.history_days >= 7:
        lines.append(f"📅 Соңғы 7 күнде — {r.week} адам")
    elif r.history_days < 2:
        lines.append("<i>Салыстыру үшін дерек жиналып жатыр.</i>")

    lines.extend([
        "",
        "<b>Бот пен каталог</b>",
        f"💬 Бот {r.recipients} адамға {r.sent} ән жіберді",
        f"🎵 Каталогта — {r.catalog} ән",
        f"➕ Жаңа әндер — {r.added} (қолданушылар қосқаны — {r.uploads})",
    ])
    if r.top:
        lines.extend(["", "<b>Ең көп адам сұратқан әндер</b>"])
        for pos, entry in enumerate(r.top, 1):
            song = escape(" ".join(f"{entry.performer} — {entry.title}".split())[:96])
            lines.append(f"{pos}. {song} · {entry.plays} адам")
    return "\n".join(lines)
