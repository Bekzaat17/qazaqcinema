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
        audio=SimpleNamespace(id=999, size=5000000, mime_type="audio/mpeg"),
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


async def test_title_expands_and_excludes_local_duplicates(monkeypatch):
    redis = FakeRedis(decode_responses=True)
    lookup = AsyncMock(return_value=[source()])
    monkeypatch.setattr(tg.live, "search", lookup)
    session, limiter, music = AsyncMock(), AsyncMock(), AsyncMock()
    user = User(42)
    args = session, limiter, redis, music, "Ауру", user
    music.search.return_value = [SimpleNamespace(performer="Қайрат Нұртас", title="Ауру")]
    assert not await api.search(*args)
    lookup.assert_awaited_once()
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
    music.close_requests.assert_awaited_once()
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
        SimpleNamespace(
            id=i, title=title, performer=artist, duration_sec=200, play_count=0, saves_count=0
        )
        for i, (artist, title) in enumerate(
            [
                ("Kazybek Kuraiysh", "Таптым-Ау Сені"),
                ("Kairat Nurtas", "Сені сүйем"),
                ("Kairat Nurtas", "Сені сүйем (Remix)"),
                ("KAIRAT NURTAS", "Сені сүйем!"),
            ],
            1,
        )
    ]
    music.search.return_value = songs
    rows = await list_tracks(music, "Сені сүйем", "new", 0, 50, User(42))
    assert [(r.id, r.exact_match) for r in rows] == [(2, True), (3, False), (1, False)]
    assert [r.suggestion for r in rows] == [False, False, True]
    assert not any(r.specific_match for r in rows)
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
                exact.audio.id = 1001
                exact.file.performer = "Ed Sheeran"
                exact.file.title = "Shape of You"
                yield exact

    search = tg.LiveSearch()
    search.client = Client()
    rows = await search.find("Shape of You")
    assert [row.title for row in rows] == ["Shape of You", "Shape of You (Cover)"]
    assert len(visited) == tg.CHANNEL_LIMIT  # двух результатов для полной страницы мало


def session_client(monkeypatch):
    worker = tg.LiveSearch()
    worker.client = AsyncMock()
    worker.client.is_connected = lambda: True
    ch, msg = sample()
    target = SimpleNamespace(id=4444, broadcast=True, username=None, creator=True)
    worker.client.get_entity.side_effect = [ch, target]
    worker.client.get_messages.return_value = msg
    worker.client.forward_messages.return_value = SimpleNamespace(id=121)
    monkeypatch.setattr(tg, "live", worker)
    return worker.client


@pytest.mark.parametrize("stage", ["get_chat", "forward_message"])
async def test_bot_denied_then_session_copy(monkeypatch, stage):
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import GetChat

    client = session_client(monkeypatch)
    bot = make_bot()
    archive = -1000000004444
    getattr(bot, stage).side_effect = TelegramBadRequest(
        method=GetChat(chat_id="@publicmusic"), message="Bad Request: chat not found"
    )
    bot.edit_message_caption.return_value = bot.forward_message.return_value
    upload, post_id = await tg.import_post(bot, archive, source())
    assert post_id == 121 and upload.file_id == "audio"
    client.forward_messages.assert_awaited_once()
    assert client.forward_messages.await_args.args[1] == source().post_id
    assert client.forward_messages.await_args.kwargs["silent"]
    assert bot.edit_message_caption.await_args.kwargs["chat_id"] == archive
    client.download_media.assert_not_called()
    bot.delete_message.assert_not_called()


@pytest.mark.parametrize("condition", ["post", "channel", "missing", "replaced", "other_id"])
async def test_session_rechecks_source(monkeypatch, condition):
    client = session_client(monkeypatch)
    ch, msg = sample()
    client.get_entity.side_effect = [ch]
    if condition == "post":
        msg.noforwards = True
    elif condition == "channel":
        ch.noforwards = True
    elif condition == "missing":
        msg = None
    elif condition == "replaced":
        msg.audio.id += 1
    else:
        ch.id += 1
    client.get_messages.return_value = msg
    assert await tg.live.transfer(-1000000004444, source()) is None
    client.forward_messages.assert_not_called()


async def test_cold_session_finds_archive(monkeypatch):
    client = session_client(monkeypatch)
    target = SimpleNamespace(id=4444, broadcast=True, username=None, creator=True)
    archive = -1000000004444
    client.get_entity.side_effect = [sample()[0], ValueError("missing access hash")]

    async def dialogs(**kwargs):
        yield SimpleNamespace(id=archive, entity=target)

    client.iter_dialogs = dialogs
    assert await tg.live.transfer(archive, source()) == 121
    assert client.forward_messages.await_args.args[0] is target


async def test_archive_write_access_required(monkeypatch):
    client = session_client(monkeypatch)
    target = SimpleNamespace(
        id=4444, broadcast=True, username=None, creator=False, admin_rights=None
    )
    client.get_entity.side_effect = [sample()[0], target]
    with pytest.raises(tg.TransferError, match="archive_access"):
        await tg.live.transfer(-1000000004444, source())
    client.forward_messages.assert_not_called()


