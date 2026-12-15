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
