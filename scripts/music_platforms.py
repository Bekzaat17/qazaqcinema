"""Поиск аудиопубликаций Telegram и официальных страниц видео по списку чартов."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import logging
import os
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.domain.music.discovery import AUDIO_MIMES
from scripts import chart_import as ci
from scripts import music
from scripts import music_discovery as discovery
from scripts.music_links import normalize

LOG = logging.getLogger(__name__)
QUERIES = ("Қазақша әндер", "Қазақстан музыка", "Qazaq Music", "Kazakh music", "CC music")
PER_CHANNEL = 400
MAX_CHANNELS = 20


def audio_key(artist, title):
    def clean(value):
        value = re.sub(r"(?i)\s*(?:/\s*)?@[a-z0-9_]{4,}$", "", value.strip())
        value = re.sub(r"(?i)\s*[\[(](?:www\.)?[\w.-]+\.(?:kz|net|ru|com)[\])]$", "", value)
        return normalize(value)
    return clean(artist), clean(title)


def post_track(post):
    if (not post.audio or post.noforwards or post.audio.mime_type not in AUDIO_MIMES
            or not 0 < post.audio.size <= 50_000_000 or (post.file.duration or 0) < 10):
        return None
    artist = post.file.performer
    title = post.file.title
    if not artist or not title:
        parts = re.split(r"\s+[-–—]\s+", (post.file.name or "")[:-4], maxsplit=1)
        if len(parts) != 2:
            return None
        artist, title = parts
    return audio_key(artist, title)


def original_post(channel, post, track):
    if (post.fwd_from or not channel.verified
            or normalize(channel.title) != normalize(track[0])
            or not post.file.performer or not post.file.title
            or audio_key(post.file.performer, post.file.title) != audio_key(*track)):
        return None
    link = f"https://t.me/{channel.username}/{post.id}"
    return {
        "source": "telegram", "url": link, "foreign_landing_url": link,
        "creator": track[0], "title": track[1],
        "duration": post.file.duration * 1000,
        "document_id": post.audio.id, "channel_id": channel.id,
    }


async def telegram(tracks):
    from telethon.errors import FloodWaitError, RPCError
    from telethon.tl.functions.contacts import SearchRequest
    from telethon.tl.types import InputMessagesFilterMusic

    index = {}
    for name, (track, _) in tracks.items():
        key = audio_key(*track)
        index[key] = None if key in index else name
    counts = {}
    found = {}
    channels = {}
    checked = 0
    client, _ = await music.connect()
    try:
        client.flood_sleep_threshold = 0
        for query in QUERIES:
            result = await client(SearchRequest(q=query, limit=20))
            public = {peer.channel_id for peer in result.results if hasattr(peer, "channel_id")}
            for ch in result.chats:
                if (ch.id in public and getattr(ch, "broadcast", False) and ch.username
                        and not getattr(ch, "noforwards", False)):
                    channels[ch.id] = ch
            await asyncio.sleep(1)
        for ch in list(channels.values())[:MAX_CHANNELS]:
            try:
                async for post in client.iter_messages(
                    ch, limit=PER_CHANNEL, filter=InputMessagesFilterMusic(), wait_time=1,
                ):
                    checked += 1
                    name = index.get(post_track(post))
                    if name:
                        counts[name] = counts.get(name, 0) + 1
                        item = original_post(ch, post, tracks[name][0])
                        if item:
                            found.setdefault(name, []).append(item)
                LOG.info("Telegram @%s · постов %d · песен %d", ch.username, checked, len(counts))
            except FloodWaitError:
                raise
            except RPCError as exc:
                LOG.warning("Канал @%s пропущен (%s)", ch.username, type(exc).__name__)
            await asyncio.sleep(1)
    except FloodWaitError as exc:
        LOG.warning("Telegram ограничил поиск на %d сек. Сканирование остановлено.", exc.seconds)
    finally:
        await client.disconnect()
    LOG.info("Telegram: постов %d, совпадений %d, подошло %d", checked, len(counts), len(found))
    return counts, found


async def fetch_post(client, row, dest):
    """Перед скачиванием повторно сверяем пост, его автора и вложение."""
    channel = await client.get_entity(row["channel_id"])
    if not getattr(channel, "broadcast", False) or channel.noforwards:
        raise ValueError("Недоступный канал")
    post = await client.get_messages(channel, ids=int(row["url"].rsplit("/", 1)[1]))
    if (not post or not post_track(post)
            or original_post(channel, post, (row["creator"], row["title"])) != row):
        raise ValueError("Публикация изменилась")
    part = dest.with_suffix(".part.mp3")
    try:
        with part.open("xb") as output:
            await client.download_media(post, file=output)
        if part.stat().st_size != post.audio.size:
            raise ValueError("Неполный файл")
        discovery.credit(row, part)
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)


def video_search(provider, token, track):
    """Только публичные метаданные роликов, без извлечения звука из стримов."""
    query = " ".join(track)
    if provider == "youtube":
        params = urlencode({
            "part": "snippet", "type": "video", "maxResults": 5, "q": query, "regionCode": "KZ",
        })
        request = Request("https://www.googleapis.com/youtube/v3/search?" + params,
                          headers={"X-Goog-Api-Key": token})
    else:
        data = urlencode({
            "q": query, "count": 5, "adult": 0, "access_token": token, "v": "5.199",
        })
        request = Request("https://api.vk.com/method/video.search", data=data.encode())
    with urlopen(request, timeout=15) as response:
        data = json.loads(response.read(1000000))
    if "error" in data:
        raise ValueError("Провайдер не разрешил поиск")
    candidates = data["items"] if provider == "youtube" else data["response"]["items"]
    artist, title = audio_key(*track)
    for hit in candidates:
        if provider == "youtube":
            name = hit["snippet"]["title"]
            owner = hit["snippet"]["channelTitle"]
            video = hit["id"]["videoId"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video):
                continue
            page = "https://www.youtube.com/watch?v=" + video
        else:
            name, owner = hit["title"], ""
            page = f"https://vk.com/video{int(hit['owner_id'])}_{int(hit['id'])}"
        if (artist and title and title in normalize(name)
                and artist in normalize(name + " " + owner)):
            return page
    return ""


def videos(provider, tracks):
    variable = "YOUTUBE_API_KEY" if provider == "youtube" else "VK_ACCESS_TOKEN"
    path = discovery.CACHE / f"{provider}-videos.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    now = time.time()
    cache = {k: v for k, v in cache.items() if now - v[0] < 28 * 86400}
    token = os.environ.get(variable)
    if not token:
        LOG.info("Поиск %s выключен: не задан %s", provider, variable)
    budget = max(0, 90 - sum(now - v[0] < 86400 for v in cache.values()))
    matches = {}
    for name, (track, _) in tracks.items():
        key = hashlib.sha256(json.dumps(track).encode()).hexdigest()
        if key not in cache and token and budget:
            try:
                link = video_search(provider, token, track)
                cache[key] = [time.time(), link]
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps(cache))
                temp.replace(path)
                budget -= 1
                time.sleep(1)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                LOG.warning("Поиск %s приостановлен (%s)", provider, type(exc).__name__)
                token = None
        if key in cache and cache[key][1]:
            matches[name] = cache[key][1]
    return matches


def platforms(tracks):
    discovery.CACHE.mkdir(exist_ok=True, parents=True)
    path = discovery.CACHE / "tg-audio-v2.json"
    counts, posts = {}, {}
    if path.exists() and time.time() - path.stat().st_mtime < 6 * 3600:
        counts, posts = json.loads(path.read_text())
        LOG.info("Telegram: %d совпадений из кэша", len(counts))
    elif (music.HOME / "telegram.json").exists():
        try:
            counts, posts = asyncio.run(telegram(tracks))
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps([counts, posts]))
            temp.replace(path)
        except Exception as exc:
            LOG.warning("Ошибка поиска Telegram (%s)", type(exc).__name__)
    youtube = videos("youtube", tracks)
    vk = videos("vk", tracks)
    with (ci.WORK / "platforms.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["file", "performer", "title", "telegram_matches",
                         "telegram_candidates", "youtube_video", "vk_video"])
        for name, (track, _) in tracks.items():
            writer.writerow([name, *track, counts.get(name, 0), len(posts.get(name, [])),
                             youtube.get(name, ""), vk.get(name, "")])
    return posts