async def test_no_second_copy_on_network_error(monkeypatch):
    from aiogram.exceptions import TelegramNetworkError
    from aiogram.methods import GetChat

    client = session_client(monkeypatch)
    bot = make_bot()
    bot.forward_message.side_effect = TelegramNetworkError(
        method=GetChat(chat_id="@publicmusic"), message="Request timeout"
    )
    with pytest.raises(TelegramNetworkError):
        await tg.import_post(bot, -1000000004444, source())
    client.forward_messages.assert_not_called()


async def test_failed_archive_confirmation_cleans_up(monkeypatch):
    from aiogram.exceptions import TelegramForbiddenError
    from aiogram.methods import GetChat

    session_client(monkeypatch)
    bot = make_bot()
    bot.get_chat.side_effect = TelegramForbiddenError(
        method=GetChat(chat_id="@publicmusic"), message="Forbidden"
    )
    bot.edit_message_caption.side_effect = TelegramForbiddenError(
        method=GetChat(chat_id=-1000000004444), message="No edit permission"
    )
    with pytest.raises(tg.TransferError, match="archive_edit"):
        await tg.import_post(bot, -1000000004444, source())
    bot.delete_message.assert_awaited_once_with(-1000000004444, 121)


async def test_floodwait_pauses_transfers_and_search(monkeypatch):
    from telethon.errors import FloodWaitError

    client = session_client(monkeypatch)
    client.get_messages.side_effect = FloodWaitError(request=None, capture=60)
    with pytest.raises(tg.TransferError, match="telegram_cooldown"):
        await tg.live.transfer(-1000000004444, source())
    with pytest.raises(tg.TransferError, match="telegram_cooldown"):
        await tg.live.transfer(-1000000004444, source())
    assert await tg.live.search("Ауру") is None
    client.get_messages.assert_awaited_once()
    client.forward_messages.assert_not_called()


@pytest.mark.parametrize("query,artist,title", [
    ("Скриптонит Москва", "Skryptonite", "Москва (Official Music Video)"),
    ("The NBHD — Reflections", "The Neighbourhood", "Reflections [320 kbps]"),
    ("Мияги x Энди Панда Minor", "Miyagi & Andy Panda", "Minor"),
    ("Ауру", "Қайрат Нұртас", "Қайрат Нұртас — Ауру"),
    ("ShapeOfYou", "Ed Sheeran", "Shape of You"),
    ("Minor", "Miyagi", "Minor (feat. Andy Panda)"),
    ("Miyagi & Andy Panda Minor", "Miyagi", "Minor (feat. Andy Panda)"),
])
def test_search_metadata(query, artist, title):
    assert tg.exact_song(query, artist, title)
    ch, msg = sample()
    msg.file.performer, msg.file.title = artist, title
    assert tg.candidate(ch, msg, query) is not None


@pytest.mark.parametrize("version", ["Remix", "Cover", "Live", "Slowed"])
def test_distinct_versions(version):
    assert not tg.exact_song("Minor", "Miyagi", f"Minor ({version})")


def test_file_metadata_fallback():
    ch, msg = sample()
    msg.file.performer = msg.file.title = None
    msg.file.name = "Unknown.mp3"
    assert tg.candidate(ch, msg, "Unknown") is None
    msg.file.name = "Miyagi_&_Andy_Panda_-_Minor.mp3"
    row = tg.candidate(ch, msg, "Minor")
    assert row and row.performer == "Miyagi & Andy Panda" and row.title == "Minor"
    assert tg.candidate(ch, msg, "") == row


def test_rotating_channels():
    assert tg.fallback_handles("Kairat Nurtas Ауру")[0] == "kazamusic2026"
    assert tg.fallback_handles("Мияги Minor")[0] == "miyagi_black"
    channels = (*tg.KZ_CHANNELS, *tg.OTHER_CHANNELS, *tg.FOCUSED_CHANNELS)
    handles = {handle.lower() for handle in channels}
    assert len(channels) == len(handles) == 70
    for artist, group in tg.ARTIST_CHANNELS:
        assert set(group) <= handles
        assert tg.fallback_handles(artist)[0] == group[0]
    for query in ("Жол", "Қаракесек", "Miyagi", "Arctic Monkeys"):
        selection = tg.fallback_handles(query)
        assert set(selection) == handles and len(selection) == 70
    assert tg.fallback_handles("Жол") != tg.fallback_handles("Алматы")


async def test_bounded_channel_lookup():
    visited = []

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(chats=[], messages=[], results=[])

        async def get_entity(self, handle):
            ch, _ = sample()
            ch.username = handle
            return ch

        async def iter_messages(self, peer, **kwargs):
            visited.append((peer.username, kwargs["search"]))
            for item in ():
                yield item

    search = tg.LiveSearch()
    search.client = Client()
    assert not await search.find("Kanye West Home")
    assert visited[0] == ("kanye_west_music_nn", "Home")
    assert len(visited) == tg.CHANNEL_LIMIT


