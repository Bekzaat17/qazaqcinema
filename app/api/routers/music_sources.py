"""Короткоживущие результаты поиска. В запросе добавления клиент передаёт только ID."""
import logging
import secrets
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.api.deps.rate_limit import rate_limit
from app.api.schemas.music import TrackOut
from app.application.ports.lock import Lock
from app.application.ports.music import TrackRepository
from app.application.ports.rate_limit import RateLimiter
from app.application.services.music_catalog_service import IngestOutcome, MusicCatalogService
from app.application.services.music_library_service import MusicLibraryService
from app.config.settings import AppConfig
from app.domain.entities.user import User
from app.domain.music.search import (
    artist_hint,
    exact_song,
    fold,
    related_song,
    title_match,
)
from app.domain.music.track import track_key
from app.infrastructure.cache.music_index import music_index
from app.infrastructure.cache.music_queue import search_queue
from app.infrastructure.cache.music_search import SearchPage, recent_titles, unique_sources
from app.infrastructure.telegram.live_music import (
    RESULT_LIMIT,
    SearchGoal,
    Source,
    TransferError,
    discard_copy,
    import_post,
    live,
)
from app.infrastructure.telegram.music_availability import IndexVerifier

index_verifier = IndexVerifier(live)
router = APIRouter(prefix="/api/music/external", tags=["music"], route_class=DishkaRoute)


class Hit(BaseModel):
    id: str
    performer: str
    title: str
    duration_sec: int
    size: int
    suggestion: bool = False


class SearchResult(BaseModel):
    items: list[Hit]
    retry_after: int = 0


@router.get("", dependencies=[Depends(rate_limit(90, 60, "source_search"))])
async def search(
    session: FromDishka[AsyncSession], limiter: FromDishka[RateLimiter],
    redis: FromDishka[Redis], music: FromDishka[MusicCatalogService],
    q: str = Query(min_length=3, max_length=120), user: User = Depends(get_current_user),
    limit: int = 10, more: bool = False, status: bool = False,
) -> list[Hit] | SearchResult:
    limit = max(1, min(limit, 50))
    query = " ".join(q.split())
    if len(fold(query)) < 3:
        return SearchResult(items=[]) if status else []
    if not await limiter.hit(f"source_read:{user.telegram_id}", 15, 60):
        raise HTTPException(429, "too_many_requests", headers={"Retry-After": "60"})
    local = await music.search(query, 50, 0)
    await session.commit()
    local_keys = {track_key(t.performer, t.title) for t in local}
    local_matches = {
        track_key(t.performer, t.title) for t in local if related_song(query, t.performer, t.title)
    }
    # limit — сколько осталось до общей цели после выдачи локальных результатов.
    stage = 10 if not more else (30 if len(local_matches) + limit <= 30 else 50)
    cached = await SearchPage.load(redis, query)
    page = cached if cached and cached.fresh else None
    recent = [row for row in recent_titles.matches(query) if row.key not in local_keys]
    indexed: list[Source] = []

    def combined(current: SearchPage | None) -> list[Source]:
        base = current.visible(local_keys) if current else []
        return unique_sources([*base, *recent, *indexed])

    def remaining(rows: list[Source]) -> int:
        return limit - sum(related_song(query, r.performer, r.title) for r in rows)

    known = combined(page)
    needed = remaining(known)
    if needed > 0:
        seen = local_keys | {row.key for row in known}
        documents = {row.document_id for row in known if row.document_id}
        candidates = [
            r for r in await music_index.lookup(query)
            if r.key not in seen and r.document_id not in documents
        ]
        # Сначала разные песни, затем резервные копии на случай удаления поста.
        primary = unique_sources(candidates)
        posts = {(row.channel_id, row.post_id) for row in primary}
        backups = [r for r in candidates if (r.channel_id, r.post_id) not in posts]
        indexed, removed = await index_verifier.check((primary + backups)[:needed + 6], needed)
        await music_index.discard_many(removed)
        if indexed:
            known = unique_sources([*known, *indexed])
            needed = remaining(known)

    async def refresh() -> SearchPage | None:
        # Повторная проверка после ожидания общей очереди.
        current = await SearchPage.load(redis, query)
        previous = current if current and current.fresh else None
        found = combined(previous)
        missing = remaining(found)
        if missing <= 0 or (previous and previous.attempted(stage)):
            return previous
        if live.search_wait or not await limiter.hit("source_live:global", 10, 60):
            return None
        artist = artist_hint(query, [track.performer for track in local])
        if not artist:
            artist = next((
                t.performer for t in local if title_match(query, t.performer, t.title)
            ), "")
        goal = SearchGoal(
            missing, frozenset(local_keys | {r.key for r in found}),
            frozenset(r.document_id for r in found if r.document_id),
            visited=set(previous.visited) if previous else set(),
        )
        rows = await live.search(
            query, expanded=more, resume=bool(previous),
            artist=artist, goal=goal,
        )
        if rows is None:
            return None
        recent_titles.remember(unique_sources(rows))
        # Индекс не попадает в долгий кеш: ему нужна отдельная проверка через 5 минут.
        earlier = previous.visible(local_keys) if previous else []
        merged = unique_sources([*earlier, *rows])
        matches = [r for r in merged if related_song(query, r.performer, r.title)]
        updated = SearchPage(
            rows=(matches or merged)[:RESULT_LIMIT],
            searched_to=stage if not live.retry_after else 0,
            visited=goal.visited,
        )
        # Добор не должен бесконечно продлевать свежесть исходной страницы.
        if previous and earlier:
            updated.refreshed = previous.refreshed
        await updated.store(redis, query)
        return updated

    retry_after = 0
    if needed > 0 and not (page and page.attempted(stage)):
        updated = None if live.search_wait else await search_queue.run(query, stage, refresh)
        if updated is None:
            page = page or cached
            retry_after = live.search_wait or 6
        else:
            page = updated
            retry_after = live.retry_after
        known = combined(page)
    if retry_after and remaining(known) <= 0:
        retry_after = 0
    visible = known
    strong = [row for row in visible if related_song(query, row.performer, row.title)]
    strong.sort(key=lambda row: not exact_song(query, row.performer, row.title))
    # Не смешиваем частичную выдачу с полными совпадениями из предыдущих страниц.
    if strong:
        visible = strong
    elif local_matches:
        visible = []
    hits = []
    async with redis.pipeline(transaction=False) as pipe:
        for source in visible[:limit]:
            uid = secrets.token_hex(16)
            pipe.set(f"qm:hit:{user.telegram_id}:{uid}", source.model_dump_json(), ex=600)
            hits.append(Hit(id=uid, suggestion=not strong, **source.model_dump()))
        await pipe.execute()
    if status:
        return SearchResult(items=hits, retry_after=retry_after)
    if retry_after and not hits:
        raise HTTPException(429, "search_busy", headers={"Retry-After": str(retry_after)})
    return hits


