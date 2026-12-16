"""Загрузка MP3 на Mac и передача в QazaqMusic через Telegram API. Python 3.9+."""

import argparse
import asyncio
import csv
import fcntl
import getpass
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / ".music"


def init():
    HOME.mkdir(mode=0o700, exist_ok=True)
    for name, template in [
        ("config.json", '{"hosts":[]}\n'),
        ("sources.csv", "file,url,rights\n"),
    ]:
        if not (HOME / name).exists():
            (HOME / name).write_text(template, encoding="utf-8")


BOT = "qazaqcinema_bot"


def credentials():
    path = HOME / "telegram.json"
    if not path.exists():
        raise ValueError("Сначала запустите scripts/TelegramLogin.command на Mac")
    return json.loads(path.read_text())


async def connect(login=False):
    from telethon import TelegramClient

    if login:
        api_id = int((await asyncio.to_thread(input, "Telegram api_id: ")).strip())
        api_hash = getpass.getpass("Telegram api_hash (скрыт): ").strip()
        if api_id <= 0 or not re.fullmatch("[a-fA-F0-9]{32}", api_hash):
            raise ValueError("Проверьте api_id и api_hash")
        auth = {"api_id": api_id, "api_hash": api_hash}
    else:
        auth = credentials()
    client = TelegramClient(str(HOME / "upload"), **auth, device_model="QazaqMusic Mac")
    try:
        await client.connect()
        if login:
            await client.start(
                phone=lambda: getpass.getpass("Номер Telegram с кодом страны: "),
                code_callback=lambda: getpass.getpass("Код из Telegram: "),
                password=lambda: getpass.getpass("Пароль двухэтапной проверки: "),
            )
        if not await client.is_user_authorized() or (await client.get_me()).bot:
            raise ValueError("Нужен вход пользователя Telegram")
        bot = await client.get_entity(BOT)
        if not bot.bot or bot.username.lower() != BOT:
            raise ValueError("Не удалось подтвердить получателя")
        if login:
            (HOME / "telegram.json").write_text(json.dumps(auth))
        return client, bot
    except BaseException:
        await client.disconnect()
        raise


async def music_archive(client, bot):
    config = json.loads((HOME / "config.json").read_text())
    channel_id = config.get("archive_channel_id")
    if not isinstance(channel_id, int) or not str(channel_id).startswith("-100"):
        raise ValueError("Укажите archive_channel_id музыкального канала в .music/config.json")
    channel = await client.get_entity(channel_id)
    if (not getattr(channel, "broadcast", False) or channel.username
            or int(f"-100{channel.id}") != channel_id
            or not (channel.creator or getattr(channel.admin_rights, "post_messages", False))):
        raise ValueError("Нужен приватный музыкальный канал с правом публикации")
    rights = await client.get_permissions(channel, bot)
    if not rights.is_admin or not rights.edit_messages:
        raise ValueError("Боту нужно право редактировать публикации в архиве")
    return channel


async def wait_for_confirmation(client, channel, message):
    while True:
        await asyncio.sleep(3)
        current = await client.get_messages(channel, ids=message.id)
        if not current or not current.audio or current.audio.id != message.audio.id:
            raise ValueError("Публикация архива изменилась")
        caption = current.raw_text or ""
        status = caption.split("\n")[-1]
        if re.fullmatch(r"#u[0-9]+ #qzok", status):
            return
        if status.startswith("#qzerror"):
            raise ValueError(f"Ошибка импорта в архиве, пост {message.id} ({status})")


async def send_audio(client, bot, path, track, seconds):
    from telethon.tl.types import DocumentAttributeAudio, DocumentAttributeFilename

    channel = await music_archive(client, bot)
    artist, title = track
    message = await client.send_file(
        channel, str(path), silent=True, caption="#qzimport", parse_mode=None,
        mime_type="audio/mpeg", attributes=[
            DocumentAttributeAudio(duration=seconds, performer=artist, title=title),
            DocumentAttributeFilename("qazaqmusic-import.mp3"),
        ],
    )
    logger.info("Пост архива %s, ожидаю подтверждение каталога", message.id)
    await asyncio.wait_for(wait_for_confirmation(client, channel, message), 90)
    return message.id


def validate(path):
    if path.is_symlink() or not 0 < path.stat().st_size <= 50_000_000:
        raise ValueError("Недопустимый файл")
    info = subprocess.check_output(["afinfo", str(path)], text=True, timeout=20)
    duration = re.search(r"estimated duration:\s*([\d.]+)", info)
    if not duration or float(duration[1]) < 10 or "MPG3" not in info:
        raise ValueError("Требуется MP3 длительностью от 10 секунд")
    return int(float(duration[1]))


