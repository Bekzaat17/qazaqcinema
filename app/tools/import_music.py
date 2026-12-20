"""Пакетный импорт из CSV и локальной папки. Без --apply только проверка."""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import FSInputFile, Message

from app.application.ports.repositories import UserRepository
from app.application.services.music_catalog_service import IngestOutcome, MusicCatalogService
from app.config.settings import AppConfig
from app.domain.music.track import AudioUpload, track_key
from app.infrastructure.di.providers import build_container

logger = logging.getLogger(__name__)


def read_manifest(manifest: Path, folder: Path) -> Iterator[tuple[Path, str, str]]:
    seen: set[str] = set()
    files: set[Path] = set()
    with manifest.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if not {"file", "performer", "title"}.issubset(reader.fieldnames or []):
            raise ValueError("Нужны поля file, performer, title")
        for row in reader:
            path = folder / (row["file"] or "")
            artist = (row["performer"] or "").strip()
            title = (row["title"] or "").strip()
            key = track_key(artist, title)
            if (
                path.parent != folder or path.is_symlink() or path.name != row["file"]
                or path.suffix.lower() not in {".mp3", ".m4a"}
                or not artist or not title or max(len(artist), len(title)) > 128
                or not key or key in seen or path in files or None in row
            ):
                raise ValueError(f"Строка {reader.line_num}: ошибка данных или повтор")
            seen.add(key)
            files.add(path)
            yield path, artist, title


async def send(bot: Bot, channel: int, path: Path, artist: str, title: str) -> Message:
    for attempt in range(3):
        try:
            return await bot.send_audio(
                channel, FSInputFile(path), performer=artist, title=title,
                disable_notification=True, request_timeout=180,
            )
        except TelegramRetryAfter as exc:
            if attempt == 2:
                raise
            await asyncio.sleep(exc.retry_after + 1)
    raise RuntimeError("Не удалось загрузить аудио")


async def publish(
    rows: list[tuple[Path, str, str]], admin: int,
) -> int:
    container = build_container()
    bot: Bot | None = None
    failures = 0
    try:
        config = await container.get(AppConfig)
        channel = config.bot.music_channel_id
        if admin not in config.bot.admin_user_ids or not channel:
            raise ValueError("Проверьте BOT_ADMIN_USER_IDS и BOT_MUSIC_CHANNEL_ID")
        async with container() as scope:
            users = await scope.get(UserRepository)
            if await users.get(admin) is None:
                raise ValueError("Администратор не зарегистрирован в боте")
        bot = await container.get(Bot)
        for path, artist, title in rows:
            try:
                async with container() as scope:
                    service = await scope.get(MusicCatalogService)
                    message = await send(bot, channel, path, artist, title)
                    audio = message.audio
                    if audio is None:
                        raise ValueError("Telegram не распознал аудио")
                    upload = AudioUpload(
                        audio.file_id, audio.file_unique_id, audio.duration,
                        title=title, performer=artist, file_name=path.name,
                        needs_retag=(audio.title, audio.performer) != (title, artist),
                        file_size=audio.file_size, mime_type=audio.mime_type,
                    )
                    result = await service.ingest(
                        upload, admin, datetime.now(UTC), archive_id=message.message_id,
                    )
                    logger.info("%s %s", path.name, result.outcome.value)
                    if result.outcome in (IngestOutcome.HIDDEN, IngestOutcome.NOT_MUSIC):
                        failures += 1
                    if result.outcome != IngestOutcome.ADDED:
                        await bot.delete_message(channel, message.message_id)
            except Exception as exc:
                failures += 1
                logger.error("%s error %s", path.name, type(exc).__name__)
            await asyncio.sleep(3.1)
        return int(bool(failures))
    finally:
        if bot:
            await bot.session.close()
        await container.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--admin", type=int)
    args = parser.parse_args()
    try:
        rows = list(read_manifest(args.manifest, args.folder.resolve()))
        if not rows:
            parser.error("Пустой список")
        invalid = [
            path.name for path, _, _ in rows
            if not path.is_file() or not 0 < path.stat().st_size <= 50_000_000
        ]
        if invalid:
            parser.error(f"Нет файла или неверный размер ({len(invalid)}): {invalid[:10]}")
        logger.info("Проверены имена и размеры файлов: %s", len(rows))
        if args.apply:
            if not args.admin:
                parser.error("Укажите --admin TELEGRAM_ID")
            sys.exit(asyncio.run(publish(rows, args.admin)))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