async def test_exact_global_result_still_checks_channels():
    ch, msg = sample()
    msg.file.title = "Ауру (Official Audio)"
    worker = tg.LiveSearch()
    worker.client = AsyncMock(return_value=SimpleNamespace(chats=[ch], messages=[msg], results=[]))
    worker.client.get_entity.side_effect = ValueError("missing")
    rows = await worker.find("Қайрат Нұртас Ауру")
    assert len(rows) == 1
    assert 0 < worker.client.get_entity.await_count <= tg.CHANNEL_LIMIT


def test_original_credit_order():
    assert tg.exact_song("Miyagi Minor feat. Andy Panda", "Miyagi", "Minor (feat. Andy Panda)")


async def test_alternate_spelling_with_m4a_and_no_file_download():
    ch, msg = sample()
    msg.file.performer = None
    msg.file.title = "Люся Чеботина — Солнце Монако"
    msg.audio.mime_type = "audio/mp4"
    queries = []

    class Client:
        async def __call__(self, request):
            if not hasattr(request, "broadcasts_only"):
                return SimpleNamespace(chats=[], results=[])
            queries.append((request.q, request.limit))
            matches = [msg] if request.q.startswith("Люся") else []
            return SimpleNamespace(chats=[ch], messages=matches)

        async def get_entity(self, handle):
            raise ValueError("missing")

    worker = tg.LiveSearch()
    worker.client = Client()
    rows = await worker.find("Lusia Chebotina Солнце Монако")
    assert queries == [
        ("Lusia Chebotina Солнце Монако", 30), ("Люся Чеботина Солнце Монако", 15),
    ]
    assert len(rows) == 1 and rows[0].title == "Солнце Монако"
    bot = make_bot()
    audio = bot.forward_message.return_value.audio
    audio.title, audio.performer, audio.mime_type = msg.file.title, None, "audio/mp4"
    upload, _ = await tg.import_post(bot, -1004444, rows[0])
    assert upload.mime_type == "audio/mp4"
    bot.download.assert_not_called()
    msg.audio.mime_type = "video/mp4"
    assert tg.candidate(ch, msg, "") is None


@pytest.mark.parametrize("query", ["Kendrick", "Kendrick Lamar"])
async def test_artist_search_pages_reuse_cache_without_duplicates(monkeypatch, query):
    from app.infrastructure.cache.music_search import RecentTitles

    monkeypatch.setattr(api, "recent_titles", RecentTitles())
    artist = "Kendrick Lamar"
    assert not tg.exact_song(query, artist, "Money Trees (feat. Jay Rock)")
    assert tg.related_song(query, artist, "Money Trees (feat. Jay Rock)")
    redis = FakeRedis(decode_responses=True)
    session, limiter, music = AsyncMock(), AsyncMock(), AsyncMock()
    music.search.return_value = [SimpleNamespace(performer=artist, title="Money Trees")]
    args = session, limiter, redis, music, query, User(42)
    base = source()
    rows = [
        base.model_copy(update={"performer": artist, "title": f"Song {i}", "document_id": i})
        for i in range(1, 51)
    ]
    local = base.model_copy(update={"performer": artist, "title": "Money Trees"})
    duplicate = rows[0].model_copy(update={"title": "Another caption"})
    lookup = AsyncMock(side_effect=[[local, *rows[:9], duplicate], rows])
    monkeypatch.setattr(tg.live, "search", lookup)
    for count in (9, 29, 49):
        hits = await api.search(*args, limit=count, more=count > 9)
        assert [hit.title for hit in hits] == [row.title for row in rows[:count]]
        assert lookup.await_count == (1 if count == 9 else 2)
    options = lookup.await_args.kwargs
    assert options["expanded"] and options["resume"] and options["artist"] == artist
    assert options["goal"].needed == 20
    await redis.aclose()


async def test_artist_channel_search_uses_audio_tags_without_a_caption():
    from app.domain.music.search import artist_hint

    ch, msg = sample()
    ch.username = "kendricklamarmusics"
    msg.file.performer = "Kendrick Lamar"
    msg.file.title = "N95"
    assert not artist_hint("Kendrick", ["Kendrick Lamar", "Kendrick Other"])
    artist = artist_hint("Kendrick", ["Kendrick Lamar"])
    assert artist == "Kendrick Lamar"

    class Client:
        async def __call__(self, request):
            if hasattr(request, "broadcasts_only"):
                return SimpleNamespace(chats=[], messages=[])
            if request.q == ch.username[:-1]:
                return SimpleNamespace(chats=[ch], results=[SimpleNamespace(channel_id=ch.id)])
            return SimpleNamespace(chats=[], results=[])

        async def get_entity(self, handle):
            raise ValueError("missing")

        async def iter_messages(self, peer, **kwargs):
            assert kwargs["search"] == ""
            yield msg

    search = tg.LiveSearch()
    search.client = Client()
    assert [row.title for row in await search.find("Kendrick", artist=artist)] == ["N95"]