def download(url, dest):
    temp = dest.with_suffix(f".{os.getpid()}.part.mp3")
    try:
        with temp.open("xb") as output:
            status = subprocess.run(
                ["curl", "-q", "--fail", "--silent", "--proto", "=https",
                 "--max-time", "180", "--max-filesize", "50000000", "--retry", "2",
                 "--output", "-", "--url", url], stdout=output,
            )
        if status.returncode:
            raise ValueError(f"Ошибка скачивания ({status.returncode})")
        validate(temp)
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "login", "check", "download", "publish"])
    parser.add_argument("--limit", type=int, default=1)
    args = parser.parse_args()
    init()
    config = json.loads((HOME / "config.json").read_text())
    with (ROOT / "content/kz1000.csv").open(encoding="utf-8-sig") as stream:
        tracks = {r["file"]: [r["performer"], r["title"]] for r in csv.DictReader(stream)}
    with (HOME / "sources.csv").open(encoding="utf-8-sig") as stream:
        sources = list(csv.DictReader(stream))
    if not 1 <= args.limit <= len(tracks):
        parser.error("Некорректный лимит")
    seen = set()
    for row in sources:
        name = row["file"]
        url = urlsplit(row["url"])
        if (name not in tracks or name in seen
                or url.scheme != "https" or url.hostname not in config["hosts"]
                or url.username is not None or url.port not in (None, 443)):
            raise ValueError(f"Проверьте строку {len(seen) + 2} в sources.csv")
        seen.add(name)
    logger.info("Каталог %s, ссылок %s, бот @%s", len(tracks), len(sources), BOT)
    if args.action == "status":
        logger.info("Сессия на диске: %s", (HOME / "telegram.json").exists())
        return
    with (HOME / "music.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(run(args, tracks, sources))


async def telegram_download(client, url, dest):
    match = re.fullmatch(r"/([a-zA-Z0-9_]{5,32})/([1-9][0-9]*)", urlsplit(url).path)
    if not match:
        raise ValueError("Ожидается прямая ссылка на пост https://t.me/канал/номер")
    channel = await client.get_entity(match[1])
    if not getattr(channel, "broadcast", False) or getattr(channel, "noforwards", False):
        raise ValueError("Нужен публичный канал без защиты от копирования")
    post = await client.get_messages(channel, ids=int(match[2]))
    if (not post or post.noforwards or not post.audio or post.audio.mime_type != "audio/mpeg"
            or not 0 < post.audio.size <= 50_000_000):
        raise ValueError("Нет доступного MP3 в этом посте")
    await download_post(client, post, dest)


async def download_post(client, post, dest, *, expected_duration=None):
    temp = dest.with_suffix(f".{os.getpid()}.part.mp3")
    try:
        with temp.open("xb") as output:
            await client.download_media(post, file=output)
        if temp.stat().st_size != post.audio.size:
            raise ValueError("Неполная загрузка")
        seconds = validate(temp)
        if expected_duration is not None and abs(seconds - expected_duration) > 3:
            raise ValueError("Длительность MP3 не соответствует посту")
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


async def run(args, tracks, sources):
    client = None
    try:
        if args.action != "download" or any(
            urlsplit(row["url"]).hostname == "t.me" for row in sources
        ):
            client, bot = await connect(args.action == "login")
            if args.action in ("login", "check"):
                if args.action == "check":
                    channel = await music_archive(client, bot)
                    logger.info("Музыкальный архив %s доступен", channel.title)
                logger.info("Telegram подключён, найден @%s", BOT)
                return
        if not sources:
            raise ValueError("Список источников пуст")
        count = 0
        for row in sources:
            name = row["file"]
            key = hashlib.sha256(json.dumps([row, tracks[name]]).encode()).hexdigest()
            dest = HOME / (key + ".mp3")
            marker = HOME / (key + ".sent")
            pending = HOME / (key + ".pending")
            if marker.exists() or (args.action == "download" and dest.exists()):
                continue
            if pending.exists():
                raise ValueError(f"{name}: проверьте предыдущую отправку и {pending.name}")
            if not dest.exists():
                if urlsplit(row["url"]).hostname == "t.me":
                    await telegram_download(client, row["url"], dest)
                else:
                    await asyncio.to_thread(download, row["url"], dest)
            seconds = validate(dest)
            if args.action == "publish":
                if count:
                    await asyncio.sleep(4)
                pending.write_text(name)
                message_id = await send_audio(client, bot, dest, tracks[name], seconds)
                pending.write_text(str(message_id))
                pending.replace(marker)
            logger.info("%s %s", name, args.action)
            count += 1
            if count >= args.limit:
                break
    finally:
        if client is not None:
            await client.disconnect()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"Ошибка {type(exc).__name__}. Проверьте вход и посты музыкального архива.")
