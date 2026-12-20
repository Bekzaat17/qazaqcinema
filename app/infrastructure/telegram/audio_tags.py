"""Правка тегов у временной копии. На сервере запускается отдельным процессом."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from mutagen.mp3 import EasyMP3
from mutagen.mp4 import MP4


def filename(artist: str, title: str, suffix: str) -> str:
    label = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", f"{artist} — {title}").strip()
    return label.encode()[:220].decode(errors="ignore").rstrip() + suffix


def retag(path: Path, artist: str, title: str) -> None:
    if path.suffix == ".mp3":
        audio = EasyMP3(path)
        if audio.tags is None:
            audio.add_tags()
        audio["artist"] = artist
        audio["title"] = title
        audio.save(v2_version=3)
    elif path.suffix == ".m4a":
        mp4 = MP4(path)
        if mp4.tags is None:
            mp4.add_tags()
        mp4["\xa9ART"] = [artist]
        mp4["\xa9nam"] = [title]
        mp4.save()
    else:
        raise ValueError("Unsupported audio")


if __name__ == "__main__":
    import resource

    os.nice(10)
    resource.setrlimit(resource.RLIMIT_AS, (96 << 20, 96 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (22 << 20, 22 << 20))
    retag(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