async def test_title_after_artist_search_reuses_recent_song(monkeypatch):
    from app.infrastructure.cache.music_search import RecentTitles

    cache = RecentTitles()
    monkeypatch.setattr(api, "recent_titles", cache)
    redis = FakeRedis(decode_responses=True)
    item = source().model_copy(update={"performer": "Kendrick Lamar", "title": "N95"})
    lookup = AsyncMock(return_value=[item])
    monkeypatch.setattr(tg.live, "search", lookup)
    music = AsyncMock()
    music.search.return_value = []
    args = AsyncMock(), AsyncMock(), redis, music
    user = User(42)
    await api.search(*args, "Kendrick", user)
    hits = await api.search(*args, "N95", User(43))
    assert [hit.title for hit in hits] == ["N95"]
    assert lookup.await_count == 2 and lookup.await_args.kwargs["goal"].needed == 9
    assert not await redis.get(f"qm:hit:42:{hits[0].id}")
    music.search.return_value = [item]
    assert not await api.search(*args, "Kendrick Lamar - N95", user)
    assert lookup.await_count == 3
    await redis.aclose()


def test_recent_titles_bounded_and_expire(monkeypatch):
    from app.infrastructure.cache import music_search

    cache = music_search.RecentTitles(capacity=1)
    track = source().model_copy(update={"title": "Money Trees (feat. Jay Rock)"})
    cache.remember([source(), track])
    assert not cache.matches("Ауру")
    assert cache.matches("Money Trees")
    future = music_search.time.monotonic() + 3601
    monkeypatch.setattr(music_search.time, "monotonic", lambda: future)
    assert not cache.matches("Money Trees")


async def test_cold_title_search_and_continuation_after_empty_global():
    visited = []

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(messages=[], results=[], chats=[])

        async def get_entity(self, handle):
            channel, _ = sample()
            channel.username = handle
            return channel

        async def iter_messages(self, peer, **kwargs):
            visited.append(peer.username)
            if peer.username == "kendricklamarmusics":
                assert kwargs["search"] == "N95"
                _, msg = sample()
                msg.file.title = "N95"
                msg.file.performer = "Kendrick Lamar"
                yield msg

    worker = tg.LiveSearch()
    worker.client = Client()
    goal = tg.SearchGoal(10)
    rows = await worker.find("N95", goal=goal)
    assert [(r.performer, r.title) for r in rows] == [("Kendrick Lamar", "N95")]
    first = set(visited)
    visited.clear()
    await worker.find("N95", resume=True, expanded=True, goal=goal)
    assert 0 < len(visited) <= tg.CHANNEL_LIMIT
    assert not first.intersection(visited)


async def test_title_keeps_searching_after_exact_global_match():
    ch, first = sample()
    _, second = sample()
    second.file.performer = "Another Artist"
    second.audio.id = 123

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(messages=[first], results=[], chats=[ch])

        async def get_entity(self, handle):
            return ch

        async def iter_messages(self, peer, **kwargs):
            yield second

    worker = tg.LiveSearch()
    worker.client = Client()
    rows = await worker.find("Ауру")
    assert {r.performer for r in rows} == {"Қайрат Нұртас", "Another Artist"}


async def test_simultaneous_searches_share_work_not_tokens(monkeypatch):
    import asyncio

    from app.infrastructure.cache.music_queue import SearchQueue

    monkeypatch.setattr(api, "search_queue", SearchQueue())
    redis = FakeRedis(decode_responses=True)
    music, limiter = AsyncMock(), AsyncMock()
    music.search.return_value = []

    async def lookup(*args, **kwargs):
        await asyncio.sleep(0.02)
        return [source()]

    search = AsyncMock(side_effect=lookup)
    monkeypatch.setattr(api.live, "search", search)
    results = await asyncio.gather(*(
        api.search(AsyncMock(), limiter, redis, music, "Cold" if i % 2 else " cold ", User(i))
        for i in range(1, 61)
    ))
    search.assert_awaited_once()
    assert sum(c.args[0] == "source_live:global" for c in limiter.hit.await_args_list) == 1
    assert len({rows[0].id for rows in results}) == 60
    assert await redis.exists(f"qm:hit:1:{results[0][0].id}")
    assert not await redis.exists(f"qm:hit:2:{results[0][0].id}")
    await redis.aclose()


async def test_bounded_fifo_and_cancelled_subscriber():
    import asyncio

    from app.infrastructure.cache.music_queue import SearchQueue
    from app.infrastructure.cache.music_search import SearchPage

    queue = SearchQueue(capacity=3, max_clients=4)
    release = asyncio.Event()
    order = []
    page = SearchPage(rows=[source()])

    async def fetch(name):
        order.append(name)
        await release.wait()
        return page

    def start(name):
        return asyncio.create_task(queue.run(name, False, lambda: fetch(name)))

    active, second, third = start("one"), start("two"), start("three")
    await asyncio.sleep(0)
    assert await start("overflow") is None
    subscriber = start("one")
    await asyncio.sleep(0)
    assert await start("two") is None
    subscriber.cancel()
    with pytest.raises(asyncio.CancelledError):
        await subscriber
    assert order == ["one"]
    release.set()
    assert await asyncio.gather(active, second, third) == [page] * 3
    assert order == ["one", "two", "three"]
    assert await start("four") == page


