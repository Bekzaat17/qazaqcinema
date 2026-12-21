"""Поиск и резервная пересылка аудио внутри Telegram одним клиентом на процесс API."""
import asyncio
import hashlib
import json
import logging
import math
import re
import time
from dataclasses import dataclass, field, replace
from itertools import zip_longest
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNotFound,
    TelegramRetryAfter,
)
from aiogram.types import Message
from pydantic import BaseModel

from app.domain.music.discovery import alternate_query, supported_audio
from app.domain.music.search import (
    artist_hint,
    exact_song,
    match_text,
    related_song,
    short_title_variant,
    telegram_spelling,
    title_keyword,
)
from app.domain.music.track import UNKNOWN_PERFORMER, UNTITLED, AudioUpload, track_key, track_name
from app.infrastructure.telegram.music_budget import MusicBudget
from app.infrastructure.telegram.music_credits import source_terms, verified_audio

SESSION = Path("/var/lib/qzsearch/session.json")
LOG = logging.getLogger(__name__)
# Аудит публичных источников 17.12.2026. Тематические каналы получают
# приоритет по исполнителю и одно место в общей ротации.
KZ_CHANNELS = (
    "livemusickz", "livemusickz2", "kazaksha_muzykalar_ander8", "kazamusic2026", "anderqm",
    "elita_music_kz", "kzmp3_kz", "muzikalar_kazaksha", "aidosik_music", "kazakhmusickz",
    "nkkzcar", "kazakhhhhhh011", "musik_kz17", "kz_auen", "qazaqsh", "baqyt_qushagynda",
    "vipkazakhi_017", "hit_kz", "music909mu", "kalifarniya_kz",
)
OTHER_CHANNELS = (
    "muzzz_love", "top_muzyaka", "muzukarussia", "livemusicrus", "muzykatg", "oldrussianraps",
    "rapmusik_playlist", "muzika20199", "russkie_luchshie_s_tt_toka", "pesni_treki_novye",
    "muzikarussia2020", "b4st4rdsky", "khity3", "soundtraap", "topmuziktmn",
    "popularity_english_songs", "music_treki_pesni_new", "myza_top", "english_songs0",
    "myothermusicc",
)
FOCUSED_CHANNELS = (
    "miyagi_black", "miyagi_hajime_andy_panda", "animeesong", "miyagi_blacke", "tameimpeak",
    "kanye_west_music_nn", "myiagiandypanda", "miyagi_back", "qrkkrbvv", "miyagi_endspiel_tg",
    "bastaaudio", "ander_kazaksha_muzykalar", "music_ala_kz", "elita_kz_music", "karakesekrap",
    "janaga_music", "jollyboborchestra", "ander_muzykalar_kazaksha", "qazaqsha_vibe_music",
    "miyagi_abzalov95", "vernyi023", "karakesek_16", "gulbanu200",
    "kendricklamarmusics", "kendricklamaralbom", "kendricklamarlovers",
    "kayratnur", "kairatnurtasmyz", "muzykalar_kazaksha_ander9", "lyrics_music_kz",
)
ARTIST_CHANNELS = (
    ("Орда", ("music909mu", "aidosik_music")),
    ("Kalifarniya", ("kalifarniya_kz", "livemusickz")),
    ("ARO", ("lyrics_music_kz", "vipkazakhi_017", "anderqm")),
    ("Қайрат Нұртас", ("kazamusic2026", "kz_auen", "kayratnur", "kairatnurtasmyz")),
    ("Kendrick Lamar", ("kendricklamarmusics", "kendricklamaralbom", "kendricklamarlovers")),
    ("Sadraddin", ("kazakhmusickz", "kazaksha_muzykalar_ander8", "baqyt_qushagynda")),
    ("Қаракесек", ("qrkkrbvv", "karakesek_16")),
    ("Төреғали", ("gulbanu200",)),
    ("Abzal Uteshov", ("kazakhmusickz", "baqyt_qushagynda")),
    ("V $ X V PRiNCE", ("vernyi023", "topmuziktmn")),
    ("Miyagi", (
        "miyagi_black", "miyagi_hajime_andy_panda", "myiagiandypanda", "miyagi_endspiel_tg",
    )),
    ("Эндшпиль", ("miyagi_black", "miyagi_blacke", "miyagi_endspiel_tg", "miyagi_abzalov95")),
    ("Andy Panda", ("miyagi_hajime_andy_panda", "miyagi_black")),
    ("Xcho", ("janaga_music",)),
    ("Janaga", ("janaga_music",)),
    ("Баста", ("bastaaudio",)),
    ("Guf", ("oldrussianraps", "bastaaudio")),
    ("Kanye West", ("kanye_west_music_nn",)),
)
CHANNEL_LIMIT = 8
PARALLEL = 2
FIRST_CHANNELS = 6
RESULT_LIMIT = 50


