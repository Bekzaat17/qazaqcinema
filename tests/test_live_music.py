from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.api.routers import music_sources as api
from app.application.services.music_catalog_service import IngestOutcome
from app.domain.entities.user import User
from app.infrastructure.telegram import live_music as tg
from fakeredis.aioredis import FakeRedis
from fastapi import HTTPException


def sample():
    ch = SimpleNamespace(
        id=12345,
        username="publicmusic",
        broadcast=True,
        scam=False,
        fake=False,
        restricted=False,
        noforwards=False,
    )
    msg = SimpleNamespace(
        peer_id=SimpleNamespace(channel_id=12345),
        id=3,
        noforwards=False,
        fwd_from=None,
        audio=SimpleNamespace(size=5000000, mime_type="audio/mpeg"),
        file=SimpleNamespace(performer="Қайрат Нұртас", title="Ауру", duration=200),
    )
    return ch, msg


def source():
    return tg.candidate(*sample(), "Kairat Nurtas")


@pytest.mark.parametrize("field", ["scam", "restricted", "fake", "noforwards", "private"])
def test_filter(field):
    ch, msg = sample()
    assert source().post_id == 3
    assert tg.candidate(ch, msg, "Other") is None
    if field == "private":
        ch.username = None
    else:
        setattr(ch, field, True)
    assert tg.candidate(ch, msg, "Ауру") is None


def make_bot():
    row = source()
    bot = AsyncMock()
    bot.get_chat.return_value = SimpleNamespace(
        id=row.channel_id, type="channel", has_protected_content=False
    )
    bot.forward_message.return_value = SimpleNamespace(
        message_id=121,
        has_protected_content=False,
        audio=SimpleNamespace(
            file_id="audio",
            file_unique_id="uid",
            performer=row.performer,
            title=row.title,
            duration=200,
            file_name="song.mp3",
            file_size=row.size,
            mime_type="audio/mpeg",
        ),
    )
    return bot


async def test_telegram_transfer():
    bot = make_bot()
    audio, mid = await tg.import_post(bot, -1004444, source())
    assert mid == 121 and audio.file_id == "audio"
    assert bot.forward_message.await_args.kwargs["disable_notification"]
    bot.download.assert_not_called()
    bot.forward_message.return_value.audio.title = "Changed"
    assert await tg.import_post(bot, -1004444, source()) is None
    bot.delete_message.assert_awaited_once_with(-1004444, 121)
    bot.get_chat.return_value.has_protected_content = True
    assert await tg.import_post(bot, -1004444, source()) is None
    assert bot.forward_message.await_count == 2


async def test_only_after_empty_catalog(monkeypatch):
    redis = FakeRedis(decode_responses=True)
    lookup = AsyncMock(return_value=[source()])
    monkeypatch.setattr(tg.live, "search", lookup)
    session, limiter, music = AsyncMock(), AsyncMock(), AsyncMock()
    user = User(42)
    args = session, limiter, redis, music, "Ауру", user
    music.search.return_value = [SimpleNamespace(performer="Қайрат Нұртас", title="Ауру")]
    assert not await api.search(*args)
    lookup.assert_not_called()
    music.search.return_value = [SimpleNamespace(performer="A", title="Аурухана")]
    hits = await api.search(*args)
    assert hits and hits[0].title == "Ауру"
    assert "channel" not in hits[0].model_dump()
    await api.search(*args)
    lookup.assert_awaited_once()
    uid = hits[0].id
    tracks = AsyncMock()
    tracks.find_duplicate.return_value = None
    song = SimpleNamespace(
        id=22, title="Ауру", performer="A", duration_sec=200, play_count=0, saves_count=0
    )
    music.ingest.return_value = SimpleNamespace(outcome=IngestOutcome.ADDED, track=song)
    bot = make_bot()
    cfg = SimpleNamespace(bot=SimpleNamespace(music_channel_id=-1004444))
    lock, library = AsyncMock(), AsyncMock()
    submit = uid, redis, cfg, session, limiter, lock, bot, tracks, library, music
    with pytest.raises(HTTPException) as expired:
        await api.add(*submit, User(43))
    assert expired.value.status_code == 404
    lock.acquire.return_value = False
    with pytest.raises(HTTPException) as busy:
        await api.add(*submit, user)
    assert busy.value.status_code == 409
    bot.forward_message.assert_not_called()
    lock.acquire.return_value = True
    assert (await api.add(*submit, user)).id == 22
    assert music.ingest.await_args.kwargs == {"archive_id": 121}
    assert music.ingest.await_args.args[1] == 42
    limiter.hit.assert_any_await("music_upload:42", 300, 86400)
    tracks.find_duplicate.return_value = song
    assert (await api.add(*submit, user)).id == 22
    bot.forward_message.assert_awaited_once()
    library.save.assert_awaited_once()
    await redis.aclose()


async def test_live_channel_fallback():
    ch, msg = sample()

    class Client:
        async def __call__(self, request):
            if hasattr(request, "broadcasts_only"):
                assert request.broadcasts_only
                return SimpleNamespace(chats=[], messages=[])
            return SimpleNamespace(chats=[ch], results=[SimpleNamespace(channel_id=ch.id)])

        async def get_entity(self, handle):
            raise ValueError("Missing")

        async def iter_messages(self, peer, **kwargs):
            assert peer == ch and kwargs["search"] == "Ауру"
            yield msg
            yield msg

    search = tg.LiveSearch()
    search.client = Client()
    assert await search.find("Ауру") == [source()]


async def test_rank_catalog_and_expand_on_near_match():
    from app.api.routers.music import list_tracks

    music = AsyncMock()
    songs = [
        SimpleNamespace(id=i, title=title, performer=artist, duration_sec=200,
                        play_count=0, saves_count=0)
        for i, (artist, title) in enumerate([
            ("Kazybek Kuraiysh", "Таптым-Ау Сені"),
            ("Kairat Nurtas", "Сені сүйем"),
            ("Kairat Nurtas", "Сені сүйем (Remix)"),
        ], 1)
    ]
    music.search.return_value = songs
    rows = await list_tracks(music, "Сені сүйем", "new", 0, 50, User(42))
    assert [(r.id, r.exact_match) for r in rows] == [(2, True), (1, False), (3, False)]
    assert tg.exact_song("Қайрат Нұртас — Сені сүйем", "Kairat Nurtas", "Сені сүйем")
    assert not tg.exact_song("Адель", "Kalifarniya & Kairat Nurtas", "Ademi")


async def test_more_channels_and_no_early_stop_on_inexact_hit():
    ch, msg = sample()
    msg.file.performer = "Ed Sheeran"
    msg.file.title = "Shape of You (Cover)"
    visited = []

    class Client:
        async def __call__(self, request):
            if hasattr(request, "broadcasts_only"):
                return SimpleNamespace(chats=[ch], messages=[msg])
            return SimpleNamespace(chats=[], results=[])

        async def get_entity(self, handle):
            return ch

        async def iter_messages(self, peer, **kwargs):
            visited.append(peer.id)
            if len(visited) == 8:
                _, exact = sample()
                exact.file.performer = "Ed Sheeran"
                exact.file.title = "Shape of You"
                yield exact

    search = tg.LiveSearch()
    search.client = Client()
    rows = await search.find("Shape of You")
    assert [row.title for row in rows] == ["Shape of You", "Shape of You (Cover)"]
    assert len(visited) == 8