@router.post("/{uid}/add", dependencies=[Depends(rate_limit(30, 60, "source_import"))])
async def add(
    uid: str, redis: FromDishka[Redis], config: FromDishka[AppConfig],
    session: FromDishka[AsyncSession],
    limiter: FromDishka[RateLimiter], lock: FromDishka[Lock], bot: FromDishka[Bot],
    tracks: FromDishka[TrackRepository], library: FromDishka[MusicLibraryService],
    music: FromDishka[MusicCatalogService], user: User = Depends(get_current_user),
) -> TrackOut:
    now = datetime.now(UTC)
    if len(uid) != 32 or not await limiter.hit(f"source_add:{user.telegram_id}", 8, 60):
        raise HTTPException(429, "too_many_requests")
    raw = await redis.get(f"qm:hit:{user.telegram_id}:{uid}")
    if not raw:
        raise HTTPException(404, "source_expired")
    source = Source.model_validate_json(raw)
    existing = await tracks.find_duplicate(source.key, source.duration_sec)
    if existing and existing.id is not None:
        if not await library.save(user.telegram_id, existing.id, now):
            raise HTTPException(404, "track_not_found")
        await music.close_requests(existing, now)
        return TrackOut.from_domain(existing)
    if not await lock.acquire(f"source_add:{source.key}", 45):
        raise HTTPException(409, "import_busy")
    if not await limiter.hit(f"music_upload:{user.telegram_id}", 300, 86400):
        raise HTTPException(429, "upload_limit")
    archive = config.bot.music_channel_id
    # Не удерживаем соединение с БД во время сетевого запроса в Telegram.
    await session.commit()
    try:
        imported = await import_post(bot, archive, source)
    except TransferError as exc:
        code = str(exc)
        logging.getLogger(__name__).warning("Не удалось добавить аудио (%s)", code)
        raise HTTPException(429 if code == "telegram_cooldown" else 502, code) from exc
    except TelegramRetryAfter as exc:
        raise HTTPException(
            429, "telegram_cooldown", headers={"Retry-After": str(exc.retry_after)}
        ) from exc
    except TelegramAPIError as exc:
        logging.getLogger(__name__).warning("Bot API при импорте (%s)", type(exc).__name__)
        raise HTTPException(503, "telegram_unavailable") from exc
    if not imported:
        if source.indexed:
            await music_index.discard(source)
        raise HTTPException(410, "source_changed")
    upload, post_id = imported
    result = await music.ingest(upload, user.telegram_id, now, archive_id=post_id)
    if result.outcome != IngestOutcome.ADDED:
        await discard_copy(bot, archive, post_id)
    if result.outcome not in (IngestOutcome.ADDED, IngestOutcome.EXISTING) or not result.track:
        raise HTTPException(410, "track_unavailable")
    return TrackOut.from_domain(result.track)