def public_channel(ch: Any) -> bool:
    return bool(ch and getattr(ch, "broadcast", False) and ch.username
                and not (ch.noforwards or ch.scam or ch.fake or ch.restricted))


def artist_channels(query: str) -> dict[str, tuple[str, ...]]:
    normalized = f" {match_text(query)} "
    return {
        match_text(artist): handles for artist, handles in ARTIST_CHANNELS
        if f" {match_text(artist)} " in normalized
    }


def fallback_handles(query: str) -> list[str]:
    # Не обходить весь пул подряд. Каналы обеих групп попадают в начало очереди.
    first: tuple[str, ...] = KZ_CHANNELS
    second: tuple[str, ...] = OTHER_CHANNELS
    english = query.isascii() and any(c.isalpha() for c in query)
    if english:
        first, second = second, first
    # Оставляем опорные каналы, остальные меняем с запросом.
    normalized = match_text(query)
    pool = [handle for pair in zip_longest(first, second) for handle in pair if handle]
    tail = pool[4:]
    digest = hashlib.sha256(normalized.encode()).digest()
    start = int.from_bytes(digest[:2], "big") % len(tail)
    preferred = [h for handles in artist_channels(query).values() for h in handles]
    # Одно место в ротации для тематического канала, остальные — при совпадении артиста.
    rotated = tail[start:] + tail[:start]
    if not preferred and FOCUSED_CHANNELS:
        index = digest[2] % len(FOCUSED_CHANNELS)
        rotated.insert(3, FOCUSED_CHANNELS[index])
    # Глобальная выдача Telegram может быть пуста даже при точном имени файла.
    # Сохраняем места для крупных музыкальных каналов нужного алфавита.
    anchors = (
        ["popularity_english_songs", "kendricklamarmusics", "english_songs0"]
        if english else [
            "hit_kz", "livemusickz", "music909mu", "kazakhmusickz", "kayratnur", "kairatnurtasmyz",
        ]
    )
    if normalized.replace(" ", "").isdigit():
        # Цифры не указывают на язык. Не тратим весь бюджет на зарубежные каналы.
        anchors = [
            "kalifarniya_kz", "popularity_english_songs", "livemusickz",
            "english_songs0", "hit_kz", "muzzz_love", "kazakhmusickz",
        ]
    return list(dict.fromkeys(preferred + anchors + pool[:4] + rotated + list(FOCUSED_CHANNELS)))


def channel_order(query: str, priority: list[str], discovered: list[str]) -> list[str]:
    """Два места для артиста, остальные делим между разными источниками."""
    pool = fallback_handles(query)
    kz = [h for h in pool if h in KZ_CHANNELS]
    other = [h for h in pool if h in OTHER_CHANNELS]
    themed = [h for h in pool if h in FOCUSED_CHANNELS]
    # Для названий без известного артиста одно место меняется вместе с запросом.
    variant = hashlib.sha256(match_text(query).encode()).digest()[2] % len(FOCUSED_CHANNELS)
    extra = discovered[:1] or [FOCUSED_CHANNELS[variant]]
    first = list(dict.fromkeys(priority))[:2]
    for group in (kz, other, kz, other):
        first.append(next(name for name in group if name not in first))
    # Для неизвестного исполнителя берём один тематический и один найденный
    # канал. Для чисел сохраняем чередование без привязки к алфавиту.
    if match_text(query).replace(" ", "").isdigit() and not priority:
        first = pool[:FIRST_CHANNELS]
    else:
        first = list(dict.fromkeys(first + extra + themed + pool))[:FIRST_CHANNELS]
    return list(dict.fromkeys(first + priority + discovered + pool))