async def test_search_wait_deadline_and_cancelled_leader():
    import asyncio

    from app.infrastructure.cache.music_queue import SearchQueue

    queue = SearchQueue(wait=0.01)
    entered = asyncio.Event()

    async def hold():
        entered.set()
        await asyncio.Event().wait()

    first = asyncio.create_task(queue.run("one", False, hold))
    await entered.wait()
    shared = asyncio.create_task(queue.run("one", False, hold))
    blocked = AsyncMock()
    assert await queue.run("two", False, blocked) is None
    blocked.assert_not_awaited()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await shared is None
    await queue.run("two", False, blocked)
    blocked.assert_awaited_once()


async def test_cooldown_serves_stale_without_caching_outage(monkeypatch):
    import time

    from app.infrastructure.cache.music_search import SearchPage

    redis = FakeRedis(decode_responses=True)
    music = AsyncMock()
    music.search.return_value = []
    args = AsyncMock(), AsyncMock(), redis, music
    stale = SearchPage(rows=[source()], refreshed=time.time() - 7300)
    await stale.store(redis, "old")
    lookup = AsyncMock(return_value=[])
    monkeypatch.setattr(api.live, "search", lookup)
    monkeypatch.setattr(api.live, "retry_at", time.monotonic() + 45)
    result = await api.search(*args, "old", User(42), more=True, status=True)
    assert result.items[0].title == "Ауру" and 0 < result.retry_after <= 45
    empty = await api.search(*args, "cold", User(43), status=True)
    assert empty.retry_after and not empty.items
    assert not await SearchPage.load(redis, "cold")
    assert await SearchPage.load(redis, "old") == stale
    lookup.assert_not_awaited()
    monkeypatch.setattr(api.live, "retry_at", 0)
    assert not await api.search(*args, "cold", User(43))
    assert not await api.search(*args, "cold", User(44))
    lookup.assert_awaited_once()
    await redis.aclose()


async def test_temporary_failure_does_not_finish_expanded_page(monkeypatch):
    redis = FakeRedis(decode_responses=True)
    music = AsyncMock()
    music.search.return_value = []
    args = AsyncMock(), AsyncMock(), redis, music, "Other", User(42)
    extra = source().model_copy(update={"title": "Second", "document_id": 4321})
    lookup = AsyncMock(side_effect=[[source()], None, [extra]])
    monkeypatch.setattr(api.live, "search", lookup)
    assert len(await api.search(*args)) == 1
    partial = await api.search(*args, more=True, status=True)
    assert partial.retry_after and len(partial.items) == 1
    full = await api.search(*args, more=True, status=True)
    assert not full.retry_after and len(full.items) == 2
    assert len(await api.search(*args, more=True)) == 2
    assert lookup.await_count == 3
    await redis.aclose()


async def test_channel_discovery_cached_per_phrase():
    search = tg.LiveSearch()
    ch, _ = sample()
    search.client = AsyncMock(return_value=SimpleNamespace(
        results=[SimpleNamespace(channel_id=ch.id)], chats=[ch],
    ))
    assert await search.discover("Artist") == [ch]
    assert await search.discover("artist") == [ch]
    search.client.assert_awaited_once()


async def test_search_waits_for_transfer_and_rechecks_cooldown(monkeypatch):
    import asyncio
    import time
    from pathlib import Path

    worker = tg.LiveSearch()
    monkeypatch.setattr(tg, "SESSION", Path(__file__))
    worker.connect = AsyncMock()
    worker.find = AsyncMock(return_value=[source()])
    async with worker.lock:
        waiting = asyncio.create_task(worker.search("cold"))
        await asyncio.sleep(0.02)
        assert not waiting.done()
    assert await waiting == [source()]
    async with worker.lock:
        waiting = asyncio.create_task(worker.search("again"))
        await asyncio.sleep(0.02)
        worker.retry_at = time.monotonic() + 10
    assert await waiting is None
    worker.find.assert_awaited_once()


async def test_flood_wait_after_global_hits_preserves_partial_results():
    from telethon.errors import FloodWaitError

    worker = tg.LiveSearch()
    ch, msg = sample()
    worker.client = AsyncMock(side_effect=[
        SimpleNamespace(messages=[msg], chats=[ch]),
        FloodWaitError(request=None, capture=35),
    ])
    rows = await worker.find("Ауру")
    assert [row.title for row in rows] == ["Ауру"]
    assert 60 <= worker.retry_after <= 61


async def test_global_budget_only_applies_to_cache_misses(monkeypatch):
    redis = FakeRedis(decode_responses=True)
    music = AsyncMock()
    music.search.return_value = []
    limiter = AsyncMock()
    limiter.hit.side_effect = lambda key, *_: key != "source_live:global"
    args = AsyncMock(), limiter, redis, music
    lookup = AsyncMock()
    monkeypatch.setattr(api.live, "search", lookup)
    await api.SearchPage(searched_to=50, rows=[source()]).store(redis, "cached")
    assert len(await api.search(*args, "cached", User(1))) == 1
    assert limiter.hit.await_count == 1
    result = await api.search(*args, "uncached", User(2), status=True)
    assert result.retry_after and not result.items
    with pytest.raises(HTTPException) as error:
        await api.search(*args, "uncached", User(3))
    assert error.value.status_code == 429
    assert "Retry-After" in error.value.headers
    lookup.assert_not_awaited()
    await redis.aclose()


