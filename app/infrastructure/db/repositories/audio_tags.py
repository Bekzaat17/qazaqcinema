"""Короткая аренда задачи. Во время обмена с Telegram транзакции нет."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.music.track import Track
from app.infrastructure.db.music_models import AudioTagsModel, TrackModel
from app.infrastructure.db.repositories.music import _track_to_domain


@dataclass(frozen=True)
class TagJob:
    track: Track
    staged: dict[str, object] | None
    attempt: int


class TagQueue:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def claim(self) -> TagJob | None:
        now = datetime.now(UTC)
        async with self.session.begin():
            row = (await self.session.execute(
                select(AudioTagsModel, TrackModel)
                .join(TrackModel, TrackModel.id == AudioTagsModel.track_id)
                .where(AudioTagsModel.due <= now, TrackModel.is_hidden.is_(False))
                .order_by(AudioTagsModel.due, AudioTagsModel.track_id.desc())
                .limit(1).with_for_update(skip_locked=True)
            )).first()
            if row is None:
                return None
            item, track = row
            item.attempts += 1
            item.due = (
                now + timedelta(minutes=10 * item.attempts) if item.attempts < 3 else None
            )
            return TagJob(_track_to_domain(track), item.staged, item.attempts)

    async def finish(
        self, job: TagJob, post: int, file_id: str, unique_id: str, size: int, mime: str | None,
    ) -> bool:
        track = job.track
        async with self.session.begin():
            changed = await self.session.scalar(
                update(TrackModel).where(
                    TrackModel.id == track.id, TrackModel.is_hidden.is_(False),
                    TrackModel.title == track.title, TrackModel.performer == track.performer,
                    TrackModel.telegram_file_id == track.telegram_file_id,
                    TrackModel.archive_message_id == track.archive_message_id,
                ).values(
                    telegram_file_id=file_id, archive_message_id=post,
                    file_size=size, mime_type=mime or track.mime_type,
                ).returning(TrackModel.id)
            )
            if changed is None:
                return False
            await self.session.execute(
                update(AudioTagsModel).where(AudioTagsModel.track_id == changed)
                .values(due=None, delivery_id=unique_id, staged=None)
            )
            return True
