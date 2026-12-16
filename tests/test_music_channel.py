from aiogram.types import Message
from app.bot.handlers.music import channel_upload, router
from app.config.music import CHART_KEYS, CHART_MIXES
from app.config.settings import AppConfig


def test_channel_import(monkeypatch) -> None:
    monkeypatch.setenv("BOT_MUSIC_SOURCE_IDS", "-10042,-10043")
    monkeypatch.setenv("BOT_MUSIC_IMPORT_USER_ID", "42")
    monkeypatch.setenv("BOT_ADMIN_USER_IDS", "42")
    config = AppConfig()
    assert "channel_post" in router.resolve_used_update_types()
    assert len(CHART_KEYS) == 1000
    assert [m.size for m in CHART_MIXES] == [200, 147, 653]
    post = Message.model_validate({
        "message_id": 1, "date": 1700000000, "chat": {"id": -10042, "type": "channel"},
        "audio": {"file_id": "a", "file_unique_id": "b", "duration": 210,
                  "performer": "Sadraddin", "title": "Аэропорт"},
    })
    assert channel_upload(post, config) is not None
    protected = post.model_copy(update={"has_protected_content": True})
    assert channel_upload(protected, config) is None
    assert post.audio is not None
    unknown = post.audio.model_copy(update={"title": "unknown"})
    assert channel_upload(post.model_copy(update={"audio": unknown}), config) is None
    config.bot.music_channel_id = -10042
    assert channel_upload(post, config) is None
    config.bot.music_channel_id = 0
    config.bot.music_import_user_id = 43
    assert channel_upload(post, config) is None
    config.bot.music_import_user_id = 42
    config.bot.music_source_ids = []
    assert channel_upload(post, config) is None


async def test_import_reaction(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.bot.handlers.music import IngestOutcome, IngestResult, _confirm_audio, _upload

    react = AsyncMock()
    answer = AsyncMock()
    monkeypatch.setattr(Message, "react", react)
    monkeypatch.setattr(Message, "answer", answer)
    message = Message.model_validate({
        "message_id": 1, "date": 1700000000, "chat": {"id": 42, "type": "private"},
        "from": {"id": 42, "first_name": "A", "is_bot": False},
        "audio": {"file_id": "a", "file_unique_id": "b", "duration": 210,
                  "file_name": "qazaqmusic-import.mp3"},
    })
    upload = _upload(message)
    for outcome in [IngestOutcome.ADDED, IngestOutcome.EXISTING]:
        result = IngestResult(outcome)
        await _confirm_audio(message, AppConfig(), result, upload, AsyncMock())
        assert react.await_args.args[0][0].emoji == "👍"
    assert react.await_count == 2
    answer.assert_not_awaited()
    result = IngestResult(IngestOutcome.NOT_MUSIC)
    await _confirm_audio(message, AppConfig(), result, upload, AsyncMock())
    answer.assert_awaited_once()
    upload = _upload(message.model_copy(update={
        "audio": message.audio.model_copy(update={"file_name": "song.mp3"})
    }))
    track = SimpleNamespace(id=1, performer="A", title="B")
    result = IngestResult(IngestOutcome.ADDED, track)
    await _confirm_audio(message, AppConfig(), result, upload, AsyncMock())
    assert answer.await_count == 2
    assert react.await_count == 2


async def test_direct_archive(monkeypatch):
    from unittest.mock import AsyncMock

    from app.bot.handlers.music import IngestOutcome, IngestResult, _archive_import

    monkeypatch.setenv("BOT_MUSIC_CHANNEL_ID", "-10042")
    monkeypatch.setenv("BOT_MUSIC_IMPORT_USER_ID", "0")
    monkeypatch.setenv("BOT_ADMIN_USER_IDS", "42")
    config = AppConfig()
    post = Message.model_validate({
        "message_id": 99, "date": 1700000000, "chat": {"id": -10042, "type": "channel"},
        "caption": "#qzimport",
        "audio": {"file_id": "a", "file_unique_id": "b", "duration": 210,
                  "file_name": "qazaqmusic-import.mp3",
                  "performer": "Sadraddin", "title": "Аэропорт"},
    })
    edit = AsyncMock()
    monkeypatch.setattr(Message, "edit_caption", edit)
    users, catalog, limiter = AsyncMock(), AsyncMock(), AsyncMock()
    catalog.ingest.return_value = IngestResult(IngestOutcome.ADDED)
    await _archive_import(post, config, users, catalog, limiter)
    assert catalog.ingest.await_args.kwargs == {"archive_id": 99}
    assert catalog.ingest.await_args.args[1] == 42
    assert edit.await_args.kwargs["caption"].endswith("#u42 #qzok")
    for caption in (None, "A — B\n#u42", "#u42 #qzok"):
        await _archive_import(post.model_copy(update={"caption": caption}),
                              config, users, catalog, limiter)
    edit.assert_awaited_once()
    limiter.hit.return_value = False
    await _archive_import(post, config, users, catalog, limiter)
    assert edit.await_args.kwargs["caption"].endswith("#qzerror limit")
    catalog.ingest.assert_awaited_once()
