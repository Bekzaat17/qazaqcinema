import hashlib
import json
from io import BytesIO
from pathlib import Path

import pytest
from app.tools.receive_music import receive


@pytest.mark.parametrize("fault", ["ok", "truncated", "checksum", "version", "path"])
def test_receive(tmp_path: Path, fault: str) -> None:
    manifest = tmp_path / "test.csv"
    manifest.write_text("file,performer,title\n0001.mp3,A,B\n")
    data = b"audio"
    header = {
        "file": "../0001.mp3" if fault == "path" else "0001.mp3",
        "track": ["A", "C" if fault == "version" else "B"],
        "size": 6 if fault == "truncated" else 5,
        "sha256": "abc" if fault == "checksum" else hashlib.sha256(data).hexdigest(),
    }
    stream = BytesIO(json.dumps(header).encode() + b"\n" + data)
    if fault == "ok":
        path, artist, title = receive(stream, manifest, tmp_path)
        assert (path.read_bytes(), artist, title) == (data, "A", "B")
    else:
        with pytest.raises((ValueError, KeyError)):
            receive(stream, manifest, tmp_path)


def test_mac_transfer_and_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from scripts import music

    monkeypatch.setattr(music, "HOME", tmp_path)
    monkeypatch.setattr(sys, "argv", ["music.py", "publish"])
    (tmp_path / "config.json").write_text(
        '{"ssh":"test","project":"/srv/test","hosts":["media.example"]}'
    )
    (tmp_path / "sources.csv").write_text(
        "file,url,rights\n0001.mp3,https://media.example/song.mp3,test\n"
    )
    sent = []

    def remote(config, payload=None):
        if payload:
            path, _, _ = receive(BytesIO(payload), Path("content/kz1000.csv"), tmp_path)
            sent.append(path.read_bytes())

    monkeypatch.setattr(music, "remote", remote)
    monkeypatch.setattr(music, "download", lambda url, dest: dest.write_bytes(b"audio"))
    monkeypatch.setattr(music, "validate", lambda path: None)
    monkeypatch.setattr(music.os, "umask", lambda mask: None)
    music.main()
    music.main()
    assert sent == [b"audio"]
