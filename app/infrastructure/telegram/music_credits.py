"""Исправления тегов для сверенных аудиодокументов. Не зависят от текста запроса."""
from dataclasses import dataclass

from app.domain.music.search import exact_song, match_text
from app.domain.music.track import TrackName


@dataclass(frozen=True, slots=True)
class VerifiedAudio:
    channel: str
    document_id: int
    size: int
    duration: int
    original_title: str
    credit: TrackName

    def matches(self, channel: str, document_id: int, size: int, duration: int) -> bool:
        return (channel.casefold(), document_id, size, duration) == (
            self.channel, self.document_id, self.size, self.duration,
        )


# Обе записи сверены по звуку с превью Apple Music 1840685433 на Mac.
# Файлы с тем же названием и другими ID не наследуют исполнителя.
_VERIFIED = (
    VerifiedAudio(
        "ander_muzykalar_kazaksha", 5231304496201633114, 4305519, 263,
        "қыймастық жыры", TrackName("Қимастық жыры", "ARO"),
    ),
    VerifiedAudio(
        "muzykalar_kazaksha_ander9", 5386352927256386158, 4417012, 263,
        "қыймастық жыры", TrackName("Қимастық жыры", "ARO"),
    ),
)
_BY_DOCUMENT = {item.document_id: item for item in _VERIFIED}


def verified_audio(
    channel: str, document_id: int, size: int, duration: int,
) -> VerifiedAudio | None:
    item = _BY_DOCUMENT.get(document_id)
    return item if item and item.matches(channel, document_id, size, duration) else None


def source_terms(query: str) -> dict[str, str]:
    """Сначала ищем по реальным тегам, в пределах обычного бюджета каналов."""
    return {
        item.channel: max(item.original_title.split(), key=len)
        for item in _VERIFIED
        if exact_song(query, item.credit.performer, item.credit.title)
        or match_text(query) == match_text(item.credit.performer)
    }
