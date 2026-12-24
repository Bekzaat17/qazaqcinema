"""Справочник категорий.

Хранится как данные (dict), а не как жёсткий enum: категория в БД — обычный VARCHAR,
поэтому добавить категорию = одна строка здесь, без миграции и без правок логики.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Category:
    slug: str
    title_ru: str
    title_kk: str


CATEGORIES: dict[str, Category] = {
    # Тип / формат
    "disney": Category("disney", "Мультфильмы", "Мультфильмдер"),
    "anime": Category("anime", "Аниме", "Аниме"),
    "film": Category("film", "Фильмы", "Фильмдер"),
    "serial": Category("serial", "Сериалы", "Сериалдар"),
    "short": Category("short", "Короткометражки", "Қысқа метр"),
    # Происхождение
    "otandyq": Category("otandyq", "Казахское кино", "Отандық"),
    # Аудитория
    "kids": Category("kids", "Детские", "Балаларға"),
    "girls": Category("girls", "Для девочек", "Қыздарға"),
    "boys": Category("boys", "Для мальчиков", "Ұлдарға"),
    "family": Category("family", "Семейные", "Отбасылық"),
    # Жанр
    "adventure": Category("adventure", "Приключения", "Шытырман оқиға"),
    "comedy": Category("comedy", "Комедии", "Күлкілі"),
    "fantasy": Category("fantasy", "Фэнтези", "Қиял-ғажайып"),
    "fairytale": Category("fairytale", "Сказки", "Ертегілер"),
    "learning": Category("learning", "Развивающие", "Білім беру"),
    "action": Category("action", "Боевики", "Экшн"),
    "detective": Category("detective", "Детективы", "Детектив"),
    "thriller": Category("thriller", "Триллеры", "Триллер"),
    "crime": Category("crime", "Криминал", "Қылмыстық"),
    "drama": Category("drama", "Драмы", "Драма"),
    "romance": Category("romance", "Мелодрамы", "Мелодрама"),
    "horror": Category("horror", "Ужасы", "Қорқынышты"),
    "scifi": Category("scifi", "Фантастика", "Фантастика"),
    "history": Category("history", "Исторические", "Тарихи"),
    "war": Category("war", "Военные", "Соғыс туралы"),
    "biography": Category("biography", "Биографические", "Өмірбаяндық"),
    "sport": Category("sport", "Спортивные", "Спорт"),
    "documentary": Category("documentary", "Документальные", "Деректі"),
    "musical": Category("musical", "Мюзиклы", "Мюзикл"),
    # Тематические
    "classic": Category("classic", "Классика", "Классика"),
}


def get_category(slug: str) -> Category | None:
    return CATEGORIES.get(slug)


def all_categories() -> list[Category]:
    return list(CATEGORIES.values())
