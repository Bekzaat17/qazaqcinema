from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from scripts import chart_match as match
from scripts import deep_import as deep


def audio(artist, title, filename="track.mp3"):
    return SimpleNamespace(
        audio=SimpleNamespace(id=77, size=3400000, mime_type="audio/mpeg"),
        file=SimpleNamespace(performer=artist, title=title, duration=215, name=filename),
        noforwards=False, id=123,
    )


@pytest.mark.parametrize("artist,title", [
    ("Bakr feat. Sadraddin", "Sagynysh @testmusic"),
    ("Sadraddin", "Sagynysh (feat. Bakr)"),
    ("Sadraddin, Bakr", "Sagynysh (muz.kz)"),
])
def test_duet(artist, title):
    index = match.build_index({"a": (("Sadraddin & Bakr", "Sagynysh"), [])})
    assert match.match(audio(artist, title), index) == "a"


def test_fallback_and_version():
    index = match.build_index({"a": (("Sadraddin", "Аэропорт"), [])})
    assert match.match(audio(None, None, "Sadraddin — Аэропорт.mp3"), index) == "a"
    assert match.match(audio("Other", None, "Sadraddin — Аэропорт.mp3"), index) is None
    assert match.match(audio("Sadraddin", "Аэропорт", "track_remix.mp3"), index) is None
    for suffix in (" (Live)", " remix", " (feat. Bakr)", " Cover"):
        assert match.match(audio("Sadraddin", "Аэропорт" + suffix), index) is None
    protected = audio("Sadraddin", "Аэропорт")
    protected.noforwards = True
    assert match.match(protected, index) is None


def test_collision():
    index = match.build_index({"a": (("A & B", "Song"), []), "b": (("B, A", "Song"), [])})
    assert match.match(audio("A & B", "Song"), index) is None


def test_channel():
    ch = SimpleNamespace(broadcast=True, username="music", noforwards=False, scam=False, fake=False)
    assert deep.public(ch)
    ch.noforwards = True
    assert not deep.public(ch)
    ch.noforwards = False
    ch.username = None
    assert not deep.public(ch)


@pytest.mark.asyncio
async def test_no_repeat_or_substitution(monkeypatch, tmp_path):
    monkeypatch.setattr(deep.music, "HOME", tmp_path)
    download = AsyncMock()
    monkeypatch.setattr(deep.music, "download_post", download)
    tracks = {"a": (("A", "Song"), [])}
    index = match.build_index(tracks)
    post = audio("A", "Song")
    client = AsyncMock()
    client.get_messages.return_value = audio("A", "Song")
    client.get_messages.return_value.audio.id = 78
    args = client, None, None, post, "a", tracks, index
    await deep.publish(*args)
    download.assert_not_called()
    client.get_messages.reset_mock()
    deep.ci.state(("A", "Song")).with_suffix(".sent").touch()
    await deep.publish(*args)
    client.get_messages.assert_not_called()
