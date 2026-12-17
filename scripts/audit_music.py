"""Mac: read-only comparison of Mini App labels with Telegram music archive metadata."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlsplit

from scripts import music

ORIGIN = "https://qazaqcinema.kz"


def key(label, duration):
    label = re.sub(r"@\w{3,}|\(mp3\.pm\)", "", label.casefold())
    # Same repeated-letter normalization as the catalog's Latin search keys.
    label = re.sub(r"([a-z])\1+", r"\1", label)
    return re.sub(r"[\W_]+", "", label), duration


def compare(rows, posts):
    """A match is metadata evidence only. Never infer a file from duration or position."""
    index = defaultdict(set)
    for mid, (artist, title, duration, caption) in posts.items():
        label = f"{artist} {title}" if artist and title else caption
        if label and duration:
            index[key(label, duration)].add(mid)
    counts = Counter()
    review = []
    unused = set(posts)
    for row in rows:
        label = f"{row['performer']} — {row['title']}"
        duration = row["duration_sec"]
        hits = index[key(label, duration)]
        unused.difference_update(hits)
        status = "missing" if not hits else "ambiguous" if len(hits) > 1 else "matched"
        counts[status] += 1
        if status != "matched":
            review.append(dict(id=row["id"], label=label, duration=duration,
                               status=status, archive_candidates=sorted(hits)))
    return dict(counts=counts, review=review, unpaired_archive_posts=sorted(unused))


def fetch_page(auth, offset):
    if any(c in auth for c in "\r\n"):
        raise ValueError("Invalid Telegram authorization")
    # No redirects or credentials in command line, shell history or report.
    result = subprocess.run(
        ["curl", "-q", "-fsS", "--max-time", "22", "-H", "@-",
         f"{ORIGIN}/api/music/tracks?limit=50&offset={offset}"],
        input="Authorization: " + auth + "\n", text=True, capture_output=True, check=True,
    )
    return json.loads(result.stdout)


async def audit():
    from telethon.tl.functions.messages import RequestMainWebViewRequest
    from telethon.tl.types import InputMessagesFilterMusic

    client, bot = await music.connect()
    try:
        archive = await music.music_archive(client, bot)
        view = await client(RequestMainWebViewRequest(
            peer=bot, bot=bot, platform="ios", start_param="music",
        ))
        url = urlsplit(view.url)
        if url.scheme != "https" or url.hostname not in {"qazaqcinema.kz", "qazaqcinema.rehubpro.kz"}:
            raise ValueError("Проверьте адрес Mini App")
        auth = parse_qs(url.fragment)["tgWebAppData"][0]
        rows = {}
        for offset in range(0, 100001, 50):
            page = await asyncio.to_thread(fetch_page, auth, offset)
            for row in page:
                if row["id"] in rows:
                    raise ValueError("Каталог изменился во время проверки. Повторите позднее.")
                rows[row["id"]] = row
            if len(page) < 50:
                break
            await asyncio.sleep(.4)
        else:
            raise ValueError("Превышен предел пагинации")
        posts = {}
        async for msg in client.iter_messages(archive, filter=InputMessagesFilterMusic):
            if msg.audio:
                caption = (msg.raw_text or "").split("\n", 1)[0]
                posts[msg.id] = (msg.file.performer, msg.file.title, msg.file.duration, caption)
        report = compare(rows.values(), posts)
        path = music.HOME / "catalog-audit.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
        print(len(rows), "треков,", len(posts), "аудиопостов,", dict(report["counts"]), path)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    os.umask(0o077)
    with (music.HOME / "music.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(audit())
