"""Канонизация `?page=N` на SSR-страницах — одно правило для кино и музыки."""

from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse


def page_gate(request: Request, path: str, page: int) -> RedirectResponse | None:
    """Мусор → 404, `?page=1` → 301 на чистый URL.

    404, а не ошибка валидации: `?page=0` — это «такой страницы нет», и в отчётах
    Search Console оно должно выглядеть именно так, а не как сбой сервера.
    """
    if page < 1:
        raise HTTPException(status_code=404, detail="page out of range")
    if page == 1 and request.query_params.get("page") is not None:
        # Один документ обязан иметь один адрес, иначе это дубль чистого URL.
        return RedirectResponse(url=path, status_code=301)
    return None
