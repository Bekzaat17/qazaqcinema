"""Адаптер `ReceiptReader` на pypdf.

Разбор идёт в отдельном потоке: pypdf синхронный, а чек приходит в обработчик API, и
десятки миллисекунд разбора не должны держать event loop. Страниц читаем не больше
`_MAX_PAGES`: чек Kaspi — одна страница, а многостраничный «чек» нам и так не интересен.
"""

from __future__ import annotations

import asyncio
import io
import logging

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.application.ports.receipts import ReceiptDocument

logger = logging.getLogger(__name__)

_MAX_PAGES = 3


def _read(data: bytes) -> ReceiptDocument | None:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return None
        text = "\n".join(page.extract_text() or "" for page in reader.pages[:_MAX_PAGES])
        meta = reader.metadata
        generator = " ".join(
            str(meta.get(key) or "") for key in ("/Producer", "/Creator")
        ) if meta is not None else ""
    except PyPdfError:
        logger.warning("Чек PDF не прочитан", exc_info=True)
        return None
    except Exception:
        # Файл присылает пользователь, и на кривом PDF pypdf падает чем угодно
        # (IndexError, RecursionError…). Нечитаемый чек уходит людям — это не поломка.
        logger.exception("Чек PDF уронил pypdf")
        return None
    return ReceiptDocument(text=text, generator=generator.strip())


class PypdfReceiptReader:
    async def read_pdf(self, data: bytes) -> ReceiptDocument | None:
        return await asyncio.to_thread(_read, data)