def alternate_scans(
    artists: dict[str, tuple[str, ...]], term: str,
) -> list[tuple[str, str | None]]:
    """До четырёх мест в бюджете на поиск по артисту и другому написанию."""
    retries: list[tuple[str, str | None]] = []
    for label, handles in ARTIST_CHANNELS:
        if match_text(label) in artists:
            retries.extend((name, label) for name in handles[:2])
    if spelling := telegram_spelling(term):
        retries[:0] = [(name, spelling) for name in ("music909mu", "hit_kz")]
    return retries[:4]


class Source(BaseModel):
    channel: str
    channel_id: int
    post_id: int
    document_id: int = 0
    indexed: bool = False
    performer: str
    title: str
    duration_sec: int
    size: int

    @property
    def key(self) -> str:
        return track_key(self.performer, self.title)


def candidate(ch: Any, msg: Any, query: str) -> Source | None:
    if not (
        public_channel(ch)
        and getattr(msg.peer_id, "channel_id", None) == ch.id
        and msg.audio and not msg.noforwards
        and supported_audio(msg.audio.mime_type, getattr(msg.file, "name", None))
        and 0 < msg.audio.size <= 50_000_000
        and 10 <= (msg.file.duration or 0) <= 3600
    ):
        return None
    name = track_name(AudioUpload(
        "", "", msg.file.duration, msg.file.title, msg.file.performer,
        getattr(msg.file, "name", None),
    ))
    verified = verified_audio(ch.username, msg.audio.id, msg.audio.size, msg.file.duration)
    if verified:
        name = verified.credit
    if (not name.performer.strip(" ㅤ⠀\u200b") or name.performer == UNKNOWN_PERFORMER
            or name.title == UNTITLED):
        return None
    if query and not related_song(query, name.performer, name.title):
        return None
    return Source(
        channel=ch.username, channel_id=-(10**12 + ch.id), post_id=msg.id,
        document_id=msg.audio.id,
        performer=name.performer, title=name.title, duration_sec=msg.file.duration,
        size=msg.audio.size,
    )


class TransferError(Exception):
    """Код ошибки для API без названий каналов и данных сессии."""


@dataclass(frozen=True)
class SearchGoal:
    needed: int
    keys: frozenset[str] = frozenset()
    documents: frozenset[int] = frozenset()
    visited: set[str] = field(default_factory=set, compare=False)


