"""Расширенный поиск по публичным музыкальным каналам и импорт через архив."""

import argparse
import asyncio
import fcntl
import json
import logging
import os
import re
import subprocess
import time
from collections import Counter

from app.domain.music.discovery import alternate_query, clean_label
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
            and not getattr(channel, "restricted", False)
            and not channel.noforwards and not channel.scam and not channel.fake)


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False))
    temp.replace(path)


def extra_queries(tracks):
    artists = Counter(artist for (artist, title), _ in tracks.values()
                      if not ci.state((artist, title)).with_suffix(".sent").exists())
    return list(dict.fromkeys([
        "The Neighbourhood", "RaiM әндері", "Arctic Monkeys", "Төреғали Төреәлі",
        "Скриптонит", "Ғазизхан Шекербек", "Мұңлы әндер", "Қазақша әндер жинағы",
        "казахские хиты", "Qazaqsha ander", "KZ Top Chart", "Ескі әндер",
        "қазақша хиттер", "музыка Алматы", "қазақ эстрадасы", "той хиттері",
        "indie rock music", "Billboard hot 100", "Spotify top 50", "English songs",
        "зарубежная музыка", "хиты Европы", "топ 100 песен", "песни тик ток",
        "русские хиты", "русская музыка", "рэп новинки", "поп музыка",
        *(name for name, count in artists.most_common(35) if count >= 2 and len(name) >= 4),
    ]))


async def discover(client, queries=QUERIES):
    from telethon.errors import FloodWaitError, RPCError
    from telethon.tl.functions.contacts import SearchRequest

    channels = json.loads(CHANNELS.read_text()) if CHANNELS.exists() else {}
    for query in queries:
        try:
            result = await client(SearchRequest(q=query, limit=25))
        except FloodWaitError:
            raise
        except RPCError as exc:
            LOG.warning("Пропуск поиска %s (%s)", query, type(exc).__name__)
            continue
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


async def scan(client, bot, tracks, depth, *, recheck=False):
    from scripts.chart_match import build_index, match
    from telethon.errors import FloodWaitError, RPCError
    from telethon.tl.types import InputMessagesFilterMusic, PeerChannel

    index = build_index(tracks)
    channels = json.loads(CHANNELS.read_text())
    by_name = {v.lower(): int(k) for k, v in channels.items()}
    pool = dict.fromkeys([s.lower() for s in SEEDS] + list(by_name))
    # Старые курсоры относятся к прежнему сопоставлению. Сначала новые каналы,
    # затем повторная сверка старых. Маркеры подтверждения общие для обоих проходов.
    old = music.HOME / "deep-progress.json"
    if old.exists():
        previous = json.loads(old.read_text())
        pool = sorted(pool, key=lambda name: name in previous)
    progress = music.HOME / ("deep-recheck-v3.json" if recheck else "deep-progress-v2.json")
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
                try:
                    ch = await client.get_entity(peer)
                except ValueError:
                    LOG.warning("Недоступен @%s", username)
                    continue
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


async def targeted(client, bot, tracks):
    """Отдельный запрос к общему поиску для каждого оставшегося трека."""
    from scripts.chart_match import build_index, match
    from telethon.errors import FloodWaitError, RPCError
    from telethon.tl.functions.messages import SearchGlobalRequest
    from telethon.tl.types import InputMessagesFilterMusic, InputPeerEmpty

    index = build_index(tracks)
    path = music.HOME / "deep-targeted.json"
    checked = json.loads(path.read_text()) if path.exists() else {}
    for name, (track, _) in tracks.items():
        state = ci.state(track)
        if state.name in checked or state.with_suffix(".sent").exists():
            continue
        query = " ".join(track)
        try:
            result = await client(SearchGlobalRequest(
                q=query, filter=InputMessagesFilterMusic(), broadcasts_only=True,
                min_date=None, max_date=None, offset_rate=0, offset_peer=InputPeerEmpty(),
                offset_id=0, limit=40,
            ))
            peers = {ch.id: ch for ch in result.chats if public(ch)}
            for post in result.messages:
                ch = peers.get(getattr(post.peer_id, "channel_id", None))
                if ch and match(post, index) == name:
                    await publish(client, bot, ch, post, name, tracks, index)
                    if state.with_suffix(".sent").exists():
                        break
            checked[state.name] = True
            save(path, checked)
        except FloodWaitError:
            raise
        except RPCError as exc:
            if list(music.HOME.glob("chart-*.pending")):
                raise
            LOG.warning("Общий поиск %s (%s)", name, type(exc).__name__)
        await asyncio.sleep(4)


def discovery_terms(track):
    artist, title = track
    lead = re.split(r"(?i)\s+(?:&|feat\.?|ft\.?)\s+|,\s+", artist, maxsplit=1)[0].strip()
    song = re.split(r"(?i)\s+[\[(]?(?:feat|ft)\.?\s+", clean_label(title), maxsplit=1)[0]
    return lead, song


