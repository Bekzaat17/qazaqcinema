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


@pytest.mark.parametrize("artist,title,filename", [
    ("Miyagi x Andy Panda", "Minor (Official Music Video)", "track.mp3"),
    ("Мияги & Энди Панда", "Minor", "track.mp3"),
    (None, "Miyagi & Andy Panda — Minor", "track.mp3"),
    ("Miyagi & Andy Panda", "Miyagi & Andy Panda — Minor", "track.mp3"),
    (None, None, "Miyagi_&_Andy_Panda_-_Minor.mp3"),
])
def test_metadata_variants(artist, title, filename):
    index = match.build_index({"a": (("Miyagi & Andy Panda", "Minor"), [])})
    assert match.match(audio(artist, title, filename), index) == "a"
    assert match.match(audio(artist, title, "Minor_remix.mp3"), index) is None


def test_alias_collision_and_credits():
    index = match.build_index({"a": (("Miyagi", "Minor"), []), "b": (("Мияги", "Minor"), [])})
    assert match.match(audio("Miyagi", "Minor"), index) is None
    index = match.build_index({"a": (("Miyagi & Andy Panda", "Minor"), [])})
    assert match.match(audio("Miyagi", "Minor"), index) is None
    assert match.match(audio("Miyagi & Andy Panda", "Other — Minor"), index) is None


def test_stage_name():
    index = match.build_index({"a": (("V $ X V PRiNCE", "Song"), [])})
    assert match.match(audio("V$XV PRiNCE", "Song"), index) == "a"


@pytest.mark.asyncio
async def test_expand_preserves_old_channels(monkeypatch, tmp_path):
    path = tmp_path / "channels.json"
    monkeypatch.setattr(deep, "CHANNELS", path)
    monkeypatch.setattr(deep.asyncio, "sleep", AsyncMock())
    deep.save(path, {"1": "old"})
    def channel(i, restricted):
        return SimpleNamespace(id=i, username=f"music{i}", restricted=restricted,
                               broadcast=True, noforwards=False, scam=False, fake=False)
    client = AsyncMock(return_value=SimpleNamespace(
        results=[SimpleNamespace(channel_id=i) for i in (2, 3)],
        chats=[channel(2, False), channel(3, True), channel(4, False)],
    ))
    await deep.discover(client, ["test"])
    assert deep.json.loads(path.read_text()) == {"1": "old", "2": "music2"}


@pytest.mark.asyncio
async def test_targeted_resume(monkeypatch, tmp_path):
    monkeypatch.setattr(deep.music, "HOME", tmp_path)
    monkeypatch.setattr(deep.asyncio, "sleep", AsyncMock())
    publish = AsyncMock()
    monkeypatch.setattr(deep, "publish", publish)
    ch = SimpleNamespace(id=5, username="music", broadcast=True, noforwards=False,
                         scam=False, fake=False)
    post = audio("RaiM", "Latte")
    post.peer_id = SimpleNamespace(channel_id=5)
    client = AsyncMock(return_value=SimpleNamespace(chats=[ch], messages=[post]))
    tracks = {"a": (("RaiM", "Latte"), []), "b": (("Another", "Song"), [])}
    deep.ci.state(tracks["b"][0]).with_suffix(".sent").touch()
    for _ in range(2):
        await deep.targeted(client, None, tracks)
    client.assert_awaited_once()
    publish.assert_awaited_once()
    assert publish.await_args.args[4] == "a"


def test_audio_formats_and_reversed_labels():
    index = match.build_index({"a": (("Lusia Chebotina", "Солнце Монако"), [])})
    post = audio("Солнце Монако", "Люся Чеботина")
    post.audio.mime_type = "audio/mp4"
    assert match.match(post, index) == "a"
    post.audio.mime_type = "video/mp4"
    assert match.match(post, index) is None
    assert match.match(audio("Люся Чеботина", "Солнце Монако | Lyric video"), index) == "a"
    assert match.match(audio("Люся Чеботина", "Солнце Монако (Live)"), index) is None


@pytest.mark.asyncio
async def test_hunt_title_then_artist_and_resume(monkeypatch, tmp_path):
    monkeypatch.setattr(deep.music, "HOME", tmp_path)
    monkeypatch.setattr(deep.asyncio, "sleep", AsyncMock())
    publish = AsyncMock()
    monkeypatch.setattr(deep, "publish", publish)
    ch = SimpleNamespace(id=5, username="music", broadcast=True, noforwards=False,
                         scam=False, fake=False)
    requests = []

    class Client:
        async def __call__(self, request):
            requests.append(request.q)
            return SimpleNamespace(chats=[ch], messages=[], results=[SimpleNamespace(channel_id=5)])

        async def iter_messages(self, channel, **kwargs):
            if kwargs["search"] == "Latte":
                yield audio("RaiM", "Latte")

    tracks = {"a": (("RaiM", "Latte"), [])}
    for _ in range(2):
        await deep.hunt(Client(), None, tracks)
    assert requests == ["Latte", "RaiM", "Райм"]
    publish.assert_awaited_once()


def test_domain_like_artist_is_not_erased():
    index = match.build_index({"a": (("speedup.kz", "Алтынай"), [])})
    assert match.match(audio("speedup.kz", "Алтынай"), index) == "a"
    assert match.match(audio("other.kz", "Алтынай"), index) is None


@pytest.mark.asyncio
async def test_incomplete_audio_never_replaces_destination(monkeypatch, tmp_path):
    post = audio("Artist", "Title")
    dest = tmp_path / "saved.mp3"
    dest.write_bytes(b"original")
    client = AsyncMock()
    prepare = AsyncMock()
    monkeypatch.setattr(deep.music, "prepare_audio", prepare)
    with pytest.raises(ValueError, match="Неполная"):
        await deep.music.download_post(client, post, dest)
    prepare.assert_not_called()
    assert dest.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [dest]
