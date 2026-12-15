"""Приём одного файла через stdin в контейнере бота. Запускается по SSH."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from aiogram import Bot
from aiogram.enums import ChatType

from app.application.ports.repositories import UserRepository
from app.config.settings import AppConfig
from app.infrastructure.di.providers import build_container
from app.tools.import_music import publish, read_manifest


def receive(stream: BinaryIO, manifest: Path, folder: Path) -> tuple[Path, str, str]:
    header = json.loads(stream.readline(1024))
    rows = {path.name: (path, artist, title)
            for path, artist, title in read_manifest(manifest, folder)}
    path, artist, title = rows[header["file"]]
    if [artist, title] != header["track"]:
        raise ValueError("Версии каталога на компьютере и сервере различаются")
    size = header["size"]
    if not isinstance(size, int) or not 0 < size <= 50_000_000:
        raise ValueError("Неверный размер файла")
    digest = hashlib.sha256()
    with path.open("xb") as output:
        while size:
            block = stream.read(min(size, 262144))
            if not block:
                raise ValueError("Передача прервана")
            digest.update(block)
            output.write(block)
            size -= len(block)
    if digest.hexdigest() != header["sha256"]:
        raise ValueError("Ошибка контрольной суммы")
    return path, artist, title


async def check() -> int:
    container = build_container()
    bot: Bot | None = None
    try:
        config = (await container.get(AppConfig)).bot
        admin = config.music_import_user_id
        if not admin or admin not in config.admin_user_ids or not config.music_channel_id:
            raise ValueError("Проверьте BOT_MUSIC_IMPORT_USER_ID, BOT_ADMIN_USER_IDS и архив")
        async with container() as scope:
            users = await scope.get(UserRepository)
            if await users.get(admin) is None:
                raise ValueError("Администратор не зарегистрирован")
        bot = await container.get(Bot)
        chat = await bot.get_chat(config.music_channel_id)
        member = await bot.get_chat_member(chat.id, bot.id)
        if chat.type != ChatType.CHANNEL or chat.username or not (
            getattr(member, "can_post_messages", False)
            and getattr(member, "can_delete_messages", False)
        ):
            raise ValueError("Нужен приватный канал с правами публикации и удаления")
        return admin
    finally:
        if bot is not None:
            await bot.session.close()
        await container.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    admin = asyncio.run(check())
    if args.apply:
        with TemporaryDirectory() as folder:
            row = receive(sys.stdin.buffer, Path("content/kz1000.csv"), Path(folder))
            sys.exit(asyncio.run(publish([row], admin)))


if __name__ == "__main__":
    main()
