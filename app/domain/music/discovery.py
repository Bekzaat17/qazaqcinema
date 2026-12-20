"""Варианты запросов к Telegram. Ответы всегда сверяются с исходным запросом."""
from __future__ import annotations

import re

AUDIO_MIMES = frozenset({"audio/mpeg", "audio/mp4", "audio/x-m4a", "audio/m4a"})
_LABEL = re.compile(
    r"(?i)\s*(?:[|–—-]\s*|[\[(])(?:official\s+(?:(?:music|m/v)\s+)?(?:audio|video)|"
    r"lyrics?(?: video)?|премьера песни|\d{3}\s*kbps)[\])]?[.\s]*$"
)
# Telegram ищет буквальные совпадения и не знает варианты имени на другом языке.
ARTIST_FORMS = (
    ("Қайрат Нұртас", "Kairat Nurtas"), ("Төреғали Төреәлі", "Toregali Toreali"),
    ("Ғазизхан Шекербек", "Gazizkhan Shekerbek"),
    ("Ерболат Құдайбергенов", "Yerbolat Qudaibergenov"),
    ("Әділет Жаугашар", "Adilet Zhaugashar"), ("Қаракесек", "Qarakesek"),
    ("Садраддин", "Sadraddin"), ("Райм", "RaiM"), ("Калифарния", "Kalifarniya"),
    ("Эндшпиль", "Endshpiel"), ("Мияги", "Miyagi"), ("Скриптонит", "Skryptonite"),
    ("Тимати", "Timati"), ("Баста", "Basta"), ("Егор Крид", "Egor Kreed"),
    ("Бьянка", "Bianka"), ("Люся Чеботина", "Lusia Chebotina"),
    ("Света", "Sveta"), ("Нуржан Керменбаев", "Nurzhan Kermenbayev"),
    ("Казбек Кураиш", "Kazybek Kuraiysh"), ("ХаммАли", "HammAli"),
)


def clean_label(value: str) -> str:
    return _LABEL.sub("", value.strip()).strip()


def alternate_query(query: str) -> str | None:
    """Вторая попытка без потери варианта записи (live, remix, cover)."""
    value = clean_label(query)
    if value and value != query.strip():
        return value
    for pair in ARTIST_FORMS:
        for name, other in (pair, pair[::-1]):
            pattern = rf"(?i)(?<!\w){re.escape(name)}(?!\w)"
            if re.search(pattern, value):
                return re.sub(pattern, other, value, count=1)
    parts = re.split(r"\s+[-–—]\s+", value, maxsplit=1)
    if len(parts) == 2 and len(parts[1]) >= 3:
        return parts[1]
    return None


def supported_audio(mime: str | None, filename: str | None) -> bool:
    # Некоторые старые загрузки MP3 в Telegram помечены нестандартным MIME.
    return mime in AUDIO_MIMES or (
        mime in {"audio/mpeg3", "audio/mp3", "audio/x-mpeg-3"}
        and (filename or "").casefold().endswith(".mp3")
    )