async def test_legacy_mp3_search_and_archive_agree_on_channel_credit():
    ch, msg = sample()
    ch.username = "hit_kz"
    msg.audio.mime_type = "audio/mpeg3"
    msg.file.name = "Абай_Кунанбаев_Ауру_жүрек_соғады_жәй.mp3"
    msg.file.performer = "Телеграм: @hit_kz"
    msg.file.title = "Абай Кунанбаев - Ауру жүрек соғады жәй"
    row = tg.candidate(ch, msg, "Ауру")
    assert row and (row.performer, row.title) == ("Абай Кунанбаев", "Ауру жүрек соғады жәй")
    assert not tg.exact_song("Ауру", row.performer, row.title)
    assert tg.candidate(ch, msg, "Қайрат Нұртас Ауру") is None
    bot = make_bot()
    audio = bot.forward_message.return_value.audio
    audio.title, audio.performer = msg.file.title, msg.file.performer
    audio.file_name, audio.mime_type = msg.file.name, msg.audio.mime_type
    assert await tg.import_post(bot, -1004444, row)
    audio.file_name = msg.file.name = "wrong.exe"
    assert tg.candidate(ch, msg, "Ауру") is None
    assert await tg.import_post(bot, -1004444, row) is None
    bot.delete_message.assert_awaited_once()


async def test_short_query_tries_other_spelling_within_same_channel_budget(monkeypatch):
    from app.infrastructure.telegram import music_budget

    now = 100
    monkeypatch.setattr(music_budget, "time", SimpleNamespace(monotonic=lambda: now))
    calls, scans = [], []

    class Client:
        async def __call__(self, request):
            calls.append(request.q)
            return SimpleNamespace(chats=[], messages=[], results=[])

        async def get_entity(self, handle):
            ch, _ = sample()
            ch.username = handle
            return ch

        async def iter_messages(self, peer, **kwargs):
            needle = kwargs["search"]
            scans.append((peer.username, needle))
            if peer.username == "livemusickz" and needle == "auru":
                _, msg = sample()
                msg.file.title = "A-U-R-U"
                msg.file.performer = "QONYRATBAY FAM"
                yield msg

    worker = tg.LiveSearch()
    worker.client = Client()
    goal = tg.SearchGoal(10)
    assert not await worker.find("Ауру", goal=goal)
    assert calls[:2] == ["Ауру", "auru"] and len(calls) <= 3
    assert ("hit_kz", "Ауру") in scans and len(scans) <= 16
    first = set(scans)
    scans.clear()
    rows = await worker.find("Ауру", resume=True, expanded=True, goal=goal)
    assert not first.intersection(scans) and len(scans) <= 16
    assert [row.title for row in rows] == ["A-U-R-U"]
    scans.clear()
    now += 11
    await worker.find("A-U-R-U")
    assert scans and all(needle == "auru" for _, needle in scans)


@pytest.mark.parametrize(("query", "expected"), [
    ("Ауру", "auru"), ("Жол", "zhol"), ("A-U-R-U", "auru"),
    ("N95", None), ("А", None), ("Сені сүйем", None), ("Shape of You", None),
])
def test_short_spelling_is_bounded(query, expected):
    assert tg.short_title_variant(query) == expected


def aro_sample():
    ch, msg = sample()
    ch.username = "ander_muzykalar_kazaksha"
    msg.audio.id, msg.audio.size = 5231304496201633114, 4305519
    msg.file.performer, msg.file.title, msg.file.duration = "ㅤ", "қыймастық жыры ", 263
    return ch, msg


@pytest.mark.parametrize("replaced", [False, True])
async def test_verified_audio_rechecks_document_before_import(monkeypatch, replaced):
    ch, msg = aro_sample()
    row = tg.candidate(ch, msg, "ARO – Қимастық жыры")
    assert row and row.performer == "ARO" and row.title == "Қимастық жыры"
    client = session_client(monkeypatch)
    archive = SimpleNamespace(id=4444, broadcast=True, username=None, creator=True)
    client.get_entity.side_effect = [ch, archive]
    client.get_messages.return_value = msg
    bot = make_bot()
    post = bot.forward_message.return_value
    post.audio.duration, post.audio.file_size = msg.file.duration, msg.audio.size
    post.audio.title, post.audio.performer = msg.file.title, msg.file.performer
    bot.edit_message_caption.return_value = post
    if replaced:
        msg.audio.id += 1
        assert tg.candidate(ch, msg, "") is None
        assert await tg.import_post(bot, -1000000004444, row) is None
        client.forward_messages.assert_not_awaited()
    else:
        upload, _ = await tg.import_post(bot, -1000000004444, row)
        assert (upload.performer, upload.title) == ("ARO", "Қимастық жыры")
        assert upload.needs_retag
        client.forward_messages.assert_awaited_once()
    bot.forward_message.assert_not_awaited()


