"""Одна тихая публикация за такт. Старый файл остаётся доступен до проверки нового."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, Message

from app.config.settings import AppConfig
from app.domain.music.track import UNKNOWN_PERFORMER, UNTITLED, Track
from app.infrastructure.db.repositories.audio_tags import TagQueue
from app.infrastructure.telegram.audio_tags import filename

LOG = logging.getLogger(__name__)
MAX_SIZE = 20 * 1024 * 1024


async def _rewrite(path: Path, artist: str, title: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.infrastructure.telegram.audio_tags", str(path), artist, title,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(12):
            if await proc.wait():
                raise ValueError("Invalid audio or resource limit")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


class TagWorker:
    def __init__(self, queue: TagQueue, bot: Bot, config: AppConfig) -> None:
        self.queue = queue
        self.bot = bot
        self.archive = config.bot.music_channel_id

    async def run(self) -> None:
        if not self.archive:
            return
        job = await self.queue.claim()
        if job is None:
            return
        track = job.track
        try:
            async with asyncio.timeout(150):
                post, size = (
                    await self._activate(track, job.staged) if job.staged
                    else await self._upload(track)
                )
                audio = post.audio
                if (
                    post.chat.id != self.archive or not audio or audio.file_size != size
                    or (audio.performer, audio.title) != (track.performer, track.title)
                    or abs(audio.duration - track.duration_sec) > 1
                ):
                    raise ValueError("Unexpected archive response")
                if await self.queue.finish(
                    job, post.message_id, audio.file_id, audio.file_unique_id,
                    size, audio.mime_type,
                ):
                    LOG.info("Теги трека %s обновлены", track.id)
        except Exception as exc:
            LOG.warning(
                "Теги трека %s, попытка %d: %s", track.id, job.attempt, type(exc).__name__,
            )

    async def _activate(self, track: Track, staged: dict[str, object]) -> tuple[Message, int]:
        # Привязка проверенной на Mac копии к конкретному архиву и исходной записи.
        label = f"{track.performer} — {track.title}"
        binding = (
            f"{self.archive}:{track.id}:{track.archive_message_id}:"
            f"{track.performer}:{track.title}:{track.duration_sec}"
        )
        post, size = staged["post"], staged["size"]
        if (hashlib.sha256(binding.encode()).hexdigest() != staged["key"]
                or not isinstance(post, int) or not isinstance(size, int)):
            raise ValueError("Archive mismatch")
        try:
            result = await self.bot.edit_message_caption(
                chat_id=self.archive, message_id=post, caption=label, parse_mode=None,
            )
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.lower():
                raise
            # Telegram уже изменил подпись, но до фиксации file_id процесс прервался.
            result = await self.bot.edit_message_caption(
                chat_id=self.archive, message_id=post, caption=label + "\n#qztags", parse_mode=None,
            )
        if isinstance(result, bool) or result.message_id != post:
            raise ValueError("Missing archive post")
        return result, size

    async def _upload(self, track: Track) -> tuple[Message, int]:
        if (track.performer == UNKNOWN_PERFORMER or track.title == UNTITLED
                or not track.file_size or not 0 < track.file_size <= MAX_SIZE):
            raise ValueError("Missing tags or unsupported size")
        source = await self.bot.get_file(track.telegram_file_id)
        if not source.file_path or source.file_size != track.file_size:
            raise ValueError("File mismatch")
        suffix = ".m4a" if track.mime_type in {"audio/mp4", "audio/x-m4a", "audio/m4a"} else ".mp3"
        with TemporaryDirectory(prefix="qztags-") as folder:
            path = Path(folder) / ("song" + suffix)
            await self.bot.download_file(source.file_path, destination=path, timeout=60)
            if path.stat().st_size != track.file_size:
                raise ValueError("Incomplete download")
            await _rewrite(path, track.performer, track.title)
            size = path.stat().st_size
            post = await self.bot.send_audio(
                self.archive,
                FSInputFile(path, filename=filename(track.performer, track.title, suffix)),
                performer=track.performer, title=track.title, duration=track.duration_sec,
                caption=f"{track.performer} — {track.title}", parse_mode=None,
                disable_notification=True, request_timeout=70,
            )
            return post, size
