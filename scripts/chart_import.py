"""Mac: python -m scripts.chart_import. Сверка и публикация по казахстанским чартам."""

from __future__ import annotations

import argparse
import asyncio
import csv
import fcntl
import hashlib
import logging
import os
import re
import subprocess
import sys
import time
from collections import Counter
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from app.domain.music.discovery import AUDIO_MIMES
from app.domain.music.mix_data import CHART_SOURCES, MIX_DATA
from app.domain.music.search import fold
from scripts import chart_recovery, music

log = logging.getLogger(__name__)
WORK = music.ROOT / "MusicImport"
PLAYLISTS = {s: t for _, s, t, _ in CHART_SOURCES}
PLAYLISTS.update({s: t for s, t, _, _ in MIX_DATA})


def catalog():
    origins = {f"https://kworb.net/{path}.html": slug for path, slug, _, _ in CHART_SOURCES}
    tags = {}
    for slug, _, _, songs in MIX_DATA:
        for song in songs:
            tags.setdefault(fold(song), []).append(slug)
    tracks = {}
    with (music.ROOT / "content/kz1000.csv").open(encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            track = (row["performer"], row["title"])
            keys = [origins[row["source"]], *tags.get(fold(" ".join(track)), [])]
            tracks[row["file"]] = (track, keys)
    return tracks


def labels(keys):
    return " · ".join(PLAYLISTS[key] for key in keys)


def init(tracks):
    music.init()
    WORK.mkdir(exist_ok=True, mode=0o700)
    (WORK / "MP3").mkdir(exist_ok=True, mode=0o700)
    path = WORK / "tracks.csv"
    if not path.exists():
        with path.open("x", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["file", "performer", "title", "playlists", "url", "rights"])
            for name, (track, keys) in tracks.items():
                writer.writerow([name, *track, labels(keys), "", ""])


def title_index(tracks):
    return {(fold(a), fold(t)): name for name, ((a, t), _) in tracks.items()}


def read_sources(tracks, path):
    sources = {}
    index = title_index(tracks)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        delimiter = ";" if ";" in stream.readline() else ","
        stream.seek(0)
        reader = csv.DictReader(stream, delimiter=delimiter)
        fields = set(reader.fieldnames or [])
        if "url" not in fields or (
            "file" not in fields and not {"performer", "title"} <= fields
        ):
            raise ValueError("Нужны url и либо file, либо performer и title")
        for row in reader:
            name = (row.get("file") or "").strip()
            if not name and {"performer", "title"} <= fields:
                name = index.get((fold(row["performer"] or ""), fold(row["title"] or "")))
                if not name:
                    continue
            link = (row["url"] or "").strip()
            if not link:
                continue
            url = urlsplit(link)
            if (name not in tracks or name in sources
                    or url.scheme != "https" or not url.hostname or url.username is not None
                    or url.port not in (None, 443) or None in row):
                raise ValueError(f"Проверьте файл и ссылку в строке {reader.line_num}")
            for i, field in enumerate(("performer", "title")):
                if field in row and fold(row[field] or "") != fold(tracks[name][0][i]):
                    raise ValueError(f"Строка {reader.line_num}: не совпадает {field}")
            sources[name] = link
    return sources


def match_post(post, index):
    if (not post.audio or post.noforwards or post.audio.mime_type not in AUDIO_MIMES
            or not 0 < post.audio.size <= 50_000_000 or (post.file.duration or 0) < 10):
        return None
    performer, title = post.file.performer, post.file.title
    if not performer or not title:
        return None
    return index.get((fold(performer), fold(title)))


async def scan(client, channel, tracks, depth):
    from telethon.tl.types import InputMessagesFilterMusic

    channel = channel.strip().removeprefix("https://t.me/").lstrip("@").rstrip("/")
    if not re.fullmatch(r"[a-zA-Z0-9_]{5,32}", channel):
        raise ValueError("Введите @имя публичного канала")
    entity = await client.get_entity(channel)
    if not getattr(entity, "broadcast", False) or getattr(entity, "noforwards", False):
        raise ValueError("Канал закрыт для копирования или не является музыкальным каналом")
    index = title_index(tracks)
    found = {}
    async for post in client.iter_messages(entity, limit=depth, filter=InputMessagesFilterMusic()):
        name = match_post(post, index)
        if name:
            found.setdefault(name, f"https://t.me/{channel}/{post.id}")
    return found


def state(track):
    key = hashlib.sha256(fold(" ".join(track)).encode()).hexdigest()
    return music.HOME / ("chart-" + key)


def queue(tracks, sources, playlist, limit, action, *, only_matches=False):
    jobs = []
    for name, (track, keys) in tracks.items():
        if only_matches and name not in sources:
            continue
        if playlist and playlist not in keys:
            continue
        marker = state(track)
        if marker.with_suffix(".pending").exists():
            log.warning(
                "%s: проверьте предыдущую отправку, %s", name, marker.with_suffix(".pending")
            )
            continue
        if marker.with_suffix(".sent").exists():
            continue
        dest = WORK / "MP3" / name
        url = sources.get(name)
        if dest.is_file():
            if action == "download":
                continue
            url = None
        elif not url:
            continue
        jobs.append((name, track, keys, dest, url))
        if len(jobs) >= limit:
            break
    return jobs


def preview(jobs):
    path = WORK / "preview.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["file", "performer", "title", "playlists", "source"])
        for name, track, keys, _, url in jobs:
            writer.writerow([name, *track, labels(keys), urlsplit(url).hostname if url else "Mac"])
    for name, track, keys, _, _ in jobs[:8]:
        log.info("%s   %s — %s   [%s]", name, *track, labels(keys))
    log.info("В очереди %d. Полный список в %s", len(jobs), path)
    counts = Counter(k for _, _, keys, _, _ in jobs for k in keys)
    for key, n in counts.items():
        log.info("  %s · %d", PLAYLISTS[key], n)


def report(name, status):
    with (WORK / "history.csv").open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([time.strftime("%Y-%m-%d %H:%M:%S"), name, status])


def finish(pending, message_id):
    sent = pending.with_suffix(".sent")
    tmp = sent.with_suffix(".tmp")
    tmp.write_text(str(message_id))
    tmp.replace(sent)
    pending.unlink()


async def recover(client, bot, tracks, *, only=None):
    paths = set(music.HOME.glob("chart-*.pending"))
    if not paths:
        return
    channel = await music.music_archive(client, bot)
    for name, (track, _) in tracks.items():
        if only and name != only:
            continue
        pending = state(track).with_suffix(".pending")
        if pending not in paths:
            continue
        if pending.with_suffix(".sent").exists():
            pending.unlink(missing_ok=True)
            continue
        try:
            result = await chart_recovery.resolve(
                client, channel, pending, name, track, tracks, state, WORK,
            )
        except (KeyError, TypeError, ValueError, OSError, asyncio.TimeoutError) as exc:  # noqa: UP041
            log.warning("%s сверка отложена (%s)", name, type(exc).__name__)
            continue
        if result:
            message_id, status = result
            finish(pending, message_id)
            report(name, status)
            log.info("%s %s · архив %s", name, status, message_id)
        else:
            log.warning("%s пока без подтверждения, пропускаю без повторной отправки", name)


async def process(jobs, publish, client, bot):
    done = errors = 0
    for name, track, _, dest, url in jobs:
        marker = state(track)
        pending = marker.with_suffix(".pending")
        if publish and (pending.exists() or marker.with_suffix(".sent").exists()):
            continue
        try:
            if url and urlsplit(url).hostname == "t.me":
                await music.telegram_download(client, url, dest)
            elif url:
                await asyncio.to_thread(music.download, url, dest)
            seconds = music.validate(dest)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            log.warning("%s пропущен (%s)", name, exc)
            report(name, "download_error")
            errors += 1
            continue
        status = "downloaded"
        if publish:
            if done:
                await asyncio.sleep(4)
            with pending.open("x") as f:
                f.write(name)
            try:
                message_id = await music.send_audio(
                    client, bot, dest, track, seconds,
                    on_sent=partial(chart_recovery.remember, pending, name, dest.parent.name),
                )
            except (asyncio.TimeoutError, music.UnconfirmedPostError):  # noqa: UP041
                report(name, "check_archive")
                await recover(client, bot, catalog(), only=name)
                if pending.exists():
                    errors += 1
                else:
                    done += 1
                continue
            except BaseException:
                report(name, "check_archive")
                log.error("%s без подтверждения. Сверьте канал архива перед повтором.", name)
                raise
            finish(pending, message_id)
            status = "confirmed"
        done += 1
        report(name, status)
        log.info("%s %s — %s", status, *track)
    log.info("Готово %d, ошибок %d", done, errors)
    return int(bool(errors))


def menu(args):
    log.info("\nQazaqMusic  /  Казахстан\n1. Предпросмотр\n2. Скачать на Mac\n"
             "3. Скачать и отправить в Telegram\n4. Создать таблицу и выйти")
    choice = input("Действие [1]: ").strip() or "1"
    if choice not in ("1", "2", "3", "4"):
        raise ValueError("Выберите действие от 1 до 4")
    args.action = {"1": "preview", "2": "download", "3": "publish", "4": "template"}[choice]
    if args.action == "template":
        return
    log.info("Используйте только файлы с разрешением на раздачу в Telegram.")
    args.channel = input("Канал с разрешёнными MP3 (@имя) или Enter для tracks.csv: ").strip()
    for i, title in enumerate(PLAYLISTS.values(), 1):
        log.info("%2d. %s", i, title)
    number = int(input("Номер плейлиста [0 = все]: ").strip() or "0")
    if not 0 <= number <= len(PLAYLISTS):
        raise ValueError("Неверный номер")
    args.playlist = list(PLAYLISTS)[number - 1] if number else None
    args.limit = int(input("Размер партии [20]: ").strip() or "20")


async def batch(args, tracks):
    client = bot = None
    try:
        if args.channel:
            client, bot = await music.connect()
            sources = await scan(client, args.channel, tracks, args.depth)
        else:
            sources = read_sources(tracks, args.csv or WORK / "tracks.csv")
        publish = args.action == "publish"
        if publish and any(music.HOME.glob("chart-*.pending")):
            if client is None:
                client, bot = await music.connect()
            await recover(client, bot, tracks)
        jobs = queue(
            tracks, sources, args.playlist, args.limit, args.action,
            only_matches=bool(args.channel or args.csv),
        )
        preview(jobs)
        hosts = sorted({urlsplit(job[4]).hostname for job in jobs if job[4]})
        if hosts:
            log.info("Источники: %s", ", ".join(hosts))
        if not jobs:
            log.info("Нет новых совпадений. Проверьте источники, папку MP3 и историю.")
            return 0
        if args.action == "preview":
            return 0
        if not args.yes:
            verb = "Опубликовать в музыкальном архиве" if publish else "Скачать на Mac"
            answer = await asyncio.to_thread(input, f"{verb} {len(jobs)} треков? [да/нет] ")
            if answer.strip().casefold() not in {"да", "yes"}:
                return 0
        if client is None and (publish or any(
            url and urlsplit(url).hostname == "t.me" for _, _, _, _, url in jobs
        )):
            client, bot = await music.connect()
        return await process(jobs, publish, client, bot)
    finally:
        if client is not None:
            await client.disconnect()


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["menu", "template", "preview", "download", "publish"])
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--depth", type=int, default=1000)
    parser.add_argument("--playlist", choices=list(PLAYLISTS))
    parser.add_argument("--channel")
    parser.add_argument("--rights", help=argparse.SUPPRESS)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    tracks = catalog()
    init(tracks)
    if args.action == "menu":
        menu(args)
    if args.action == "template":
        log.info("Таблица для 1000 треков: %s", WORK / "tracks.csv")
        return 0
    if not 1 <= args.limit <= len(tracks) or not 1 <= args.depth <= 10000:
        parser.error("Проверьте размер партии (1–1000) и глубину поиска (1–10000)")
    with (music.HOME / "music.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return asyncio.run(batch(args, tracks))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("Остановлено")
    except BlockingIOError:
        sys.exit("Импорт уже запущен")
    except (ValueError, OSError, csv.Error) as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"Ошибка {type(exc).__name__}. Проверьте настройки и журнал импорта.")
