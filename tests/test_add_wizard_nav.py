"""Навигация визарда `/add`: шаг назад, «оставить как есть», точечная правка полей.

Проверяем ровно то, ради чего порядок шагов вынесен в данные (`_ORDER`): ветку hero
(её нет у не-featured фильма), возврат назад без потери введённого и режим правки —
после правки одного поля визард обязан вернуться к сводке, а не идти по шагам заново.
FSM — настоящий (aiogram + MemoryStorage), отправка сообщений в тестах не нужна:
`_send` умеет работать только с реальным `Message`, с заглушкой он просто молчит.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Message
from app.bot.handlers.add_movie import (
    LONG_DESCRIPTION_MAX,
    AddMovie,
    _advance,
    _has_value,
    _next,
    _previous,
    _screen,
    _summary,
    step_long_description,
    step_notify,
)
from app.bot.keyboards.add_movie import (
    BACK,
    EDIT_PREFIX,
    NEXT,
    NOTIFY_LABELS,
    NOTIFY_PREFIX,
    edit_keyboard,
)
from app.domain.catalog.notifications import NotificationMode

_TARGET = cast(Message | CallbackQuery, object())  # заглушка адресата: сообщений не шлём


def _state() -> FSMContext:
    return FSMContext(
        storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=1, user_id=1)
    )


def _codes(markup: Any) -> list[str]:
    return [button.callback_data for row in markup.inline_keyboard for button in row]


# --- порядок шагов ----------------------------------------------------------

def test_only_one_image_is_asked_for() -> None:
    """Картинка у фильма одна — постер (решение 2026-08-19).

    Ни вопроса «показывать на главной?», ни отдельного широкого баннера в визарде нет:
    hero — это фильм дня, туда по очереди попадает весь каталог, а широкую поверхность
    фронт делает из того же постера. Сосед постера — `title_kk` (после него шаг «сериал»
    из решения 2026-08-28 сдвинул порядок: video → category → series → poster → title_kk).
    """
    assert _next(AddMovie.poster, {}) is AddMovie.title_kk
    assert _previous(AddMovie.title_kk, {}) is AddMovie.poster


def test_first_step_has_nowhere_to_go_back() -> None:
    assert _previous(AddMovie.video, {}) is None


# --- сериалы: серия существующего сезона пропускает постер/категорию/названия/описание ---

def test_existing_season_skips_its_own_fields() -> None:
    """Серия УЖЕ СУЩЕСТВУЮЩЕГО сезона (решение 2026-08-28): постер/категории/названия/
    описание несёт сезон, спрашивать их заново незачем — визард перескакивает эти шаги
    и от `series` сразу попадает на `year`."""
    data = {"season_id": 7}
    assert _next(AddMovie.series, data) is AddMovie.year
    assert _previous(AddMovie.year, data) is AddMovie.series


def test_new_season_still_asks_its_own_fields() -> None:
    """А вот НОВЫЙ сезон (даже под существующим сериалом) эти поля собирает как обычно —
    они станут данными сезона (`season_new_number` без `season_id`)."""
    data = {"season_new_number": 3}
    assert _next(AddMovie.series, data) is AddMovie.poster
    assert _next(AddMovie.poster, data) is AddMovie.title_kk


def test_standalone_movie_asks_every_field() -> None:
    """Обычный фильм («Жоқ, жеке фильм») ничего не пропускает."""
    assert _next(AddMovie.series, {}) is AddMovie.poster


def test_every_episode_is_asked_for_its_own_site_text() -> None:
    """У серии своя страница на сайте: общий текст сезона сделал бы страницы дублями."""
    assert _next(AddMovie.rating, {"season_id": 7}) is AddMovie.long_description
    assert _next(AddMovie.description, {}) is AddMovie.long_description


# --- длинное описание для сайта ----------------------------------------------

_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _text(value: str, sent_at: datetime = _NOW) -> Message:
    return cast(Message, SimpleNamespace(text=value, date=sent_at, answer=AsyncMock()))


async def test_long_description_is_saved_or_skipped() -> None:
    for value, saved in (("Бірінші.\n\nВторой.", "Бірінші.\n\nВторой."), ("/skip", None)):
        state = _state()
        await state.set_state(AddMovie.long_description)
        await step_long_description(_text(value), state)
        assert (await state.get_data())["long_description"] == saved
        assert await state.get_state() == AddMovie.notify.state


async def test_tail_of_a_split_message_is_not_taken_as_the_description() -> None:
    state = _state()
    await state.set_state(AddMovie.long_description)
    await step_long_description(_text("а" * 4096), state)
    await step_long_description(_text("хвост"), state)
    assert "long_description" not in await state.get_data()
    assert await state.get_state() == AddMovie.long_description.state

    await step_long_description(_text("исправлено", _NOW + timedelta(minutes=1)), state)
    assert (await state.get_data())["long_description"] == "исправлено"


def test_longest_description_still_fits_one_telegram_message() -> None:
    data = {"long_description": "а" * LONG_DESCRIPTION_MAX, "description": "қысқа"}
    assert len(_summary(data)) < 4096
    assert len(_screen(AddMovie.long_description, data)[0]) < 4096


# --- экран шага -------------------------------------------------------------

def test_first_screen_has_no_navigation() -> None:
    _, markup = _screen(AddMovie.video, {})
    assert markup is None


def test_filled_step_shows_current_value_and_keep_button() -> None:
    text, markup = _screen(AddMovie.title_ru, {"title_ru": "Шрек"})
    assert "Шрек" in text
    assert _codes(markup) == [BACK, NEXT]


def test_skipped_step_is_marked_and_can_be_refilled() -> None:
    text, markup = _screen(AddMovie.year, {"year": None})
    assert "өткізілген" in text  # видно, что тут нажали /skip — значит есть что поправить
    assert NEXT in _codes(markup)


def test_untouched_step_offers_only_back() -> None:
    _, markup = _screen(AddMovie.title_ru, {})
    assert _codes(markup) == [BACK]


def test_category_step_keeps_selection_but_has_no_keep_button() -> None:
    data = {"categories": ["disney"]}
    assert _has_value(AddMovie.category, data) is False  # роль «дальше» играет «Дайын»
    _, markup = _screen(AddMovie.category, data)
    assert BACK in _codes(markup)


def test_edit_menu_has_no_banner_field() -> None:
    """Править нечего: широкого баннера у фильма больше не бывает."""
    codes = _codes(edit_keyboard())
    assert f"{EDIT_PREFIX}hero" not in codes
    assert f"{EDIT_PREFIX}poster" in codes


# --- режим точечной правки --------------------------------------------------

async def test_edit_of_one_field_returns_straight_to_summary() -> None:
    state = _state()
    await state.set_state(AddMovie.title_ru)
    await state.update_data(edit=True, title_ru="Шрек")

    await _advance(_TARGET, state)

    assert await state.get_state() == AddMovie.confirm.state
    assert (await state.get_data())["edit"] is False


async def test_plain_flow_goes_to_the_next_step() -> None:
    state = _state()
    await state.set_state(AddMovie.title_ru)
    await state.update_data(title_ru="Шрек")

    await _advance(_TARGET, state)

    assert await state.get_state() == AddMovie.title_original.state


async def test_notification_choices_are_saved_and_shown_in_summary() -> None:
    state = _state()
    for mode in NotificationMode:
        await state.set_state(AddMovie.notify)
        callback = cast(CallbackQuery, SimpleNamespace(
            data=f"{NOTIFY_PREFIX}{mode}", answer=AsyncMock(),
        ))
        await step_notify(callback, state)
        data = await state.get_data()
        assert data["notification_mode"] == mode.value
        assert data["notify"] is (mode is NotificationMode.ALL)
        assert await state.get_state() == AddMovie.confirm.state
        assert NOTIFY_LABELS[mode] in _summary(data)
        text, markup = _screen(AddMovie.notify, data)
        assert NOTIFY_LABELS[mode] in text
        assert f"{NOTIFY_PREFIX}{NotificationMode.NONE}" in _codes(markup)
        assert NEXT in _codes(markup)


async def test_editing_silent_choice_resets_it_and_returns_to_summary() -> None:
    state = _state()
    await state.set_state(AddMovie.notify)
    await state.update_data(edit=True, notify=False, notification_mode=NotificationMode.NONE.value)
    callback = cast(CallbackQuery, SimpleNamespace(
        data=f"{NOTIFY_PREFIX}{NotificationMode.ALL}", answer=AsyncMock(),
    ))
    await step_notify(callback, state)
    data = await state.get_data()
    assert data["notification_mode"] == NotificationMode.ALL.value
    assert data["notify"] is True
    assert data["edit"] is False
    assert await state.get_state() == AddMovie.confirm.state
