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
    from unittest.mock import AsyncMock

    from scripts import music

    monkeypatch.setattr(music, "HOME", tmp_path)
    monkeypatch.setattr(sys, "argv", ["music.py", "publish"])
    (tmp_path / "config.json").write_text(
        '{"hosts":["media.example"]}'
    )
    (tmp_path / "sources.csv").write_text(
        "file,url,rights\n0001.mp3,https://media.example/song.mp3,test\n"
    )
    client = AsyncMock()
    send = AsyncMock(return_value=55)
    monkeypatch.setattr(music, "connect", AsyncMock(return_value=(client, music.BOT)))
    monkeypatch.setattr(music, "send_audio", send)
    monkeypatch.setattr(music, "download", lambda url, dest: dest.write_bytes(b"audio"))
    monkeypatch.setattr(music, "validate", lambda path: 180)
    monkeypatch.setattr(music.os, "umask", lambda mask: None)
    music.main()
    music.main()
    send.assert_awaited_once()
    assert send.await_args.args[1] == "qazaqcinema_bot"
    assert send.await_args.args[2].read_bytes() == b"audio"
    assert send.await_args.args[3] == ["Icegergert & A-THIS 52", "Не виновен"]
    assert next(tmp_path.glob("*.sent")).read_text() == "55"
    assert client.disconnect.await_count == 2


@pytest.mark.parametrize("protected", [True, False])
async def test_telegram_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, protected) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from scripts import music

    client = AsyncMock()
    client.get_entity.return_value = SimpleNamespace(broadcast=True, noforwards=False)
    client.get_messages.return_value = SimpleNamespace(
        noforwards=protected, audio=SimpleNamespace(mime_type="audio/mpeg", size=3)
    )
    client.download_media.side_effect = lambda post, file: file.write(b"mp3")
    monkeypatch.setattr(music, "validate", lambda path: 100)
    path = tmp_path / "test.mp3"
    url = "https://t.me/example/1"
    if protected:
        with pytest.raises(ValueError):
            await music.telegram_download(client, url, path)
        client.download_media.assert_not_awaited()
    else:
        await music.telegram_download(client, url, path)
        assert path.read_bytes() == b"mp3"


async def test_mac_confirmation(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from scripts import music

    client = AsyncMock()
    chat = Mock()
    message = SimpleNamespace(id=55)
    response = asyncio.get_running_loop().create_future()
    chat.get_response.return_value = response
    own = SimpleNamespace(reaction=SimpleNamespace(emoticon="👍"), count=1, chosen_order=0)
    bot = SimpleNamespace(reaction=own.reaction, count=1, chosen_order=None)
    client.get_messages.side_effect = [
        SimpleNamespace(reactions=SimpleNamespace(results=[item])) for item in (own, bot)
    ]
    with monkeypatch.context() as m:
        async def poll(*args, **kwargs):
            await asyncio.sleep(0)
            return set(), {response}

        m.setattr(asyncio, "wait", poll)
        await music.wait_for_confirmation(client, music.BOT, chat, message)
    assert response.cancelled()
    assert client.get_messages.await_count == 2
    client.get_messages.assert_awaited_with(music.BOT, ids=55)
    chat.get_response = AsyncMock(side_effect=[
        SimpleNamespace(raw_text="Чек №12"), SimpleNamespace(raw_text="Обращение"),
        SimpleNamespace(raw_text="✅ Каталогқа қосылды: A — B"),
    ])
    await music.wait_for_confirmation(client, music.BOT, chat, message)
    assert chat.get_response.await_count == 3
    chat.get_response = AsyncMock(return_value=SimpleNamespace(raw_text="Бұл аудио тым қысқа"))
    with pytest.raises(ValueError):
        await music.wait_for_confirmation(client, music.BOT, chat, message)
