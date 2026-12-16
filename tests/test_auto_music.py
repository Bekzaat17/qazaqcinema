from __future__ import annotations

import csv
from unittest.mock import AsyncMock

import pytest
from scripts import auto_music as auto
from scripts import music_discovery as search
from scripts import music_links as links

ARTIST = "An artist"
TRACK = (ARTIST, "Song")
ROWS = {"0001.mp3": (TRACK, ["apple_kz"])}
ITEM = {
    "creator": ARTIST, "title": "Song", "license": "by",
    "license_url": "https://creativecommons.org/licenses/by/3.0/", "duration": 220000,
    "source": "jamendo", "url": "https://prod-1.storage.jamendo.com/?trackid=123&format=mp32",
    "foreign_landing_url": "https://www.jamendo.com/track/123",
}


@pytest.mark.parametrize("override", [
    {"title": "Song (Live)"}, {"creator": "Other"},
    {"duration": 1000}, {"url": "https://example.net/preview.mp3"},
    {"foreign_landing_url": "https://www.jamendo.com/track/999"},
    {"source": "wikimedia_audio", "filetype": "mp3",
     "url": "https://upload.wikimedia.org.example.com/evil.mp3"},
])
def test_reject_bad_sources(override):
    assert search.eligible(TRACK, ITEM)
    assert not search.eligible(TRACK, {**ITEM, **override})


def test_distinct_versions_skip(monkeypatch):
    other = {k: v.replace("123", "234") if isinstance(v, str) else v for k, v in ITEM.items()}
    monkeypatch.setattr(search, "search", lambda _: [(ARTIST, [ITEM, other], True)])
    assert search.discover(ROWS) == ({}, set(), {"0001.mp3"})
    monkeypatch.setattr(search, "search", lambda _: [(ARTIST, [ITEM], False)])
    assert search.discover(ROWS) == ({}, {"0001.mp3"}, set())


def test_report_without_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "REPORT", tmp_path / "links.csv")
    monkeypatch.setattr(auto.music, "HOME", tmp_path)
    monkeypatch.setattr(search, "search", lambda _: [(ARTIST, [ITEM], True)])
    monkeypatch.setattr(auto.music_platforms, "platforms", lambda _: {})
    pages = {"0001.mp3": "https://music.apple.com/"}
    monkeypatch.setattr(links, "lookup", lambda *a, **kw: (pages, {}))
    connection = AsyncMock()
    monkeypatch.setattr(auto.music, "connect", connection)
    assert auto.run(ROWS, True, 10) == 0
    connection.assert_not_awaited()
    with auto.REPORT.open(encoding="utf-8-sig") as stream:
        row = next(csv.DictReader(stream))
        assert row["url"] == ITEM["url"] and row["rights"] == ITEM["license_url"]
    assert "0001" in (tmp_path / "links.html").read_text()


async def test_auto_sends_once_and_ignores_manual_files(tmp_path, monkeypatch):
    monkeypatch.setattr(auto.music, "HOME", tmp_path)
    monkeypatch.setattr(auto.ci, "WORK", tmp_path)
    (tmp_path / "MP3").mkdir()
    (tmp_path / "MP3" / "0001.mp3").write_bytes(b"manual")
    send = AsyncMock(return_value=42)
    monkeypatch.setattr(auto.music, "send_audio", send)
    monkeypatch.setattr(auto.music, "connect", AsyncMock(return_value=(AsyncMock(), "bot")))
    monkeypatch.setattr(auto.music, "validate", lambda p: 220)
    monkeypatch.setattr(search, "get_recording", lambda r, p: p.write_bytes(b"approved"))
    for _ in range(2):
        assert await auto.publish(ROWS, {"0001.mp3": ITEM}, 1) == 0
    send.assert_awaited_once()
    assert send.await_args.args[2].read_bytes() == b"approved"


def test_page_link_is_not_audio():
    assert links.matches(TRACK, [ARTIST, "Song", "url", "Song"])
    assert not links.matches(TRACK, [ARTIST, "Song (Live)", "url", "Song (Live)"])


def test_license_metadata_is_optional():
    row = {k: v for k, v in ITEM.items() if k not in ("license", "license_url")}
    assert search.eligible(TRACK, row)
    assert search.eligible(TRACK, dict(row, license="by-nc", license_url=None))


def test_telegram_source_requires_original_post_without_license_check():
    from types import SimpleNamespace

    from scripts import music_platforms as platforms

    channel = SimpleNamespace(id=55, title=ARTIST, username="test_artist", verified=True)
    post = SimpleNamespace(
        id=22, noforwards=False, fwd_from=None,
        file=SimpleNamespace(performer=ARTIST, title="Song", duration=130),
        audio=SimpleNamespace(mime_type="audio/mpeg", id=23, size=15000),
        raw_text="",
    )
    assert platforms.post_track(post) == platforms.audio_key(*TRACK)
    assert platforms.original_post(channel, post, TRACK)["url"] == "https://t.me/test_artist/22"
    post.fwd_from = 15
    assert platforms.original_post(channel, post, TRACK) is None
    post.fwd_from = None
    post.raw_text = "https://creativecommons.org/licenses/by-nc/4.0/"
    assert platforms.original_post(channel, post, TRACK) is not None
    post.noforwards = True
    assert platforms.post_track(post) is None


@pytest.mark.parametrize("provider", ["youtube", "vk"])
def test_video_links_only(monkeypatch, provider):
    from io import BytesIO

    from scripts import music_platforms as platforms

    youtube = b'{"items":[{"id":{"videoId":"abcdefghij1"},' \
              b'"snippet":{"title":"Song","channelTitle":"An Artist"}}]}'
    vk = b'{"response":{"items":[{"id":123,"owner_id":-42,"title":"An Artist - Song"}]}}'
    monkeypatch.setattr(platforms, "urlopen",
                        lambda *a, **kw: BytesIO(youtube if provider == "youtube" else vk))
    result = platforms.video_search(provider, "test", TRACK)
    assert result in ("https://www.youtube.com/watch?v=abcdefghij1", "https://vk.com/video-42_123")