class LiveSearch:
    def __init__(self, budget: MusicBudget | None = None) -> None:
        self.budget = budget or MusicBudget()
        self.client: Any = None
        self.lock = asyncio.Lock()
        self.retry_at = 0.0
        self.peers: dict[str, tuple[float, Any]] = {}
        self.discovery: dict[str, tuple[float, list[Any]]] = {}

    async def close(self) -> None:
        if self.client:
            await self.client.disconnect()
            self.client = None
            self.peers.clear()
            self.discovery.clear()

    async def connect(self) -> None:
        from telethon import TelegramClient
        from telethon.sessions import StringSession

        if self.client is None:
            auth = json.loads(await asyncio.to_thread(SESSION.read_text))
            self.client = TelegramClient(
                StringSession(auth["session"]), auth["api_id"], auth["api_hash"],
                receive_updates=False, flood_sleep_threshold=0, request_retries=0,
                connection_retries=1, device_model="QazaqMusic Search",
            )
        if not self.client.is_connected():
            await self.client.connect()

    @property
    def search_wait(self) -> int:
        return max(self.retry_after, self.budget.wait)

    @property
    def retry_after(self) -> int:
        return max(0, math.ceil(max(self.retry_at, self.budget.until) - time.monotonic()))

    async def peer(self, handle: str) -> Any:
        expires, ch = self.peers.get(handle, (0.0, None))
        if expires <= time.monotonic():
            ch = await self.client.get_entity(handle)
            if handle not in self.peers and len(self.peers) >= 80:
                self.peers.pop(next(iter(self.peers)))
            self.peers[handle] = (time.monotonic() + 3600, ch)
        return ch

    async def discover(self, phrase: str, *, cached_only: bool = False) -> list[Any]:
        from telethon.tl.functions.contacts import SearchRequest

        key = hashlib.sha256(phrase.casefold().encode()).hexdigest()
        now = time.monotonic()
        cached = self.discovery.get(key)
        if cached and cached[0] > now:
            return cached[1]
        if cached_only or not self.budget.take():
            return []
        result = await self.client(SearchRequest(q=phrase, limit=20))
        ids = {getattr(peer, "channel_id", None) for peer in result.results}
        channels = [ch for ch in result.chats if ch.id in ids and public_channel(ch)][:6]
        if key not in self.discovery and len(self.discovery) >= 64:
            self.discovery.pop(next(iter(self.discovery)))
        self.discovery[key] = (now + (900 if channels else 120), channels)
        return channels

    async def search(
        self, query: str, *, expanded: bool = False, resume: bool = False, artist: str = "",
        goal: SearchGoal | None = None,
    ) -> list[Source] | None:
        if self.search_wait:
            return None
        if not await asyncio.to_thread(SESSION.is_file):
            return None
        from telethon.errors import FloodWaitError

        try:
            async with asyncio.timeout(12), self.lock:
                if self.search_wait:
                    return None
                try:
                    await self.connect()
                    rows = await self.find(
                        query, expanded=expanded, resume=resume, artist=artist, goal=goal,
                    )
                    # Не кешируем исчерпание бюджета как отсутствие песни.
                    return None if not rows and self.search_wait else rows
                except FloodWaitError as exc:
                    await self.budget.flood(exc.seconds)
                    LOG.warning("Telegram приостановил поиск на %d с", exc.seconds)
        except TimeoutError:
            LOG.warning("Истёк срок ожидания поиска Telegram")
        except Exception as exc:
            LOG.warning("Поиск музыки недоступен (%s)", type(exc).__name__)
            self.retry_at = max(self.retry_at, time.monotonic() + 5)
        return None

    async def find(
        self, query: str, *, expanded: bool = False, resume: bool = False, artist: str = "",
        goal: SearchGoal | None = None,
    ) -> list[Source]:
        from telethon.errors import FloodWaitError, RPCError
        from telethon.tl.functions.messages import SearchGlobalRequest
        from telethon.tl.types import InputMessagesFilterMusic, InputPeerEmpty

        target = goal or SearchGoal(RESULT_LIMIT if expanded else 10)
        documents = set(target.documents)
        hits: dict[str, Source] = {}
        suggestions: dict[str, Source] = {}
        if not artist:
            artist = artist_hint(query, [label for label, _ in ARTIST_CHANNELS])
        by_artist = bool(artist) and match_text(artist).startswith(match_text(query))
        keyword = "" if artist or artist_channels(query) else title_keyword(query)

        def collect(row: Source) -> None:
            if row.key in target.keys or row.key in hits or row.document_id in documents:
                return
            if related_song(query, row.performer, row.title):
                hits[row.key] = row
                if row.document_id:
                    documents.add(row.document_id)
            elif keyword and keyword in match_text(row.title).split() and len(suggestions) < 20:
                suggestions.setdefault(row.key, row)

        start = time.monotonic()
        deadline = start + (4 if expanded else 3)
        initial = start + (1 if expanded else 0.65)
        timed_out = False

        def complete() -> bool:
            return len(hits) >= target.needed

        def ranked() -> list[Source]:
            if not hits and suggestions:
                return sorted(suggestions.values(), key=lambda r: (
                    match_text(r.title) != keyword, len(match_text(r.title)),
                ))[:5]
            return sorted(hits.values(), key=lambda r: (
                not exact_song(query, r.performer, r.title), len(r.key),
            ))[:RESULT_LIMIT]

        # Второй вариант занимает место одного поиска каналов. Суммарно не
        # больше трёх запросов до обхода и 45 сообщений общего поиска.
        short = short_title_variant(query)
        alternate = alternate_query(query) or (short if not artist else None)
        if by_artist and not (match_text(artist) + " ").startswith(match_text(query) + " "):
            # Telegram не всегда индексирует префиксы. Раскрываем только однозначное имя.
            alternate = artist
        variants = [(query, 30), (alternate, 15)] if alternate else [(query, 45)]
        # Не повторяем один и тот же обход при нажатии «Тағы көрсету».
        visited = target.visited
        # Результаты общего поиска уже сохранены в кеше первой страницы.
        for text, limit in ([] if resume else variants):
            if time.monotonic() >= initial or not self.budget.take():
                break
            try:
                request = SearchGlobalRequest(
                    q=text, filter=InputMessagesFilterMusic(), broadcasts_only=True,
                    min_date=None, max_date=None, offset_rate=0, offset_peer=InputPeerEmpty(),
                    offset_id=0, limit=limit,
                )
                async with asyncio.timeout_at(initial):
                    result = await self.client(request)
                peers = {ch.id: ch for ch in result.chats}
                for msg in result.messages:
                    ch = peers.get(getattr(msg.peer_id, "channel_id", None))
                    if row := candidate(ch, msg, ""):
                        collect(row)
            except FloodWaitError as exc:
                if not hits and not suggestions:
                    raise
                await self.budget.flood(exc.seconds)
                return ranked()
            except TimeoutError:
                timed_out = True
                break
            except RPCError:
                LOG.info("Общий поиск недоступен, пробуем публичные каналы")
                break
            if complete():
                return ranked()

        parts = re.findall(r"[^\W_]+", query)
        term = max(parts, key=len, default=query)
        if short and len(term) == 1:
            parts = [short]
            term = short
        # В канале исполнителя ищем по названию песни, а не по имени исполнителя.
        artists = artist_channels(artist or query)
        artist_words = {word for artist in artists for word in artist.split()}
        title_words = [word for word in parts if match_text(word) not in artist_words]
        title_term = max(title_words, key=len, default=term)
        if by_artist:
            term = title_term = artist
        channels: dict[str, Any] = {}
        phrase = query.split(" — ")[0] if alternate else query
        # По имени чаще возвращаются фан-чаты. Ищем музыкальные каналы
        # по handle в том же бюджете, даже если слушатель ввёл только имя.
        handle = "".join(re.findall(r"[a-z0-9]+", artist.casefold()))
        if len(handle) >= 4:
            phrase = handle if alternate else handle + "music"
        # Продолжение использует кеш и уже известные каналы без новых SearchRequest.
        discover = not (artists or match_text(query).replace(" ", "").isdecimal()) or by_artist
        if discover and not self.budget.slow and time.monotonic() < initial:
            try:
                async with asyncio.timeout_at(initial):
                    found = await self.discover(phrase, cached_only=resume)
                for ch in found:
                    channels[ch.username.lower()] = ch
                    if len(channels) == FIRST_CHANNELS:
                        break
            except FloodWaitError as exc:
                if not hits and not suggestions:
                    raise
                await self.budget.flood(exc.seconds)
                return ranked()
            except TimeoutError:
                timed_out = True
            except RPCError:
                pass

        # Приоритет для каналов исполнителя, не теряя уже полученные объекты Telegram.
        preferred = {
            h.lower(): channels.get(h.lower(), h)
            for handles in artists.values() for h in handles
        }
        words = match_text(artist or query).split()
        focused = {
            name: ch for name, ch in channels.items()
            if words and all(word in match_text(f"{name} {getattr(ch, 'title', '')}")
                             for word in words)
        }
        tags = source_terms(query)
        tagged = {name: channels.get(name, name) for name in tags}
        priority = list(tagged | preferred | focused)
        order = channel_order(query, priority, list(channels))
        channels = {name: channels.get(name, name) for name in order}

        async def scan(peer: Any, spelling: str | None) -> list[Source]:
            try:
                ch = await self.peer(peer) if isinstance(peer, str) else peer
                if not public_channel(ch):
                    return []
                rows = []
                username = ch.username.lower()
                needle = spelling or (title_term if username in preferred else term)
                if username in tags:
                    needle = tags[username]
                elif by_artist and (username in focused or (
                    username in preferred and match_text(artist).replace(" ", "") in username
                )):
                    # В тематических каналах имя часто есть только в тегах аудио.
                    needle = ""
                async for msg in self.client.iter_messages(
                    ch, limit=45, search=needle,
                    filter=InputMessagesFilterMusic(),
                ):
                    if item := candidate(ch, msg, ""):
                        rows.append(item)
                return rows
            except FloodWaitError:
                raise
            except (RPCError, OSError, ValueError):
                return []

        # На расширенной странице пробуем другую запись в крупных каналах.
        # Это замена части обхода, бюджет остаётся прежним.
        scans: list[tuple[str, str | None]] = []
        if resume and short and short != term and not by_artist:
            for name in KZ_CHANNELS[:4]:
                if (name + ":alt") not in visited:
                    scans.append((name, short))
        scans.extend((name, None) for name in channels if name not in visited)
        if not resume and not by_artist and len(parts) > 1 and not tags and title_words:
            scans[FIRST_CHANNELS:FIRST_CHANNELS] = alternate_scans(artists, title_term)
        # Редкая песня без новых совпадений не требует полного обхода на каждом нажатии.
        cap = CHANNEL_LIMIT
        if not by_artist and len(target.keys) + len(hits) <= 2:
            if resume:
                cap = 4
            elif target.keys or any(exact_song(query, r.performer, r.title) for r in hits.values()):
                cap = 6
        scans = scans[:min(cap, 3) if self.budget.slow else cap]

        async def bounded(name: str, spelling: str | None, until: float) -> list[Source]:
            async with asyncio.timeout_at(until):
                return await scan(channels[name], spelling)

        # Не блокируем быструю выдачу медленным каналом. При точной привязке
        # документа сначала достаточно двух проверенных источников.
        i = 0
        while i < len(scans) and not complete() and time.monotonic() < deadline:
            parallel = 1 if self.budget.slow else PARALLEL
            end = i + parallel
            if tags and not i and not resume:
                end = min(end, len(tags))
            group = []
            for pair in scans[i:end]:
                if not self.budget.take():
                    break
                group.append(pair)
            if not group:
                break
            i += len(group)
            until = deadline if expanded else min(deadline, time.monotonic() + 0.65)
            if not expanded and i <= FIRST_CHANNELS:
                until = min(until, start + 1.5)
            # Не ждём медленный канал, когда быстрые уже заполнили страницу.
            # Отменённые каналы остаются доступными для следующего прохода.
            tasks = {
                asyncio.create_task(bounded(name, spelling, until)): (name, spelling)
                for name, spelling in group
            }
            pending = set(tasks)
            try:
                while pending and not complete() and not self.retry_after:
                    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for task, (name, spelling) in tasks.items():
                        if task not in done:
                            continue
                        try:
                            batch = task.result()
                        except TimeoutError:
                            timed_out = True
                        except FloodWaitError as exc:
                            await self.budget.flood(exc.seconds)
                        else:
                            visited.add(name if not spelling else name + ":alt")
                            for row in batch:
                                collect(row)
            finally:
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
            if self.retry_after:
                if not hits and not suggestions:
                    raise RuntimeError("Telegram cooldown")
                break
        if not hits and not suggestions and (timed_out or time.monotonic() >= deadline):
            raise TimeoutError
        return ranked()

    async def archive_channel(self, archive: int) -> Any:
        from telethon.errors import ChannelInvalidError, ChannelPrivateError

        # Строка сессии не содержит access_hash приватного канала после рестарта.
        try:
            channel = await self.client.get_entity(archive)
        except (ValueError, ChannelInvalidError, ChannelPrivateError):
            channel = None
            async for dialog in self.client.iter_dialogs(limit=300, ignore_migrated=True):
                if dialog.id == archive:
                    channel = dialog.entity
                    break
        if (not channel or not getattr(channel, "broadcast", False) or channel.username
                or -(10**12 + channel.id) != archive
                or not (channel.creator or getattr(channel.admin_rights, "post_messages", False))):
            raise TransferError("archive_access")
        return channel

    async def transfer(self, archive: int, row: Source) -> int | None:
        """Пересылка внутри Telegram, только между проверенными каналами."""
        from telethon.errors import FloodWaitError, RPCError

        if not row.document_id:
            return None
        if self.retry_after:
            raise TransferError("telegram_cooldown")
        try:
            async with asyncio.timeout(16), self.lock:
                if self.retry_after:
                    raise TransferError("telegram_cooldown")
                await self.connect()
                channel = await self.client.get_entity("@" + row.channel)
                if not public_channel(channel) or -(10**12 + channel.id) != row.channel_id:
                    return None
                original = await self.client.get_messages(channel, ids=row.post_id)
                if not original or candidate(channel, original, "") != row.model_copy(
                    update={"indexed": False},
                ):
                    return None
                target = await self.archive_channel(archive)
                # Копируем по ID поста, Telegram сам проверяет запрет пересылки.
                sent = await self.client.forward_messages(
                    target, row.post_id, from_peer=channel, silent=True,
                    drop_author=True, drop_media_captions=True,
                )
                if not sent:
                    return None
                return int(sent.id)
        except FloodWaitError as exc:
            await self.budget.flood(exc.seconds)
            raise TransferError("telegram_cooldown") from exc
        except (ValueError, RPCError, OSError, TimeoutError) as exc:
            LOG.warning("Ошибка переноса поста в архив (%s)", type(exc).__name__)
            raise TransferError("transfer_failed") from exc