async def test_verified_title_and_phrase_search_stay_in_budget(monkeypatch):
    from app.infrastructure.telegram import music_budget

    now = 100
    monkeypatch.setattr(music_budget, "time", SimpleNamespace(monotonic=lambda: now))
    calls = []

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(chats=[], messages=[], results=[])

        async def get_entity(self, handle):
            ch, _ = sample()
            ch.username = handle
            return ch

        async def iter_messages(self, peer, **kwargs):
            calls.append((peer.username, kwargs["search"]))
            if peer.username == "ander_muzykalar_kazaksha" and kwargs["search"] == "қыймастық":
                yield aro_sample()[1]
            if peer.username == "livemusickz" and kwargs["search"] == "Ұмытпа":
                _, msg = sample()
                msg.file.performer, msg.file.title = "Rafa", "Ұмытпа"
                yield msg

    worker = tg.LiveSearch()
    worker.client = Client()
    rows = await worker.find("ARO – Қимастық жыры")
    assert 2 < len(calls) <= tg.CHANNEL_LIMIT and len(rows) == 1
    calls.clear()
    now += 11
    rows = await worker.find("Ұмытпа сені жоқ")
    assert len(calls) <= tg.CHANNEL_LIMIT
    assert [(row.performer, row.title) for row in rows] == [("Rafa", "Ұмытпа")]
    assert not tg.related_song("ARO", "Aaron Smith", "Dancing")
    assert not tg.related_song("ARO", "Dzharo", "Test")
    assert tg.related_song("ARO", "ARO", "Жан жарым")
    assert not tg.title_keyword("ARO — Қимастық жыры")


async def test_phrase_suggestions_are_replaced_by_full_hits(monkeypatch):
    from app.infrastructure.cache.music_search import RecentTitles

    monkeypatch.setattr(api, "recent_titles", RecentTitles())
    redis = FakeRedis(decode_responses=True)
    music = AsyncMock()
    music.search.return_value = []
    query = "Ұмытпа сені жоқ"
    suggestion = source().model_copy(update={"title": "Ұмытпа", "performer": "Rafa"})
    exact = source().model_copy(update={"document_id": 72, "title": query})
    lookup = AsyncMock(side_effect=[[suggestion], [exact]])
    monkeypatch.setattr(api.live, "search", lookup)
    args = AsyncMock(), AsyncMock(), redis, music, query, User(42)
    first = await api.search(*args)
    assert len(first) == 1 and first[0].suggestion
    full = await api.search(*args, more=True)
    assert len(full) == 1 and not full[0].suggestion and full[0].title == query
    await redis.aclose()


@pytest.mark.parametrize("query", ["Band", "Melody", "Band — Melody"])
async def test_sparse_cache_and_index_fill_each_stage(monkeypatch, query):
    from app.infrastructure.cache.music_search import RecentTitles

    redis = FakeRedis(decode_responses=True)
    music = AsyncMock()
    music.search.return_value = [SimpleNamespace(performer="Band", title="Melody")]
    args = AsyncMock(), AsyncMock(), redis, music, query, User(42)
    rows = [
        source().model_copy(update={
            "performer": "Band", "title": f"Melody (Live {i})", "document_id": i,
        }) for i in range(1, 50)
    ]
    page = api.SearchPage(rows=rows[:1])
    await page.store(redis, query)
    monkeypatch.setattr(api, "recent_titles", RecentTitles())
    monkeypatch.setattr(api.music_index, "lookup", AsyncMock(return_value=rows[:2]))
    monkeypatch.setattr(api.index_verifier, "check", AsyncMock(return_value=(rows[1:2], [])))
    lookup = AsyncMock(side_effect=[rows[2:9], rows[9:29], rows[29:49]])
    monkeypatch.setattr(tg.live, "search", lookup)
    for count in (9, 9, 29, 49, 49):
        hits = await api.search(*args, limit=count, more=count > 9)
        assert len({h.title for h in hits}) == len(hits) == count
    goals = [call.kwargs["goal"] for call in lookup.await_args_list]
    assert [goal.needed for goal in goals] == [7, 20, 20]
    assert goals[0].documents == {1, 2}
    stored = await api.SearchPage.load(redis, query)
    assert stored.refreshed == page.refreshed and stored.attempted(50)
    assert rows[1].key not in {r.key for r in stored.rows}
    await redis.aclose()


async def test_full_page_does_not_wait_for_slow_channel():
    import asyncio

    ch, song = sample()
    cancelled = asyncio.Event()
    started = asyncio.Event()

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(messages=[], results=[], chats=[])

        async def get_entity(self, handle):
            return ch

        async def iter_messages(self, peer, **kwargs):
            if not started.is_set():
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
            yield song

    worker = tg.LiveSearch()
    worker.client = Client()
    async with asyncio.timeout(0.5):
        rows = await worker.find("Ауру", goal=tg.SearchGoal(1))
    assert rows and cancelled.is_set()


