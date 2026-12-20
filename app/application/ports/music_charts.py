from datetime import date
from typing import Protocol

from app.domain.music.rankings import Rankings


class ChartSource(Protocol):
    async def fetch(self, today: date) -> Rankings: ...
