"""Поиск в открытых аудиокаталогах по исполнителям с локальным кэшем."""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import subprocess
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from scripts import music

LOG = logging.getLogger(__name__)
CACHE = music.HOME / "discovery"
LOCK = threading.Lock()
PAUSE = threading.Event()
NEXT = 0.0


def get_json(url):
    result = subprocess.run(
        ["curl", "-q", "-fsS", "--proto", "=https", "--max-time", "35",
         "--max-filesize", "3000000", "--write-out", "%{http_code}", "--url", url],
        capture_output=True,
    )
    if result.stdout[-3:] == b"429":
        PAUSE.set()
        raise ValueError("Лимит API")
    if result.returncode or result.stdout[-3:] != b"200":
        raise ValueError("Ошибка HTTP")
    return json.loads(result.stdout[:-3])


def cached_page(artist, page):
    global NEXT
    args = urlencode({
        "creator": artist, "source": "jamendo,wikimedia_audio",
        "page_size": 20, "page": page,
    })
    path = CACHE / (hashlib.sha256(args.encode()).hexdigest() + ".json")
    if path.exists() and time.time() - path.stat().st_mtime < 7 * 86400:
        return json.loads(path.read_text())
    with LOCK:
        if PAUSE.is_set():
            raise ValueError("Лимит API")
        time.sleep(max(0.0, NEXT - time.monotonic()))
        NEXT = time.monotonic() + 0.7
    data = get_json("https://api.openverse.org/v1/audio/?" + args)
    if not isinstance(data.get("results"), list):
        raise ValueError("Неверный ответ")
    temp = path.with_suffix(".part")
    temp.write_text(json.dumps(data, ensure_ascii=False))
    temp.replace(path)
    return data


def search_artist(artist):
    hits = []
    try:
        for page in range(1, 4):
            result = cached_page(artist, page)
            hits.extend(result["results"])
            if page >= result["page_count"] or not any(
                str(t.get("creator")).casefold() == artist.casefold()
                for t in result["results"]
            ):
                return artist, hits, True
    except (OSError, ValueError, KeyError, TypeError):
        return artist, hits, False
    return artist, hits, False


def search(tracks):
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    artists = list(dict.fromkeys(track[0] for track, _ in tracks.values()))
    LOG.info("Поиск Openverse для %d исполнителей", len(artists))
    with ThreadPoolExecutor(max_workers=12) as pool:
        for i, item in enumerate(pool.map(search_artist, artists), 1):
            if i % 25 == 0 or i == len(artists):
                LOG.info("Проверено %d из %d", i, len(artists))
            yield item


def identity(text):
    value = html.unescape(text).casefold().replace("ё", "е")
    return " ".join(unicodedata.normalize("NFKC", value).split())


def eligible(track, row):
    """Сверка записи и источника. Ссылки на превью не проходят."""
    if any(not isinstance(row.get(k), str) for k in (
        "creator", "title", "url", "foreign_landing_url"
    )):
        return False
    title = re.sub(r"(?i)\.mp3$", "", row["title"])
    if (identity(row["creator"]), identity(title)) != tuple(identity(x) for x in track):
        return False
    if not isinstance(row.get("duration"), (int, float)) or row["duration"] < 10000:
        return False
    source, url, page = row.get("source"), row["url"], row["foreign_landing_url"]
    if source == "jamendo":
        match = re.fullmatch(
            r"https://prod-\d+\.storage\.jamendo\.com/\?trackid=(\d+)&format=mp32?", url
        )
        return bool(match and page.rstrip("/") == "https://www.jamendo.com/track/" + match[1])
    return bool(
        source == "wikimedia_audio" and row.get("filetype") == "mp3"
        and page.startswith("https://commons.wikimedia.org/")
        and re.fullmatch(r"https://upload\.wikimedia\.org/wikipedia/commons/\w/\w\w/[^/?#]+\.mp3",
                         url, re.I)
    )


def discover(tracks):
    found, failed, ambiguous = {}, set(), set()
    by_artist = {}
    for name, (track, _) in tracks.items():
        by_artist.setdefault(track[0], []).append(name)
    for artist, results, complete in search(tracks):
        for name in by_artist[artist]:
            if not complete:
                failed.add(name)
                continue
            hits = {r["url"]: r for r in results if eligible(tracks[name][0], r)}
            if len(hits) == 1:
                found[name] = next(iter(hits.values()))
            elif hits:
                ambiguous.add(name)
    return found, failed, ambiguous


def get_recording(row, dest):
    """MP3 из каталога со сверкой длительности и атрибуцией внутри файла."""
    part = dest.with_suffix(".download.mp3")
    try:
        music.download(row["url"], part)
        credit(row, part)
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)


def credit(row, part):
    from mutagen.id3 import COMM, ID3, TXXX, ID3NoHeaderError

    seconds = music.validate(part)
    if abs(seconds - row["duration"] / 1000) > 3:
        raise ValueError("Длительность не соответствует полной записи")
    try:
        tags = ID3(part)
    except ID3NoHeaderError:
        tags = ID3()
    for key, metadata in (("TPE1", "creator"), ("TIT2", "title")):
        if tags.get(key) and identity(str(tags[key])) != identity(row[metadata]):
            raise ValueError("ID3 не соответствует источнику")
    license_url = row.get('license_url') or ''
    text = (
        f"{row['creator']} — {row['title']}\n{row['foreign_landing_url']}\n"
        f"{row.get('attribution') or ''}\n{license_url}\n"
        "Audio unchanged. Attribution added to ID3."
    )
    tags.add(COMM(encoding=3, lang="eng", desc="Attribution", text=text))
    if license_url:
        tags.add(TXXX(encoding=3, desc="LICENSE", text=license_url))
    tags.save(part)
    music.validate(part)
