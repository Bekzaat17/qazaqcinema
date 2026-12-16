"""Расширенный поиск по публичным музыкальным каналам и импорт через архив."""

import argparse
import asyncio
import fcntl
import json
import logging
import os
import subprocess

from scripts import chart_import as ci
from scripts import music

LOG = logging.getLogger(__name__)
QUERIES = (
    "Қазақша әндер", "казахские песни", "Kazakh music", "Қазақша хит", "Qazaq music",
    "жаңа әндер", "қазақша музыка", "Казахская музыка", "той әндері", "хиты Казахстана",
    "қазақша рэп", "казахский рэп", "музыка Казахстан", "қазақ әндері", "KZ music",
    "хиты Shazam", "новинки музыки", "русский рэп", "зарубежные хиты", "топ музыка",
    "Қайрат Нұртас", "Sadraddin", "Miyagi", "Jah Khalib", "RaiM music", "Xcho",
    "Kalifarniya", "Адилет Жаугашар", "HammAli", "The Weeknd music", "Қаракесек",
)
SEEDS = ("KarakesekRap", "ANDERQM", "music909mu", "music_kazakh", "kazakhhhhhh011",
         "qazaqmusic", "QazaQ_MUSICS", "qazaqalliancemusic", "qazaq_pop", "kazakh_toymusic")
CHANNELS = music.HOME / "chart-channels.json"


def public(channel):
    return (getattr(channel, "broadcast", False) and channel.username
            and not channel.noforwards and not channel.scam and not channel.fake)


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False))
    temp.replace(path)


async def discover(client):
    from telethon.tl.functions.contacts import SearchRequest

    channels = {}
    for query in QUERIES:
        result = await client(SearchRequest(q=query, limit=20))
        ids = {p.channel_id for p in result.results if hasattr(p, "channel_id")}
        for ch in result.chats:
            if ch.id in ids and public(ch):
                channels[str(ch.id)] = ch.username
        save(CHANNELS, channels)
        LOG.info("%s · всего каналов %d", query, len(channels))
        await asyncio.sleep(2)


async def publish(client, bot, channel, post, name, tracks, index):
    from scripts.chart_match import match

    track, keys = tracks[name]
    state = ci.state(track)
    if state.with_suffix(".sent").exists() or state.with_suffix(".pending").exists():
        return
    current = await client.get_messages(channel, ids=post.id)
    if not current or match(current, index) != name or current.audio.id != post.audio.id:
        LOG.warning("%s пост изменился", name)
        return
    dest = ci.WORK / "MP3" / name
    LOG.info("%s @%s/%s · %s", name, channel.username, post.id, ci.labels(keys))
    try:
        await music.download_post(client, current, dest, expected_duration=current.file.duration)
    except (ValueError, subprocess.SubprocessError) as exc:
        LOG.warning("Пропуск %s (%s)", name, type(exc).__name__)
        ci.report(name, "download_error")
        return
    await ci.process([(name, track, keys, dest, None)], True, client, bot)
    await asyncio.sleep(4)


async def scan(client, bot, tracks, depth):
    from scripts.chart_match import build_index, match
    from telethon.errors import FloodWaitError, RPCError
    from telethon.tl.types import InputMessagesFilterMusic, PeerChannel

    index = build_index(tracks)
    channels = json.loads(CHANNELS.read_text())
    by_name = {v.lower(): int(k) for k, v in channels.items()}
    pool = dict.fromkeys([s.lower() for s in SEEDS] + list(by_name))
    progress = music.HOME / "deep-progress.json"
    cursors = json.loads(progress.read_text()) if progress.exists() else {}
    LOG.info("Каналов %d, глубина %d", len(pool), depth)
    await music.music_archive(client, bot)
    # Сначала просматриваем первую тысячу во всех каналах, затем более старые записи.
    for stop in sorted({min(1000, depth), depth}):
        for username in pool:
            count, offset = cursors.get(username, [0, 0])
            if count >= stop or offset is None:
                continue
            try:
                peer = PeerChannel(by_name[username]) if username in by_name else username
                ch = await client.get_entity(peer)
                if not public(ch) or ch.username.lower() != username:
                    continue
                LOG.info("@%s · с %d по %d", username, count + 1, stop)
                async for post in client.iter_messages(
                    ch, offset_id=offset, limit=stop-count, wait_time=1.5,
                    filter=InputMessagesFilterMusic(),
                ):
                    name = match(post, index)
                    if name:
                        await publish(client, bot, ch, post, name, tracks, index)
                    count += 1
                    cursors[username] = [count, post.id]
                    if name or count % 100 == 0:
                        save(progress, cursors)
                if count < stop:
                    cursors[username] = [count, None]
                save(progress, cursors)
            except FloodWaitError:
                raise
            except RPCError as exc:
                if list(music.HOME.glob("chart-*.pending")):
                    raise
                LOG.warning("Пропуск @%s (%s)", username, type(exc).__name__)
            await asyncio.sleep(2)


async def run(args):
    tracks = ci.catalog()
    ci.init(tracks)
    client, bot = await music.connect()
    try:
        if args.refresh or not CHANNELS.exists():
            await discover(client)
        if args.publish:
            await scan(client, bot, tracks, args.depth)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depth", type=int, default=5000)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.depth <= 10000:
        parser.error("Глубина от 1 до 10000")
    music.init()
    with (music.HOME / "music.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(run(args))
