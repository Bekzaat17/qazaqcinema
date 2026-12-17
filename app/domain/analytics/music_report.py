"""Суточный отчёт QazaqMusic. Telegram подтверждает выдачу, но не нажатие Play."""

from dataclasses import dataclass
from datetime import datetime

from app.domain.analytics.percent import change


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
    previous_recipients: int
    previous_sent: int
    uploads: int
    added: int
    catalog: int
    history_days: int
    recommendations: int = 0
    radio: int = 0
    bonuses: int = 0
    wave_savers: int = 0
    wave_requests: int = 0
    wave_returned: int = 0
    wave_cohort: int = 0
    wave_week: int = 0
    wave_prev: int = 0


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
    lines.extend([
        f"📱 Ашу саны — <b>{r.opens}</b>{daily(r.opens, r.previous_opens)}",
        f"🎧 Ән алғандар — <b>{r.recipients}</b> адам"
        f"{daily(r.recipients, r.previous_recipients)}",
        f"💬 Жіберілген әндер — <b>{r.sent}</b>{daily(r.sent, r.previous_sent)}",
    ])
    if r.history_days < 2:
        lines.append("<i>Салыстыру үшін дерек жиналып жатыр.</i>")
    if r.history_days >= 7:
        lines.extend(["", "<b>Аудиторияның өзгерісі</b>"])
        weekly = f"📅 Соңғы 7 күнде — <b>{r.week}</b> адам"
        if r.history_days >= 14:
            weekly += f" (алдыңғы 7 күнмен салыстырғанда {_trend(r.week, r.previous_week)})"
        lines.append(weekly)
    if r.history_days >= 8:
        lines.append(f"↩️ Қайта кіргендер — {r.returning} адам (алдыңғы 7 күнде де кірген)")

    lines.extend([
        "",
        f"🎵 Каталогта — {r.catalog} ән (+{r.added})",
        f"Қолданушылар қосқан әндер — {r.uploads}",
    ])
    if r.recommendations or r.wave_week or r.wave_cohort:
        lines += ["", "<b>Жеке ұсыныстар</b>",
                  f"Ұсыныстарды ашқан — {r.recommendations} адам · радио — {r.radio}",
                  f"Жазылым мүмкіндіктерін қолданған — {r.bonuses}",
                  f"Ұсынылған әнді сұрату — {r.wave_requests} рет"]
        if r.recommendations:
            lines.append(f"Ән сақтағандар — {r.wave_savers} "
                         f"({100 * r.wave_savers / r.recommendations:.0f}%)")
        lines.append(f"Аптадағы адам саны — {r.wave_week} ({_trend(r.wave_week, r.wave_prev)})")
        if r.wave_cohort:
            lines.append(f"7 күннен кейін оралғандар — {r.wave_returned}/{r.wave_cohort}")
    return "\n".join(lines)
