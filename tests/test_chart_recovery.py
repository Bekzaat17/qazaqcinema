import asyncio
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from scripts import chart_import as ci
from scripts import chart_recovery as recovery

A = ("Artist", "Song")
B = ("Artist & Guest", "Song")
C = ("Singer", "Other")
TRACKS = {"a.mp3": (A, []), "b.mp3": (B, []), "c.mp3": (C, [])}


def post(number, track=A, caption="#qzimport"):
    return SimpleNamespace(
        id=number, audio=SimpleNamespace(id=number + 100), raw_text=caption,
        file=SimpleNamespace(performer=track[0], title=track[1], size=4),
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(ci.music, "HOME", tmp_path)
    monkeypatch.setattr(ci, "WORK", tmp_path)
    monkeypatch.setattr(ci, "catalog", lambda: TRACKS)
    monkeypatch.setattr(ci.music, "validate", lambda _: 180)
    monkeypatch.setattr(ci.music, "music_archive", AsyncMock(return_value="archive"))
    folder = tmp_path / "MP3"
    folder.mkdir()
    for name in TRACKS:
        (folder / name).write_bytes(b"data")
    return folder


async def test_timeout_does_not_block_next_song_and_late_ack_is_recovered(env, monkeypatch):
    client = AsyncMock()
    client.get_messages.return_value = post(1)

    async def send(_client, _bot, _path, track, _seconds, on_sent):
        if track == A:
            on_sent(post(1))
            raise asyncio.TimeoutError  # noqa: UP041
        return 2

    sender = AsyncMock(side_effect=send)
    monkeypatch.setattr(ci.music, "send_audio", sender)
    jobs = [(n, TRACKS[n][0], [], env / n, None) for n in ("a.mp3", "c.mp3")]
    await ci.process(jobs, True, client, None)
    assert ci.state(C).with_suffix(".sent").read_text() == "2"
    assert ci.state(A).with_suffix(".pending").exists()
    await ci.process(jobs, True, client, None)
    assert sender.await_count == 2
    client.get_messages.return_value = post(1, caption="Song\n#u12 #qzok")
    await ci.recover(client, None, TRACKS)
    assert ci.state(A).with_suffix(".sent").read_text() == "1"
    assert not ci.state(A).with_suffix(".pending").exists()


async def test_duplicate_needs_matching_sound_and_confirmed_original(env, monkeypatch):
    ci.state(B).with_suffix(".sent").write_text("2")
    pending = ci.state(A).with_suffix(".pending")
    recovery.remember(pending, "a.mp3", "MP3", post(1))
    posts = {1: post(1), 2: post(2, B)}
    client = AsyncMock()
    client.get_messages.side_effect = lambda _, ids: posts[ids]
    monkeypatch.setattr(recovery, "same_recording", lambda *_: True)
    await ci.recover(client, None, TRACKS)
    assert pending.exists()
    posts[2].raw_text = "#u123 #qzok"
    monkeypatch.setattr(recovery, "same_recording", lambda *_: False)
    await ci.recover(client, None, TRACKS)
    assert pending.exists()
    monkeypatch.setattr(recovery, "same_recording", lambda *_: True)
    await ci.recover(client, None, TRACKS)
    assert not pending.exists()
    assert ci.state(A).with_suffix(".sent").read_text() == "2"


async def test_replaced_audio_does_not_confirm(env):
    pending = ci.state(A).with_suffix(".pending")
    recovery.remember(pending, "a.mp3", "MP3", post(1))
    client = AsyncMock()
    changed = post(1, caption="#u12 #qzok")
    changed.audio.id += 1
    client.get_messages.return_value = changed
    await ci.recover(client, None, TRACKS)
    assert pending.exists()


async def test_old_marker_recovered_from_recent_posts(env):
    pending = ci.state(A).with_suffix(".pending")
    pending.write_text("a.mp3")
    client = AsyncMock()
    client.get_messages.return_value = [post(4, caption="#u12 #qzok"), post(5, C)]
    await ci.recover(client, None, TRACKS)
    assert ci.state(A).with_suffix(".sent").read_text() == "4"


def test_audio_needs_consistent_offset_and_non_silent_windows():
    a = [math.sin(i * i) for i in range(8000)]
    assert recovery.matches_audio(a, a[6:])
    assert not recovery.matches_audio(a, a[::-1])
    assert not recovery.matches_audio([0] * 8000, [0] * 8000)
