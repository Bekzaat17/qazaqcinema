"""Ссылки на страницы прослушивания. Превью сервисов не используются как аудиофайлы."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from scripts.music_discovery import CACHE

LOG = logging.getLogger(__name__)
APPLE = "https://rss.marketingtools.apple.com/api/v2/kz/music/most-played/100/songs.json"
LOCK = threading.Lock()
PAUSE = threading.Event()
NEXT = 0.0


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return "".join(c for c in text if c.isalnum())


def matches(track, candidate):
    artist, title = track
    other, other_title = candidate[:2]
    return normalize(artist) == normalize(other) and normalize(title) == normalize(other_title)


def primary_match(track, candidate):
    """Отдельная пометка, если у сервиса другой список приглашённых артистов."""
    artist, title = track
    primary = re.split(r" & |, | feat\. ", artist, flags=re.I)[0]
    clean = re.sub(r"\s*\(feat\. [^)]+\)$", "", title, flags=re.I)
    return matches((primary, clean), candidate)


def fetch(url):
    proc = subprocess.run(
        ["curl", "-q", "-fsS", "--proto", "=https", "--max-time", "18",
         "--max-filesize", "2500000", "--write-out", "%{http_code}", "--url", url],
        capture_output=True,
    )
    if proc.stdout[-3:] == b"429":
        PAUSE.set()
    if proc.returncode or proc.stdout[-3:] != b"200":
        raise ValueError("Недоступен каталог")
    return json.loads(proc.stdout[:-3])


def apple():
    cache = CACHE / "apple-chart.json"
    if not cache.exists() or time.time() - cache.stat().st_mtime > 86400:
        try:
            data = fetch(APPLE)
            if data.get("feed", {}).get("results"):
                cache.write_text(json.dumps(data, ensure_ascii=False))
        except (ValueError, OSError):
            LOG.warning("Apple Music не ответил, проверяю локальный снимок")
    data = json.loads(cache.read_text())
    return {
        (normalize(t["artistName"]), normalize(t["name"])): t["url"]
        for t in data["feed"]["results"]
        if t["url"].startswith("https://music.apple.com/kz/")
    }


def deezer(term):
    global NEXT
    path = CACHE / ("dz-" + hashlib.sha256(term.encode()).hexdigest() + ".json")
    if path.exists() and time.time() - path.stat().st_mtime < 30 * 86400:
        return json.loads(path.read_text())
    with LOCK:
        if PAUSE.is_set():
            return []
        time.sleep(max(0, NEXT - time.monotonic()))
        NEXT = time.monotonic() + 0.52
    try:
        data = fetch("https://api.deezer.com/search?" + urlencode({"q": term, "limit": 100}))
        if data.get("error", {}).get("code") == 4:
            PAUSE.set()
        results = [
            [r["artist"]["name"], r["title"], r["link"], r["title"]]
            for r in data["data"] if r.get("type") == "track"
            and re.fullmatch(r"https://www.deezer.com/track/[0-9]+", r["link"])
        ]
        temp = path.with_suffix(".part")
        temp.write_text(json.dumps(results, ensure_ascii=False))
        temp.replace(path)
        return results
    except (ValueError, OSError, KeyError, TypeError):
        LOG.warning("Нет ответа Deezer для %s", term)
        return []


def lookup(tracks, *, refine=False):
    CACHE.mkdir(exist_ok=True, parents=True)
    try:
        links = apple()
    except (ValueError, OSError, KeyError, TypeError):
        links = {}
    common = Counter(re.split(r" & |, ", t[0])[0] for t, _ in tracks.values())
    more = itunes([a for a, _ in common.most_common(65)])
    links = {**more, **links}
    out, possible = {}, {}
    queries = {}
    for name, (track, _) in tracks.items():
        key = tuple(normalize(v) for v in track)
        if key in links:
            out[name] = links[key]
        else:
            term = re.split(r" & |, ", track[0])[0]
            queries.setdefault(term, []).append(name)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for _step in range(1 + int(refine)):
            for i, (term, hits) in enumerate(zip(queries, pool.map(deezer, queries)), 1):  # noqa: B905
                for name in queries[term]:
                    for hit in hits:
                        if matches(tracks[name][0], hit):
                            out[name] = hit[2]
                            break
                        if primary_match(tracks[name][0], hit):
                            possible.setdefault(name, hit[2])
                if i % 50 == 0:
                    LOG.info("Страницы песен: %d, запросов %d/%d", len(out), i, len(queries))
            queries = {}
            for name, (t, _) in tracks.items():
                if name not in out:
                    queries.setdefault(f"{t[0]} {t[1]}", []).append(name)
    return out, {n: link for n, link in possible.items() if n not in out}


def itunes(artists):
    """Дополнение по артистам из казахстанского магазина Apple."""
    result = {}
    for artist in artists:
        cache = CACHE / ("itunes-" + hashlib.sha256(artist.encode()).hexdigest() + ".json")
        if cache.exists() and time.time() - cache.stat().st_mtime < 30 * 86400:
            rows = json.loads(cache.read_text())
        elif not PAUSE.is_set():
            args = urlencode({"term": artist, "entity": "song", "country": "kz", "limit": 200})
            try:
                data = fetch("https://itunes.apple.com/search?" + args)
                rows = [
                    (r["artistName"], r["trackName"], r["trackViewUrl"])
                    for r in data["results"] if r.get("kind") == "song"
                    and r.get("trackViewUrl", "").startswith("https://music.apple.com/kz/")
                ]
                cache.write_text(json.dumps(rows, ensure_ascii=False))
            except (ValueError, OSError, KeyError, TypeError):
                continue
            finally:
                time.sleep(3.2)
        else:
            break
        for singer, song, link in rows:
            result[(normalize(singer), normalize(song))] = link
    return result
