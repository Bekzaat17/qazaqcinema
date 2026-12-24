"""Каталог фильмов для Web App."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import TypeAdapter

from app.api.deps.auth import get_current_user
from app.api.deps.rate_limit import rate_limit
from app.api.schemas.movie import (
    CatalogHomeOut,
    CategoryCountOut,
    MovieOut,
    MoviePageOut,
    MovieSearchOut,
    PlayOut,
    ShelfOut,
)
from app.application.ports.catalog_cache import CatalogCache
from app.application.ports.repositories import SortDir, SortField
from app.application.services.catalog_service import CatalogService
from app.application.services.playback_service import PlaybackOutcome, PlaybackService
from app.application.services.referral_service import ReferralService
from app.domain.catalog.daily import day_index
from app.domain.catalog.search import suggestion
from app.domain.entities.user import User

# Казахские подписи полок главной (presentation — сервис отдаёт только ключи fresh/popular).
_SHELF_TITLES = {"fresh": "Жаңа түскен", "popular": "Танымал"}

# TTL кэша каталога (данные — политика кэша здесь; адаптер лишь исполняет). Главная и чипы
# меняются только на /add → живут долго; браузинг — много комбинаций и «по просмотрам» дрейфует
# с play_count → короткий TTL (бьёт и по объёму ключей, и по устареванию сортировки).
_HOME_TTL = 600
_CATEGORIES_TTL = 600
_BROWSE_TTL = 60
_CATEGORIES_ADAPTER = TypeAdapter(list[CategoryCountOut])

# Три кэширующих роута ниже отдают сырой `Response` (готовый JSON из Redis — чтобы на хите
# не пересериализовывать). У таких роутов `response_model` НАДО задавать явно: без него
# FastAPI выводит модель ответа из возвращаемого типа, а `from __future__ import annotations`
# + обёртка DishkaRoute оставляют его строкой `'Response'`, которую pydantic развернуть уже
# не может → падала генерация схемы (`/openapi.json` и `/docs` отдавали 500, сам API работал).
# Явная модель этот вывод отключает и заодно документирует, что реально приходит клиенту.
# На рантайм не влияет: FastAPI возвращает готовый `Response` как есть, без валидации.

# Rate-limit (данные — крутить здесь): анти-скрейп каталога/поиска/просмотра на IP.
# Щедро (≈10 rps/IP): останавливает выкачку тысяч id, но не мешает живому юзеру и не
# бьёт по общему CGNAT-IP мобильной сети. Покрывает и /play (лежит в этом роутере).
_rate_limited = Depends(rate_limit(limit=100, window_seconds=10, scope="catalog"))

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/movies",
    tags=["catalog"],
    route_class=DishkaRoute,
    dependencies=[_rate_limited],
)


@router.get("", response_model=MoviePageOut)
async def browse_movies(
    cache: FromDishka[CatalogCache],
    catalog: FromDishka[CatalogService],
    _user: User = Depends(get_current_user),
    categories: str | None = None,
    sort: SortField = "rating",
    direction: SortDir = "desc",
    page: int = 1,
    limit: int = 24,
) -> Response:
    """Страница каталога: мультифильтр `?categories=a,b`, сортировка, пагинация.

    Cache-aside (Redis, короткий TTL): ключ детерминирован по параметрам (категории дедупим и
    сортируем — порядок не влияет). Хит → сырой JSON; промах → БД + кэш. Клампы page/limit — в
    сервисе; сорт-поле/направление — Literal (422 на мусор). Корень префикса `/api/movies`.

    Сортировка по умолчанию — рейтинг (то же, что открыто в Mini App): каталог без
    параметров должен показывать лучшее, а не последнее залитое. Фильмы без оценки
    уходят в конец (`nulls_last` в репозитории).
    """
    selected = sorted({c for c in categories.split(",") if c}) if categories else []
    key = f"browse:{','.join(selected) or 'all'}:{sort}:{direction}:{page}:{limit}"
    cached = await cache.get(key)
    if cached is not None:
        return Response(content=cached, media_type="application/json")
    result = await catalog.browse(
        categories=selected, sort=sort, direction=direction, page=page, limit=limit
    )
    payload = MoviePageOut(
        items=[MovieOut.from_domain(movie) for movie in result.items],
        total=result.total,
        page=result.page,
        limit=result.limit,
        has_more=result.has_more,
    )
    body = payload.model_dump_json()
    await cache.set(key, body, _BROWSE_TTL)
    return Response(content=body, media_type="application/json")


@router.get("/search", response_model=list[MovieOut] | MovieSearchOut)
async def search_movies(
    catalog: FromDishka[CatalogService],
    q: str = Query(..., max_length=100),
    _user: User = Depends(get_current_user),
    with_hint: bool = False,
) -> list[MovieOut] | MovieSearchOut:
    movies = await catalog.search_movies(q)
    items = [MovieOut.from_domain(movie) for movie in movies]
    if with_hint:
        hint = suggestion(q.strip(), movies)
        return MovieSearchOut(items=items, suggestion=hint.label if hint else None)
    return items


@router.get("/home", response_model=CatalogHomeOut)
async def catalog_home(
    cache: FromDishka[CatalogCache],
    catalog: FromDishka[CatalogService],
    _user: User = Depends(get_current_user),
) -> Response:
    """Главный экран одним ответом (hero + готовые полки), cache-aside.

    Хит — отдаём готовый JSON из Redis; промах — собираем из БД (полки уже ограничены N
    на бэке), кладём в кэш. Инвалидируется при `/add`. Определён ДО `/{movie_id}`.
    Отдаём сырой `Response`, чтобы на хите не пересериализовывать кэш.

    В ключе — номер МЕСТНЫХ суток (`daily.day_index`, Asia/Almaty): hero = фильм дня и
    меняется в местную полночь, а без этого смена ждала бы TTL (до 10 минут «вчерашней»
    главной). Считать день по UTC нельзя — ключ переключался бы в 05:00 по Казахстану,
    расходясь с тем, что пускает `PlaybackService`. Живых ключей максимум два — вчерашний
    добивает свой TTL и уходит сам.
    """
    now = datetime.now(UTC)
    key = f"home:{day_index(now)}"
    cached = await cache.get(key)
    if cached is not None:
        return Response(content=cached, media_type="application/json")
    home = await catalog.home(now)
    payload = CatalogHomeOut(
        hero=MovieOut.from_domain(home.hero) if home.hero is not None else None,
        hero_free_until=home.free_until,
        shelves=[
            ShelfOut(
                key=shelf.key,
                title=_SHELF_TITLES.get(shelf.key, shelf.key),
                movies=[MovieOut.from_domain(movie) for movie in shelf.movies],
            )
            for shelf in home.shelves
        ],
    )
    body = payload.model_dump_json()
    await cache.set(key, body, _HOME_TTL)
    return Response(content=body, media_type="application/json")


@router.get("/categories", response_model=list[CategoryCountOut])
async def list_categories(
    cache: FromDishka[CatalogCache],
    catalog: FromDishka[CatalogService],
    _user: User = Depends(get_current_user),
) -> Response:
    """Непустые категории со счётчиками для чипов (cache-aside). ДО `/{movie_id}`."""
    cached = await cache.get("categories")
    if cached is not None:
        return Response(content=cached, media_type="application/json")
    items = [
        CategoryCountOut(slug=slug, count=count)
        for slug, count in await catalog.category_counts()
    ]
    body = _CATEGORIES_ADAPTER.dump_json(items)
    await cache.set("categories", body.decode(), _CATEGORIES_TTL)
    return Response(content=body, media_type="application/json")


@router.get("/{movie_id}", response_model=MovieOut)
async def get_movie(
    movie_id: int,
    catalog: FromDishka[CatalogService],
    _user: User = Depends(get_current_user),
) -> MovieOut:
    movie = await catalog.get_movie(movie_id)
    if movie is None:
        raise HTTPException(status_code=404, detail="movie not found")
    return MovieOut.from_domain(movie)


@router.post("/{movie_id}/play", response_model=PlayOut)
async def play_movie(
    movie_id: int,
    playback: FromDishka[PlaybackService],
    referrals: FromDishka[ReferralService],
    use_weekly_pick: bool = Query(
        False,
        description="Потратить недельный бесплатный выбор (юзер подтвердил в шторке)",
    ),
    user: User = Depends(get_current_user),
) -> PlayOut:
    """Отправить защищённое видео в личку с ботом (protect_content).

    Видео уходит в Telegram-чат пользователя, НЕ через HTTP: API лишь триггерит отправку
    после initData-гейта. `telegram_file_id` наружу не отдаётся.

    `use_weekly_pick` — явное согласие потратить недельный выбор. Флаг обязателен потому,
    что выбор один на неделю: без него он сгорал бы от случайного перехода (deep-link на
    фильм), и человек узнал бы о нём, только потеряв.
    """
    now = datetime.now(UTC)
    outcome = await playback.deliver(user, movie_id, now, use_weekly_pick=use_weekly_pick)
    if outcome is PlaybackOutcome.NEED_CHANNEL:
        # Тоже 403, но с другим detail: фронт показывает не пэйволл, а «подпишитесь на
        # канал» с кнопкой и «Тексеру». Продавать человеку то, что он может получить
        # бесплатно в одно действие, — верный способ не получить ни подписки, ни денег.
        raise HTTPException(status_code=403, detail="need_channel")
    if outcome is PlaybackOutcome.NO_ACCESS:
        raise HTTPException(status_code=403, detail="no_access")
    if outcome is PlaybackOutcome.NOT_FOUND:
        raise HTTPException(status_code=404, detail="movie not found")
    if outcome is PlaybackOutcome.BOT_BLOCKED:
        # Подписчик не открыл чат с ботом → бот не может доставить видео. Не 500 —
        # понятный код, фронт просит открыть бота и повторить.
        raise HTTPException(status_code=409, detail="bot_unreachable")
    if outcome is PlaybackOutcome.TRY_LATER:
        # Telegram не принял отправку сейчас (флуд-лимит на всплеске из канала, сеть,
        # 5xx). 503, а не 500: это не поломка, а «повторите» — и фронт скажет ровно так,
        # вместо общего «қате шықты», после которого человек жал снова и только усугублял
        # лимит. `Retry-After` — стандартный способ назвать паузу, если клиент её читает.
        raise HTTPException(
            status_code=503, detail="try_later", headers={"Retry-After": "5"}
        )
    # Первый просмотр приглашённого — награда обоим. Видео уже ушло: сбой награды не
    # должен превращать удачную выдачу в ошибку на экране.
    try:
        await referrals.reward_first_play(user.telegram_id, now)
    except Exception:
        logger.exception("Не удалось выдать награду за приглашение юзеру %s", user.telegram_id)
    return PlayOut(
        status="sent",
        gift=outcome is PlaybackOutcome.GIFT_DELIVERED,
        daily=outcome is PlaybackOutcome.DAILY_DELIVERED,
    )