async def test_budget_windows_and_restart_after_flood(tmp_path, monkeypatch):
    from app.infrastructure.telegram import music_budget

    now = 100
    clock = SimpleNamespace(monotonic=lambda: now, time=lambda: 10000 + now)
    monkeypatch.setattr(music_budget, "time", clock)
    path = tmp_path / "cooldown.json"
    budget = music_budget.MusicBudget(path)
    for _ in range(12):
        assert budget.take()
    assert not budget.take() and budget.wait == 10
    now += 10
    assert all(budget.take() for _ in range(12))
    assert not budget.take() and budget.wait == 50
    now += 50
    assert budget.take()
    await budget.flood(5)
    await budget.flood(12)
    assert not budget.take() and budget.wait == 60
    now += 10
    restored = music_budget.MusicBudget(path)
    restored.restore()
    assert restored.wait == 50 and not restored.take()
    now += 50
    assert restored.slow and all(restored.take() for _ in range(4))
    assert not restored.take()
    await restored.flood(10)
    assert restored.wait == 120
    await restored.flood(24224)
    assert restored.wait == 24224
    now += 24224 + 1800
    assert not restored.slow and restored.take()


async def test_artist_cache_supplies_all_stages_and_title_during_pause(monkeypatch):
    import time

    from app.infrastructure.cache.music_search import RecentTitles

    cache = RecentTitles()
    tracks = [source().model_copy(update={
        "performer": "Kendrick Lamar", "title": f"Track {i}", "document_id": i,
    }) for i in range(1, 51)]
    cache.remember(tracks)
    cache.remember([source().model_copy(update={"indexed": True})])
    assert not cache.matches("Ауру")
    monkeypatch.setattr(api, "recent_titles", cache)
    monkeypatch.setattr(api.live, "retry_at", time.monotonic() + 24224)
    lookup = AsyncMock()
    monkeypatch.setattr(api.live, "search", lookup)
    music = AsyncMock()
    music.search.return_value = []
    async with FakeRedis(decode_responses=True) as redis:
        args = AsyncMock(), AsyncMock(), redis, music
        for n in (10, 30, 50):
            result = await api.search(*args, "Kendrick", User(1), limit=n, more=n > 10, status=True)
            assert len({r.title for r in result.items}) == n and not result.retry_after
        result = await api.search(*args, "Kendrick Lamar — Track 45", User(1), status=True)
        assert [r.title for r in result.items] == ["Track 45"]
        assert result.retry_after > 0
    lookup.assert_not_awaited()


async def test_visited_channels_survive_redis_roundtrip(monkeypatch):
    from app.infrastructure.cache.music_search import RecentTitles

    monkeypatch.setattr(api, "recent_titles", RecentTitles())
    visits = []

    async def scan(q, *, goal, **kwargs):
        visits.append(set(goal.visited))
        goal.visited.add(f"channel{len(visits)}")
        return []

    monkeypatch.setattr(api.live, "search", scan)
    music = AsyncMock()
    music.search.return_value = []
    async with FakeRedis(decode_responses=True) as redis:
        args = AsyncMock(), AsyncMock(), redis, music, "N95", User(1)
        for n in (10, 10, 30, 30, 50, 50, 10):
            assert not await api.search(*args, limit=n, more=n > 10)
    assert visits == [set(), {"channel1"}, {"channel1", "channel2"}]


async def test_cold_then_cached_artist_and_title_with_real_budget(monkeypatch):
    from app.infrastructure.cache.music_search import RecentTitles

    ch, _ = sample()
    ch.username = "kendricklamarmusics"
    songs = []
    for i in range(1, 51):
        _, msg = sample()
        msg.file.performer = "Kendrick Lamar"
        msg.file.title = "N95" if i == 1 else f"Track {i}"
        msg.audio.id = msg.id = i
        songs.append(msg)

    class Client:
        async def __call__(self, request):
            return SimpleNamespace(chats=[ch], results=[], messages=songs[:20])

        async def get_entity(self, name):
            if name == ch.username:
                return ch
            raise ValueError

        async def iter_messages(self, peer, **kwargs):
            for msg in songs[20:]:
                yield msg

    worker = tg.LiveSearch()
    worker.client = Client()
    worker.connect = AsyncMock()
    monkeypatch.setattr(api, "live", worker)
    monkeypatch.setattr(tg, "SESSION", tg.Path(__file__))
    monkeypatch.setattr(api, "recent_titles", RecentTitles())
    music = AsyncMock()
    music.search.return_value = []
    async with FakeRedis(decode_responses=True) as redis:
        args = AsyncMock(), AsyncMock(), redis, music
        for query in ("Kendrick Lamar", "Kendrick"):
            for n in (10, 30, 50):
                result = await api.search(*args, query, User(1), limit=n, more=n > 10, status=True)
                assert len({r.title for r in result.items}) == n and not result.retry_after
        assert worker.connect.await_count == 2
        assert not worker.search_wait