async def hunt(client, bot, tracks):
    """Ищем песни по отдельности в каналах артиста и общем поиске."""
    from scripts.chart_match import build_index, match
    from telethon.errors import FloodWaitError, RPCError
    from telethon.tl.functions.contacts import SearchRequest
    from telethon.tl.functions.messages import SearchGlobalRequest
    from telethon.tl.types import InputMessagesFilterMusic, InputPeerEmpty

    index = build_index(tracks)
    path = music.HOME / "deep-hunt.json"
    checked = json.loads(path.read_text()) if path.exists() else {}
    pending = [
        (name, track) for name, (track, _) in tracks.items()
        if not ci.state(track).with_suffix(".sent").exists() and ci.state(track).name not in checked
    ]
    leads = Counter(discovery_terms(track)[0] for _, track in pending)
    pending.sort(key=lambda item: -leads[discovery_terms(item[1])[0]])
    LOG.info("Поиск по артистам: %d треков", len(pending))
    channels = {}
    seen = set()
    scanned = set()

    async def accept(ch, post):
        if not ch or not post.audio or post.audio.id in seen:
            return
        name = match(post, index)
        if name and not ci.state(tracks[name][0]).with_suffix(".sent").exists():
            await publish(client, bot, ch, post, name, tracks, index)
            seen.add(post.audio.id)

    for pos, (name, track) in enumerate(pending, 1):
        state = ci.state(track)
        sent = state.with_suffix(".sent")
        if sent.exists():
            continue
        artist, song = discovery_terms(track)
        LOG.info("Поиск %d/%d · %s · %s — %s", pos, len(pending), name, artist, song)
        try:
            # Глобальный запрос без автора находит посты с иным написанием имени.
            if len(song) >= 3:
                result = await client(SearchGlobalRequest(
                    q=song, filter=InputMessagesFilterMusic(), broadcasts_only=True,
                    min_date=None, max_date=None, offset_rate=0, offset_peer=InputPeerEmpty(),
                    offset_id=0, limit=60,
                ))
                peers = {ch.id: ch for ch in result.chats if public(ch)}
                for post in result.messages:
                    await accept(peers.get(getattr(post.peer_id, "channel_id", None)), post)
                await asyncio.sleep(2)
            if sent.exists():
                continue

            if artist not in channels:
                found = {}
                for phrase in dict.fromkeys((artist, alternate_query(artist) or artist + " music")):
                    if len(phrase) < 3:
                        continue
                    result = await client(SearchRequest(q=phrase, limit=15))
                    ids = {getattr(peer, "channel_id", None) for peer in result.results}
                    for ch in result.chats:
                        if ch.id in ids and public(ch):
                            found[ch.id] = ch
                    await asyncio.sleep(2)
                    if len(found) >= 5:
                        break
                channels[artist] = list(found.values())[:6]

            term = max(re.findall(r"[^\W_]+", song), key=len, default=song)
            for ch in channels[artist]:
                # Первая выборка без текстового фильтра ловит транслитерацию и
                # сразу закрывает несколько песен того же артиста.
                key = (artist, ch.id)
                queries = [term] if key in scanned else ["", term]
                for text in queries:
                    async for post in client.iter_messages(
                        ch, limit=30 if text else 100, search=text,
                        filter=InputMessagesFilterMusic(),
                    ):
                        await accept(ch, post)
                    scanned.add(key)
                    await asyncio.sleep(1.5)
                    if sent.exists():
                        break
                if sent.exists():
                    break
            checked[state.name] = True
            save(path, checked)
        except FloodWaitError:
            raise
        except RPCError as exc:
            if list(music.HOME.glob("chart-*.pending")):
                raise
            LOG.warning("Поиск %s отложен (%s)", name, type(exc).__name__)


async def run(args):
    tracks = ci.catalog()
    ci.init(tracks)
    client, bot = await music.connect()
    try:
        if args.expand:
            await discover(client, extra_queries(tracks))
        elif args.refresh or not CHANNELS.exists():
            await discover(client)
        if args.publish:
            if args.hunt:
                await music.music_archive(client, bot)
                await hunt(client, bot, tracks)
            await scan(client, bot, tracks, args.depth, recheck=args.recheck)
            if args.targeted:
                await targeted(client, bot, tracks)
    finally:
        await client.disconnect()


def resume(args):
    from telethon.errors import FloodWaitError

    for pause in (15, 30, 60, 120, 300, None):
        if list(music.HOME.glob("chart-*.pending")):
            raise RuntimeError("Сначала проверьте неподтверждённую отправку")
        try:
            asyncio.run(run(args))
            return
        except (ConnectionError, asyncio.TimeoutError, FloodWaitError) as exc:  # noqa: UP041
            if pause is None or list(music.HOME.glob("chart-*.pending")):
                raise
            delay = max(pause, getattr(exc, "seconds", 0))
            LOG.warning("%s, повтор через %d с", type(exc).__name__, delay)
            time.sleep(delay)


if __name__ == "__main__":
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depth", type=int, default=5000)
    parser.add_argument("--recheck", action="store_true")
    parser.add_argument("--hunt", action="store_true")
    parser.add_argument("--targeted", action="store_true")
    parser.add_argument("--expand", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.depth <= 30000:
        parser.error("Глубина от 1 до 30000")
    music.init()
    with (music.HOME / "music.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        resume(args)
