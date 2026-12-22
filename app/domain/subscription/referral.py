"""Приведи друга: ссылка, кто кого привёл и когда награждать.

Ссылка — `t.me/<бот>?start=ref-<telegram_id>`. Метка `ref` попадает в журнал как
источник (`domain/analytics/source`), поэтому приходы по приглашениям видны в отчётах
без отдельной таблицы.

Награда — сутки доступа обоим, но не за переход, а за первый настоящий просмотр
приглашённого: видео ушло в личку живого аккаунта с открытым чатом. Так фермой пустых
аккаунтов дни не накрутить. У пригласившего потолок наград — дальше приглашать можно,
но дни приходят только новичку.
"""

from __future__ import annotations

import re
from datetime import timedelta

PREFIX = "ref"
REWARD = timedelta(days=1)
REFERRER_CAP = 30

_PAYLOAD = re.compile(rf"^{PREFIX}-(\d{{1,20}})$")


def referral_payload(telegram_id: int) -> str:
    return f"{PREFIX}-{telegram_id}"


def referral_url(bot_username: str, telegram_id: int) -> str:
    return f"https://t.me/{bot_username}?start={referral_payload(telegram_id)}"


def referrer_from(payload: str | None, invitee: int) -> int | None:
    """Кто пригласил, из payload `/start`; себя пригласить нельзя."""
    match = _PAYLOAD.match(payload or "")
    if match is None:
        return None
    referrer = int(match.group(1))
    return None if referrer == invitee else referrer
