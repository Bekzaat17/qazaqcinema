from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.domain.music.track import Track
from app.infrastructure.db.music_models import AudioTagsModel
from app.infrastructure.db.repositories.audio_tags import TagJob, TagQueue
from app.infrastructure.db.repositories.music import PgTrackRepository
from app.infrastructure.scheduler import build_scheduler
from app.infrastructure.telegram.audio_tags import filename, retag
from app.infrastructure.telegram.tag_worker import MAX_SIZE, TagWorker
from sqlalchemy.ext.asyncio import AsyncSession


def aro() -> Track:
    return Track(
        id=768, performer="ARO", title="Қимастық жыры", duration_sec=263,
        telegram_file_id="original", file_unique_id="first", file_size=4305519,
        archive_message_id=776, uploader_id=17, needs_retag=True,
    )


def test_limits_and_filename():
    job = build_scheduler(AsyncMock()).get_job("music_tags")
    assert job.coalesce and job.max_instances == 1 and job.trigger.interval.total_seconds() == 120
    assert filename("ARO", "Қимастық жыры", ".mp3") == "ARO — Қимастық жыры.mp3"
    assert "/" not in filename("a/b", "c", ".mp3")


def test_mp3_tags_preserve_audio(tmp_path):
    from mutagen.mp3 import EasyMP3

    path = tmp_path / "track.mp3"
    frames = (b"\xff\xfb\x90\x00" + bytes(413)) * 16
    path.write_bytes(frames)
    retag(path, "ARO", "Қимастық жыры")
    assert path.read_bytes().endswith(frames)
    assert EasyMP3(path)["title"] == ["Қимастық жыры"]
    assert EasyMP3(path)["artist"] == ["ARO"]


@pytest.mark.parametrize("error", ["archive", "artist", "size", "duration", None])
async def test_mac_activation_does_not_redownload(error):
    queue, bot = AsyncMock(), AsyncMock()
    worker = TagWorker(queue, bot, SimpleNamespace(bot=SimpleNamespace(music_channel_id=-1001)))
    binding = "-1001:768:776:ARO:Қимастық жыры:263"
    staged = {"post": 777, "size": 4305519, "key": hashlib.sha256(binding.encode()).hexdigest()}
    queue.claim.return_value = TagJob(aro(), staged, 1)
    if error == "archive":
        worker.archive = -1002
    bot.edit_message_caption.return_value = SimpleNamespace(
        message_id=777, chat=SimpleNamespace(id=-1001),
        audio=SimpleNamespace(
            performer="Aaron Smith" if error == "artist" else "ARO", title="Қимастық жыры",
            file_size=1 if error == "size" else 4305519,
            duration=255 if error == "duration" else 263,
            file_id="new", file_unique_id="second", mime_type="audio/mpeg",
        ),
    )
    await worker.run()
    bot.get_file.assert_not_called()
    bot.send_audio.assert_not_called()
    if error:
        queue.finish.assert_not_called()
    else:
        queue.finish.assert_awaited_once()
    if error == "archive":
        bot.edit_message_caption.assert_not_called()


async def test_large_files_do_not_reach_download():
    queue, bot = AsyncMock(), AsyncMock()
    track = aro()
    track.file_size = MAX_SIZE + 1
    queue.claim.return_value = TagJob(track, None, 1)
    await TagWorker(queue, bot, SimpleNamespace(bot=SimpleNamespace(music_channel_id=-1))).run()
    bot.get_file.assert_not_called()
    queue.finish.assert_not_called()


@pytest.mark.parametrize("rename", [True, False])
async def test_queue_preserves_identity_and_rejects_stale_file(session: AsyncSession, rename):
    repo, queue = PgTrackRepository(session), TagQueue(session)
    track = await repo.add(aro())
    await session.commit()
    job = await queue.claim()
    assert job and job.track.id == track.id
    assert await queue.claim() is None
    if rename:
        await repo.rename(track.id, "Changed", "ARO")
    applied = await queue.finish(job, 777, "new", "second", 4305519, "audio/mpeg")
    assert applied != rename
    assert (await repo.by_unique_id("first")).id == track.id
    if rename:
        assert (await repo.get(track.id)).telegram_file_id == "original"
        await session.commit()
        assert (await queue.claim()).track.title == "Changed"
    else:
        assert (await repo.by_unique_id("second")).id == track.id
        assert (await repo.get(track.id)).telegram_file_id == "new"


async def test_retry_ends_after_three_attempts(session: AsyncSession):
    track = await PgTrackRepository(session).add(aro())
    queue = TagQueue(session)
    for attempt in (1, 2, 3):
        item = await session.get(AudioTagsModel, track.id)
        item.due = datetime.now(UTC)
        await session.commit()
        assert (await queue.claim()).attempt == attempt
        assert await queue.claim() is None
    assert item.due is None


async def test_new_file_silent_upload_and_cleanup():
    import sys

    from mutagen.mp3 import EasyMP3

    if sys.platform != "linux":
        pytest.skip("Linux resource limits")
    queue, bot = AsyncMock(), AsyncMock()
    track = aro()
    frames = (b"\xff\xfb\x90\x00" + bytes(413)) * 16
    track.file_size = len(frames)
    queue.claim.return_value = TagJob(track, None, 1)
    bot.get_file.return_value = SimpleNamespace(file_path="source", file_size=len(frames))

    def download(source, destination, timeout):
        destination.write_bytes(frames)

    def send(channel, file, **options):
        assert options["disable_notification"]
        assert file.path.read_bytes().endswith(frames)
        assert EasyMP3(file.path)["artist"] == ["ARO"]
        return SimpleNamespace(
            chat=SimpleNamespace(id=channel), message_id=777,
            audio=SimpleNamespace(
                file_size=file.path.stat().st_size, title=options["title"],
                performer=options["performer"], duration=options["duration"],
                file_id="new", file_unique_id="second", mime_type="audio/mpeg",
            ),
        )

    bot.download_file.side_effect = download
    bot.send_audio.side_effect = send
    await TagWorker(queue, bot, SimpleNamespace(bot=SimpleNamespace(music_channel_id=-1))).run()
    queue.finish.assert_awaited_once()
    assert not bot.send_audio.call_args.args[1].path.exists()


async def test_migration_limits_activation_to_original_post(session: AsyncSession):
    from importlib import import_module

    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import text

    migration = import_module("migrations.versions.20261221_music_audio_tags")

    def check(conn):
        conn.execute(text("CREATE SCHEMA retag_test"))
        conn.execute(text("SET LOCAL search_path TO retag_test"))
        conn.execute(text("""
            CREATE TABLE tracks (
                id integer PRIMARY KEY, archive_message_id bigint, is_hidden boolean
            )
        """))
        conn.execute(text("""
            INSERT INTO tracks VALUES (768, 776, false), (726, 1, false), (605, 611, true)
        """))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            result = conn.execute(text("SELECT track_id, staged FROM music_audio_tags")).one()
            assert result.track_id == 768 and result.staged["post"] == 777
            migration.downgrade()

    try:
        await (await session.connection()).run_sync(check)
    finally:
        await session.rollback()
