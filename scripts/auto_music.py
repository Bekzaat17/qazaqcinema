"""Одно нажатие: найти записи, скачать и отправить в QazaqMusic."""

from __future__ import annotations

import argparse
import asyncio
import csv
import fcntl
import html
import logging
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote_plus

from scripts import chart_import as ci
from scripts import music, music_links, music_platforms
from scripts import music_discovery as discovery

LOG = logging.getLogger(__name__)
REPORT = ci.WORK / "links.csv"


def write_report(tracks, pages, possible, found, failed, ambiguous):
    columns = ["file", "performer", "title", "playlists", "listen", "url", "rights",
               "source", "status", "search", "possible_version"]
    output = REPORT.with_suffix(".tmp")
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        for name, (track, keys) in tracks.items():
            item = found.get(name, {})
            query = quote_plus(" ".join(track))
            status = "Нет подтверждённого MP3"
            if name in failed:
                status = "Поиск не завершён"
            elif name in ambiguous:
                status = "Несколько версий"
            elif item:
                status = "Найден MP3"
            if ci.state(track).with_suffix(".sent").exists():
                status = "Подтверждено ботом"
            elif ci.state(track).with_suffix(".pending").exists():
                status = "Проверить архив"
            writer.writerow([
                name, *track, ci.labels(keys), pages.get(name, ""), item.get("url", ""),
                item.get("license_url", ""), item.get("foreign_landing_url", ""), status,
                "https://music.youtube.com/search?q=" + query, possible.get(name, ""),
            ])
    output.replace(REPORT)
    LOG.info("Страниц песен %d, найденных MP3 %d, не завершено %d. %s",
             len(pages), len(found), len(failed), REPORT)
    write_html()


def anchor(url, caption):
    if not url.startswith("https://"):
        return ""
    return f'<a href="{html.escape(url)}" target="_blank" rel="noopener noreferrer">{caption}</a>'


def write_html():
    with REPORT.open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    linked = sum(bool(r["listen"]) for r in rows)
    audio = sum(bool(r["url"]) for r in rows)
    options = "".join(f"<option>{html.escape(s)}</option>" for s in ci.PLAYLISTS.values())
    body = []
    for n, row in enumerate(rows, 1):
        listen = (anchor(row["listen"], "Слушать") or
                  anchor(row["possible_version"], "Сверить версию ↗") or
                  anchor(row["search"], "Поиск ↗"))
        asset = anchor(row["url"], "MP3") + " " + anchor(row["rights"], "Лицензия")
        title, artist, tags, status = (
            html.escape(row[key]) for key in ("title", "performer", "playlists", "status")
        )
        body.append(
            f'<tr data-tags="{tags}" data-link="{int(bool(row["listen"]))}" '
            f'data-possible="{int(bool(row["possible_version"]))}" '
            f'data-audio="{int(bool(row["url"]))}"><td>{n:04}</td>'
            f'<td><b>{title}</b><br>{artist}</td><td>{tags}</td>'
            f'<td>{listen}</td><td>{asset or status}</td></tr>'
        )
    template = (Path(__file__).parent / "music_report.html").read_text(encoding="utf-8")
    possible = sum(bool(r["possible_version"]) for r in rows)
    content = (template.replace("{{count}}", str(len(rows))).replace("{{links}}", str(linked))
               .replace("{{possible}}", str(possible))
               .replace("{{audio}}", str(audio)).replace("{{options}}", options)
               .replace("{{rows}}", "".join(body)))
    REPORT.with_suffix(".html").write_text(content, encoding="utf-8")


async def publish(tracks, found, limit):
    recent = sum(p.stat().st_mtime > time.time() - 86400 for p in music.HOME.glob("*.sent"))
    remaining = min(limit, max(0, ci.DAILY_LIMIT - recent))
    if not remaining:
        LOG.warning("Дневной лимит исчерпан. Повторите запуск позже.")
        return 0
    folder = ci.WORK / "AutoMP3"
    folder.mkdir(mode=0o700, exist_ok=True)
    client = bot = None
    sent = errors = 0
    try:
        for name, (track, keys) in tracks.items():
            state = ci.state(track)
            if name not in found or state.with_suffix(".sent").exists():
                continue
            if state.with_suffix(".pending").exists():
                LOG.warning("Пропуск %s: проверьте предыдущий пост архива", name)
                continue
            dest = folder / name
            try:
                if found[name].get("source") == "telegram":
                    if client is None:
                        client, bot = await music.connect()
                    await music_platforms.fetch_post(client, found[name], dest)
                else:
                    await asyncio.to_thread(discovery.get_recording, found[name], dest)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                LOG.warning("Пропуск %s (%s)", name, type(exc).__name__)
                ci.report(name, "validation_error")
                errors += 1
                continue
            if client is None:
                client, bot = await music.connect()
            if sent:
                await asyncio.sleep(4)
            result = await ci.process([(name, track, keys, dest, None)], True, client, bot)
            if result:
                errors += 1
                continue
            sent += 1
            if sent >= remaining:
                break
    finally:
        if client is not None:
            await client.disconnect()
    LOG.info("Подтверждено ботом %d, ошибок %d", sent, errors)
    return int(bool(errors))


def run(tracks, plan, limit):
    with ThreadPoolExecutor(max_workers=2) as pool:
        social = pool.submit(music_platforms.platforms, tracks)
        task = pool.submit(music_links.lookup, tracks, refine=True)
        found, failed, ambiguous = discovery.discover(tracks)
        links, possible = task.result()
        for name, candidates in social.result().items():
            if name not in tracks or name in found or name in ambiguous:
                continue
            valid = [r for r in candidates if (r["creator"], r["title"]) == tracks[name][0]]
            if len(valid) == 1:
                failed.discard(name)
                found[name] = valid[0]
            elif valid:
                ambiguous.add(name)
    write_report(tracks, links, possible, found, failed, ambiguous)
    if plan or not found:
        LOG.info("Без отправки в Telegram")
        return int(bool(failed))
    try:
        return asyncio.run(publish(tracks, found, limit)) or int(bool(failed))
    finally:
        write_report(tracks, links, possible, found, failed, ambiguous)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true", help="Только обновить ссылки")
    parser.add_argument("--limit", type=int, default=ci.DAILY_LIMIT)
    args = parser.parse_args()
    if not 1 <= args.limit <= ci.DAILY_LIMIT:
        parser.error("Лимит от 1 до 300")
    tracks = ci.catalog()
    ci.init(tracks)
    LOG.info("QazaqMusic · %d треков · %s", len(tracks), "поиск" if args.plan else "автозагрузка")
    with (music.HOME / "music.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run(tracks, args.plan, args.limit)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BlockingIOError:
        sys.exit("Уже запущена другая загрузка")
    except KeyboardInterrupt:
        sys.exit("Остановлено")
    except Exception as exc:
        sys.exit(f"Ошибка {type(exc).__name__}. Проверьте журнал и музыкальный архив.")