live = LiveSearch(MusicBudget(SESSION.with_name("cooldown.json")))


async def discard_copy(bot: Bot, archive: int, post_id: int) -> None:
    try:
        await bot.delete_message(archive, post_id)
    except TelegramAPIError:
        LOG.warning("Не удалось снять лишнюю копию %s", post_id)


async def session_copy(bot: Bot, archive: int, row: Source) -> Message | None:
    """Получаем file_id именно нашего бота из ответа на изменение подписи копии."""
    post_id = await live.transfer(archive, row)
    if post_id is None:
        return None
    try:
        post = await bot.edit_message_caption(
            chat_id=archive, message_id=post_id, parse_mode=None,
            caption=f"{row.performer} — {row.title}",
        )
    except TelegramRetryAfter:
        await discard_copy(bot, archive, post_id)
        raise
    except TelegramAPIError as exc:
        LOG.warning("Бот не смог подтвердить копию %d (%s)", post_id, type(exc).__name__)
        await discard_copy(bot, archive, post_id)
        raise TransferError("archive_edit") from exc
    if isinstance(post, bool) or post.message_id != post_id:
        await discard_copy(bot, archive, post_id)
        raise TransferError("archive_edit")
    return post


async def import_post(bot: Bot, archive: int, row: Source) -> tuple[AudioUpload, int] | None:
    if not archive:
        raise TransferError("archive_access")
    if archive == row.channel_id:
        return None
    verified = verified_audio(row.channel, row.document_id, row.size, row.duration_sec)
    handle = "@" + row.channel
    stage = "get_chat"
    try:
        chat = await bot.get_chat(handle)
        if chat.id != row.channel_id or chat.type != "channel" or chat.has_protected_content:
            return None
        stage = "forward_message"
        if verified or row.indexed:
            # Сессия сверит Telegram document_id непосредственно перед пересылкой.
            post = await session_copy(bot, archive, row)
            if post is None:
                return None
        else:
            post = await bot.forward_message(
                chat_id=archive, from_chat_id=handle, message_id=row.post_id,
                disable_notification=True,
            )
    except (TelegramBadRequest, TelegramForbiddenError, TelegramNotFound) as exc:
        # Только однозначный отказ. При таймауте Telegram мог уже создать копию.
        LOG.info("Bot API %s (%s), пробуем сессию поиска", stage, type(exc).__name__)
        copied = await session_copy(bot, archive, row)
        if copied is None:
            return None
        post = copied
    audio = post.audio
    if (audio and supported_audio(audio.mime_type, audio.file_name)
            and not post.has_protected_content
            and audio.file_size == row.size and audio.duration == row.duration_sec):
        upload = AudioUpload(
            audio.file_id, audio.file_unique_id, audio.duration, audio.title, audio.performer,
            audio.file_name, audio.file_size, audio.mime_type,
        )
        if verified and (audio.title or "").strip() == verified.original_title:
            upload = replace(
                upload, needs_retag=True, title=verified.credit.title,
                performer=verified.credit.performer,
            )
        name = track_name(upload)
        if (name.performer, name.title) == (row.performer, row.title):
            return upload, post.message_id
    await discard_copy(bot, archive, post.message_id)
    return None
