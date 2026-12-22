"""Чтение PDF-чека: текстовый слой и чем файл сгенерирован."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ReceiptDocument:
    text: str
    generator: str  # Producer + Creator из метаданных PDF (может быть пустым)


class ReceiptReader(Protocol):
    async def read_pdf(self, data: bytes) -> ReceiptDocument | None:
        """Текст PDF или None, если файл не читается (битый, зашифрован, не PDF).

        Исключений не бросает: нечитаемый чек — не поломка, а повод отдать его людям.
        """
        ...
