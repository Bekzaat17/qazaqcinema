"""Публичные чарты Казахстана. Только текстовые метаданные, по одному запросу."""

import logging
import re
from datetime import date
from html.parser import HTMLParser

from aiohttp import ClientError, ClientSession, ClientTimeout

from app.domain.music.rankings import FEEDS, Feed, Rankings
from app.domain.music.track import track_key

_LOG = logging.getLogger(__name__)
_MAX_BYTES = 512 * 1024


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self.cells: list[str] = []
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.cells = []
        elif tag == "td":
            self.cell = []

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self.cell is not None:
            self.cells.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and len(self.cells) >= 3 and self.cells[0].isdigit():
            self.rows.append(self.cells)


def parse_chart(feed: Feed, html: str, today: date) -> list[str]:
    if f"<title>{feed.title}</title>" not in html:
        raise ValueError("unexpected chart")
    if feed.max_age:
        stamp = re.search(r'pagetitle">[^|]*?(\d{4}[-/]\d\d[-/]\d\d)', html)
        if not stamp:
            raise ValueError("missing date")
        published = date.fromisoformat(stamp[1].replace("/", "-"))
        if not 0 <= (today - published).days <= feed.max_age:
            raise ValueError("stale chart")
    table = _Table()
    table.feed(html)
    table.close()
    if len(table.rows) != feed.length:
        raise ValueError("incomplete chart")
    keys = []
    for position, row in enumerate(table.rows, 1):
        if int(row[0]) != position:
            raise ValueError("broken positions")
        artist, _, title = row[2].partition(" - ")
        if not artist.strip() or not title.strip() or len(row[2]) > 500:
            raise ValueError("invalid label")
        keys.append(track_key(artist, title))
    if len(set(keys)) < .9 * feed.length:
        raise ValueError("too many duplicates")
    return list(dict.fromkeys(keys))


class KworbCharts:
    async def fetch(self, today: date) -> Rankings:
        result: Rankings = {}
        async with ClientSession(timeout=ClientTimeout(total=6)) as client:
            for feed in FEEDS:
                if feed.key == "youtube_kz" and today.weekday() != 4:
                    continue
                try:
                    async with client.get(
                        f"https://kworb.net/{feed.path}.html", allow_redirects=False,
                    ) as response:
                        response.raise_for_status()
                        body = bytearray()
                        async for chunk in response.content.iter_chunked(16384):
                            if len(body) + len(chunk) > _MAX_BYTES:
                                raise ValueError("chart too large")
                            body.extend(chunk)
                        result[feed.key] = parse_chart(feed, body.decode(), today)
                except (ClientError, TimeoutError, ValueError) as exc:
                    _LOG.warning("Пропуск %s (%s)", feed.key, exc)
        return result
