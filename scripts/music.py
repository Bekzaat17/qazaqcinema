"""Загрузка MP3 на Mac и передача в QazaqMusic через SSH. Python 3.9+."""

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import shlex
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
        ("config.json", '{"ssh":"","project":"","hosts":[]}\n'),
        ("sources.csv", "file,url,rights\n"),
    ]:
        if not (HOME / name).exists():
            (HOME / name).write_text(template, encoding="utf-8")


def remote(config, payload=None):
    host, project = config["ssh"], config["project"]
    if not re.fullmatch(r"[a-zA-Z0-9_][\w.@-]*", host) or not project.startswith("/"):
        raise ValueError("Заполните ssh и project в .music/config.json")
    command = (
        "cd " + shlex.quote(project)
        + " && ENV_FILE=.env.prod docker compose --env-file .env.prod exec -T bot "
        + "python -m app.tools.receive_music" + (" --apply" if payload else "")
    )
    subprocess.run(
        ["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=10",
         host, command], input=payload or b"", check=True, timeout=420,
    )


def validate(path):
    if path.is_symlink() or not 0 < path.stat().st_size <= 50_000_000:
        raise ValueError("Недопустимый файл")
    info = subprocess.check_output(["afinfo", str(path)], text=True, timeout=20)
    duration = re.search(r"estimated duration:\s*([\d.]+)", info)
    if not duration or float(duration[1]) < 10 or "MPG3" not in info:
        raise ValueError("Требуется MP3 длительностью от 10 секунд")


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
    parser.add_argument("action", choices=["status", "check", "download", "publish"])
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
        if (name not in tracks or name in seen or not (row["rights"] or "").strip()
                or url.scheme != "https" or url.hostname not in config["hosts"]
                or url.username is not None or url.port not in (None, 443)):
            raise ValueError(f"Проверьте строку {len(seen) + 2} в sources.csv")
        seen.add(name)
    logger.info(
        "Каталог %s, ссылок %s, SSH %s", len(tracks), len(sources),
        "задан" if config["ssh"] and config["project"] else "не задан",
    )
    if args.action == "status":
        return
    if args.action == "check":
        remote(config)
        logger.info("Доступ к боту, базе и архиву проверен")
        return
    if not sources:
        raise ValueError("Список источников пуст")
    if args.action == "publish":
        remote(config)
    count = 0
    for row in sources:
        name = row["file"]
        key = hashlib.sha256(json.dumps([row, tracks[name]]).encode()).hexdigest()
        dest = HOME / (key + ".mp3")
        marker = HOME / (key + ".sent")
        if marker.exists() or (args.action == "download" and dest.exists()):
            continue
        if not dest.exists():
            download(row["url"], dest)
        validate(dest)
        if args.action == "publish":
            data = dest.read_bytes()
            header = {
                "file": name, "track": tracks[name], "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            remote(config, json.dumps(header).encode() + b"\n" + data)
            marker.write_text(header["sha256"])
        logger.info("%s %s", name, args.action)
        count += 1
        if count >= args.limit:
            break


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
