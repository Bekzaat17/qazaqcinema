"""Фильм дня: какой фильм сегодня открыт всем бесплатно.

Тонкая обвязка над чистым правилом (`domain/catalog/daily`): достать пул id и историю
показов, выбрать, записать в журнал, вернуть карточку. Отдельным сервисом, а не методом
каталога, потому что ответ нужен ДВУМ разным сценариям и обязан совпадать: витрине
(hero главной) и выдаче видео (`PlaybackService` пускает без подписки именно этот фильм).
Разъедься эти два места — человек увидел бы «Тегін көру» и получил 403.

Админ командой `/daily <id>` может назначить сегодняшним конкретный фильм. Это та же
запись журнала за сегодня: со следующих суток ротация продолжается сама.
"""

from __future__ import annotations

from datetime import datetime

from app.application.ports.catalog_cache import CatalogCache
from app.application.ports.daily_log import DailyMovieLog
from app.application.ports.repositories import MovieRepository
from app.domain.catalog.daily import local_day, pick_daily_id, rotation_cutoff
from app.domain.entities.movie import Movie


class DailyMovieService:
    def __init__(self, movies: MovieRepository, log: DailyMovieLog, cache: CatalogCache) -> None:
        self._movies = movies
        self._log = log
        self._cache = cache

    async def today_id(self, now: datetime) -> int | None:
        """id сегодняшнего бесплатного фильма; первый запрос суток его и выбирает."""
        day = local_day(now)
        chosen = await self._log.get(day)
        if chosen is not None:
            return chosen
        ids = await self._movies.list_rotation_ids(rotation_cutoff(now))
        if not ids:
            # Молодой каталог: старше 30 суток ничего нет — лучше новинка, чем пустая главная.
            ids = await self._movies.list_rotation_ids()
        picked = pick_daily_id(ids, await self._log.last_shown(), day)
        return None if picked is None else await self._log.claim(day, picked)

    async def today(self, now: datetime) -> Movie | None:
        movie_id = await self.today_id(now)
        return None if movie_id is None else await self._movies.get(movie_id)

    async def pin_today(self, movie_id: int, now: datetime) -> Movie | None:
        """Сделать фильм сегодняшним. None — такого фильма нет (ничего не меняем).

        Отсечку по новизне закреп обходит: это осознанный жест админа. Кэш главной
        сбрасываем сразу: иначе новый фильм дня ждал бы истечения TTL, а админ, нажавший
        команду, увидел бы старый экран и решил, что она не сработала.
        """
        movie = await self._movies.get(movie_id)
        if movie is None:
            return None
        await self._log.replace(local_day(now), movie_id)
        await self._cache.invalidate()
        return movie
