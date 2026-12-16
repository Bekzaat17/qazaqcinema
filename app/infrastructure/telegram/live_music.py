"""Один клиент на процесс API. В Telegram уходит только текст поискового запроса."""
import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from pydantic import BaseModel

from app.domain.music.search import fold
from app.domain.music.track import AudioUpload, track_key, track_name

SESSION = Path("/var/lib/qzsearch/session.json")
LOG = logging.getLogger(__name__)
FALLBACK = ("ANDERQM", "KarakesekRap", "music909mu")


class Source(BaseModel):
    channel: str
    channel_id: int
    post_id: int
    performer: str
    title: str
    duration_sec: int
    size: int

    @property
    def key(self) -> str:
        return track_key(self.performer, self.title)


def candidate(ch: Any, msg: Any, query: str) -> Source | None:
    if not (
        ch and getattr(ch, "broadcast", False) and ch.username
        and not (ch.noforwards or ch.scam or ch.fake or ch.restricted)
        and getattr(msg.peer_id, "channel_id", None) == ch.id
        and msg.audio and not msg.noforwards and not msg.fwd_from
        and msg.audio.mime_type == "audio/mpeg" and 0 < msg.audio.size <= 50_000_000
        and 10 <= (msg.file.duration or 0) <= 3600
        and msg.file.title and msg.file.performer
    ):
        return None
    name = track_name(AudioUpload("", "", msg.file.duration, msg.file.title, msg.file.performer))
    row = Source(
        channel=ch.username, channel_id=-(10**12 + ch.id), post_id=msg.id,
        performer=name.performer, title=name.title, duration_sec=msg.file.duration,
        size=msg.audio.size,
    )
    if not all(word in row.key for word in fold(query).split()):
        return None
    return row


class LiveSearch:
    def __init__(self) -> None:
        self.client: Any = None
        self.lock = asyncio.Lock()
        self.retry_at = 0.0

    async def close(self) -> None:
        if self.client:
            await self.client.disconnect()
            self.client = None

    async def connect(self) -> None:
        from telethon import TelegramClient
        from telethon.sessions import StringSession

        if self.client is None:
            auth = json.loads(await asyncio.to_thread(SESSION.read_text))
            self.client = TelegramClient(
                StringSession(auth["session"]), auth["api_id"], auth["api_hash"],
                receive_updates=False, flood_sleep_threshold=0, request_retries=0,
                connection_retries=1, device_model="QazaqMusic Search",
            )
        if not self.client.is_connected():
            await self.client.connect()

    async def search(self, query: str) -> list[Source] | None:
        if self.lock.locked() or time.monotonic() < self.retry_at:
            return None
        if not await asyncio.to_thread(SESSION.is_file):
            return None
        from telethon.errors import FloodWaitError

        async with self.lock:
            try:
                async with asyncio.timeout(9):
                    await self.connect()
                    return await self.find(query)
            except FloodWaitError as exc:
                self.retry_at = time.monotonic() + exc.seconds
                LOG.warning("Telegram приостановил поиск на %d с", exc.seconds)
            except Exception as exc:
                LOG.warning("Поиск музыки недоступен (%s)", type(exc).__name__)
                self.retry_at = time.monotonic() + 5
            return None

    async def find(self, query: str) -> list[Source]:
        from telethon.errors import FloodWaitError, RPCError
        from telethon.tl.functions.contacts import SearchRequest
        from telethon.tl.functions.messages import SearchGlobalRequest
        from telethon.tl.types import InputMessagesFilterMusic, InputPeerEmpty

        hits: dict[str, Source] = {}
        try:
            result = await self.client(SearchGlobalRequest(
                q=query, filter=InputMessagesFilterMusic(), broadcasts_only=True,
                min_date=None, max_date=None, offset_rate=0, offset_peer=InputPeerEmpty(),
                offset_id=0, limit=45,
            ))
            peers = {ch.id: ch for ch in result.chats}
            for msg in result.messages:
                ch = peers.get(getattr(msg.peer_id, "channel_id", None))
                if row := candidate(ch, msg, query):
                    hits.setdefault(row.key, row)
        except FloodWaitError:
            raise
        except RPCError:
            LOG.info("Общий поиск недоступен, пробуем публичные каналы")
        if not hits:
            channels: list[Any] = []
            term = max(query.split(), key=len)
            try:
                result = await self.client(SearchRequest(q=term, limit=10))
                ids = {getattr(peer, "channel_id", None) for peer in result.results}
                channels = [
                    c for c in result.chats if c.id in ids and getattr(c, "broadcast", False)
                    and c.username and not (c.noforwards or c.scam or c.fake or c.restricted)
                ][:2]
            except FloodWaitError:
                raise
            except RPCError:
                LOG.info("Поиск каналов недоступен")
            for peer in [*channels, *FALLBACK]:
                try:
                    ch = await self.client.get_entity(peer) if isinstance(peer, str) else peer
                    if not getattr(ch, "broadcast", False) or not ch.username or ch.noforwards:
                        continue
                    async for msg in self.client.iter_messages(
                        ch, limit=30, search=term, filter=InputMessagesFilterMusic(),
                    ):
                        if row := candidate(ch, msg, query):
                            hits.setdefault(row.key, row)
                except FloodWaitError:
                    raise
                except (RPCError, ValueError):
                    continue
                if hits:
                    break
        return list(hits.values())[:8]


live = LiveSearch()


async def discard_copy(bot: Bot, archive: int, post_id: int) -> None:
    try:
        await bot.delete_message(archive, post_id)
    except TelegramAPIError:
        LOG.warning("Не удалось снять лишнюю копию %s", post_id)


async def import_post(bot: Bot, archive: int, row: Source) -> tuple[AudioUpload, int] | None:
    if not archive or archive == row.channel_id:
        return None
    handle = "@" + row.channel
    chat = await bot.get_chat(handle)
    if chat.id != row.channel_id or chat.type != "channel" or chat.has_protected_content:
        return None
    post = await bot.forward_message(
        chat_id=archive, from_chat_id=handle, message_id=row.post_id, disable_notification=True,
    )
    audio = post.audio
    if (audio and audio.mime_type == "audio/mpeg" and not post.has_protected_content
            and audio.file_size == row.size and audio.duration == row.duration_sec):
        upload = AudioUpload(
            audio.file_id, audio.file_unique_id, audio.duration, audio.title, audio.performer,
            audio.file_name, audio.file_size, audio.mime_type,
        )
        name = track_name(upload)
        if (name.performer, name.title) == (row.performer, row.title):
            return upload, post.message_id
    await discard_copy(bot, archive, post.message_id)
    return None
