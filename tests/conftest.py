from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from app.config.settings import DatabaseConfig
from app.infrastructure.db import models  # noqa: F401  (регистрация моделей в metadata)
from app.infrastructure.db.base import Base
from app.infrastructure.db.engine import create_engine
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

_TABLES = (
    "users, movies, daily_movies, payment_requests, user_events, favorites, "
    "daily_reports, milestones, search_queries, channel_member_events, "
    "content_items, channel_post_log, quiz_answers, tracks, user_tracks, playlists, "
    "playlist_tracks, music_requests, music_request_votes, "
    "music_preferences, music_digest, music_audio_tags"
)


def _require_test_db() -> None:
    """Предохранитель: рушить схему (drop_all ниже) можно ТОЛЬКО в тест-БД.

    Фикстура делает drop+create — если `DB_NAME` указывает на РАБОЧУЮ БД (прямой
    `pytest` с `.env` вместо `./start.sh test`), это стёрло бы боевые данные. Поэтому
    требуем имя БД на `_test`; иначе тесты, зависящие от БД, ПРОПУСКАЕМ, а не вайпаем.
    Так уронить рабочие данные нельзя никаким запуском pytest.
    """
    name = DatabaseConfig().name
    if not name.endswith("_test"):
        pytest.skip(
            f"Отказ рушить не-тестовую БД '{name}': интеграционные тесты дропают схему. "
            "Гоняй их через ./start.sh test (изолированная qazaqcinema_test) "
            "или задай DB_NAME=..._test."
        )


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Async-сессия к Postgres для интеграционных тестов репозиториев.

    Если БД недоступна — тесты пропускаются (юнит-тесты домена от БД не зависят).
    Таблицы очищаются после каждого теста.
    """
    _require_test_db()  # предохранитель против вайпа рабочей БД (см. выше)
    engine = create_engine(DatabaseConfig().dsn)
    try:
        async with engine.begin() as conn:
            # Схему НЕ рушим — никакого drop_all (он стирал данные, если pytest шёл по
            # рабочей БД). create_all идемпотентен: создаёт недостающие таблицы, существующие
            # не трогает; extensions и f_unaccent — через IF NOT EXISTS / CREATE OR REPLACE.
            # Данные между тестами чистит TRUNCATE (в teardown). Тест-БД qazaqcinema_test —
            # отдельная и одноразовая (.env.test + guard); при смене схемы пересоздай её.
            await conn.run_sync(Base.metadata.create_all)
            # В проде поисковую инфру создаёт миграция; тесты идут через create_all,
            # поэтому расширения и immutable-обёртку f_unaccent заводим здесь (иначе
            # PgMovieRepository.search упадёт — нет f_unaccent/similarity).
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS unaccent"))
            # levenshtein — поиск с опечатками в коротких названиях (PgMovieRepository.search)
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS fuzzystrmatch"))
            await conn.execute(
                text(
                    "CREATE OR REPLACE FUNCTION f_unaccent(text) RETURNS text "
                    "LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT "
                    "AS $$ SELECT public.unaccent('public.unaccent', $1) $$"
                )
            )
    except OSError as exc:
        # ТОЛЬКО сетевая недоступность (БД не поднята) — законный повод пропустить:
        # юнит-тесты домена от Postgres не зависят и должны идти на голой машине.
        await engine.dispose()
        pytest.skip(f"PostgreSQL недоступен ({exc}) — интеграционные тесты пропущены")
    except Exception:
        # Всё остальное — НЕ повод молчать: неверный пароль, нет прав, битая схема. Раньше
        # сюда попадал рассинхрон DB_PASSWORD между .env.test и поднятым контейнером, и
        # 27 интеграционных тестов repositories «проходили», ни разу не коснувшись БД.
        # Прогон при этом бодро писал «All checks passed!». Пусть падает громко.
        await engine.dispose()
        raise

    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as db_session:
            yield db_session
    finally:
        async with maker() as cleanup:
            await cleanup.execute(text(f"TRUNCATE {_TABLES} RESTART IDENTITY CASCADE"))
            await cleanup.commit()
        await engine.dispose()
