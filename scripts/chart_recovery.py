"""Сверка с подтверждёнными постами без повторной отправки в Telegram."""

from __future__ import annotations

import json
import logging
import math
import re
import subprocess
from array import array

from scripts.chart_match import key

log = logging.getLogger(__name__)


def remember(pending, name, folder, message):
    """Сначала записываем ID, затем ждём, пока бот отредактирует подпись."""
    tmp = pending.with_suffix(".tmp")
    tmp.write_text(json.dumps({
        "name": name, "folder": folder, "post": message.id, "audio": message.audio.id,
    }))
    tmp.replace(pending)


def envelope(path):
    from imageio_ffmpeg import get_ffmpeg_exe

    samples = array("h", subprocess.check_output([
        get_ffmpeg_exe(), "-nostdin", "-v", "error", "-threads", "1", "-i", str(path),
        "-t", "600", "-ac", "1", "-ar", "4000", "-f", "s16le", "-",
    ], timeout=30))
    # Логарифм амплитуды за каждые 10 мс, независимо от битрейта MP3.
    return [math.log1p(sum(map(abs, samples[i:i + 40]))) for i in range(0, len(samples)-39, 40)]


def normalized(values):
    mean = sum(values) / len(values)
    norm = math.sqrt(sum((x - mean) ** 2 for x in values))
    if norm < 1:
        return []
    return [(x - mean) / norm for x in values]


def matches_audio(a, b):
    # Одинаковый сдвиг кодека на четырёх участках. Тишина не считается совпадением.
    if min(len(a), len(b)) < 6000 or max(len(a), len(b)) >= 59990 or abs(len(a)-len(b)) > 150:
        return False
    offsets = range(-150, 151)
    for part in (1, 3, 5, 7):
        start = len(a) * part // 8 - 400
        x = normalized(a[start:start + 800])
        if not x:
            return False
        offsets = [
            shift for shift in offsets
            if (y := normalized(b[start+shift:start+shift+800]))
            and sum(value * y[i] for i, value in enumerate(x)) > 0.92
        ]
        if not offsets:
            return False
    return True


def same_recording(first, second):
    try:
        return matches_audio(envelope(first), envelope(second))
    except (ImportError, OSError, subprocess.SubprocessError) as exc:
        log.warning("Сверка звука отложена (%s)", type(exc).__name__)
        return False


def candidates(track, tracks, state):
    target = key(*track)
    if target is None:
        return
    artists, title = target
    for name, (other, _) in tracks.items():
        other_key = key(*other)
        if not other_key or other_key[1] != title or set(artists).isdisjoint(other_key[0]):
            continue
        marker = state(other).with_suffix(".sent")
        if marker.exists():
            yield name, other, int(marker.read_text().strip())


def confirmed(post):
    return bool(post and post.audio and re.fullmatch(
        r"#u[0-9]+ #qzok", (post.raw_text or "").split("\n")[-1],
    ))


def same_file(post, track, path):
    return (post and post.audio and (post.file.performer, post.file.title) == track
            and post.file.size == path.stat().st_size)


async def resolve(client, channel, pending, name, track, tracks, state, work):
    import asyncio

    raw = pending.read_text().strip()
    # Старые .pending содержали только имя файла либо уже полученный ID.
    info = json.loads(raw) if raw.startswith("{") else {}
    if not isinstance(info, dict):
        return None
    if info and (info["name"] != name or info["folder"] not in ("MP3", "AutoMP3")):
        return None
    path = work / info.get("folder", "MP3") / name
    post_id = info.get("post") or (int(raw) if raw.isdecimal() else None)
    if post_id:
        post = await client.get_messages(channel, ids=post_id)
        if info and post and (not post.audio or post.audio.id != info["audio"]):
            return None
        if confirmed(post):
            if info and post.audio.id == info["audio"]:
                return post.id, "confirmed_late"
            if not info and same_file(post, track, path):
                return post.id, "confirmed_late"
    elif raw == name and path.is_file():
        recent = await client.get_messages(channel, limit=100)
        found = [p for p in recent if confirmed(p) and same_file(p, track, path)]
        if len(found) == 1:
            return found[0].id, "confirmed_late"
    if not path.is_file():
        return None
    for old_name, old_track, old_id in candidates(track, tracks, state):
        old = await client.get_messages(channel, ids=old_id)
        if not confirmed(old):
            continue
        for folder in ("MP3", "AutoMP3"):
            other = work / folder / old_name
            if (other.is_file() and same_file(old, old_track, other)
                    and await asyncio.to_thread(same_recording, path, other)):
                return old_id, f"duplicate_of_{old_name}_post_{old_id}"
    return None
