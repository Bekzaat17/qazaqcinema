from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.config.music import ALL_MIXES
from app.domain.music.track import track_key
from scripts import chart_import as ci


@pytest.fixture
def tracks(tmp_path, monkeypatch):
    monkeypatch.setattr(ci, "WORK", tmp_path / "import")
    monkeypatch.setattr(ci.music, "HOME", tmp_path / "session")
    data = ci.catalog()
    ci.init(data)
    return data


def test_template_and_all_playlist_assignments(tracks):
    assert len(tracks) == 1000
    assert not ci.read_sources(tracks, ci.WORK / "tracks.csv")
    for track, keys in tracks.values():
        key = track_key(*track)
        assert set(keys) == {mix.key for mix in ALL_MIXES if key in mix.keys}


def test_supplier_and_playlist_filter(tracks):
    path = ci.WORK / "supplier.csv"
    path.write_text("performer;title;url;rights\n"
                    "unknown;track;https://example.org/3.mp3;ok\n"
                    "SADRADDIN;Аэропорт;https://example.org/1.mp3;ok\n"
                    "RaiM;Симпа;https://example.org/2.mp3;ok\n")
    sources = ci.read_sources(tracks, path)
    assert len(sources) == 2
    jobs = ci.queue(tracks, sources, "vip_qazaq", 10, "preview")
    assert [j[0] for j in jobs] == ["0010.mp3"]


def test_mismatch(tracks):
    path = ci.WORK / "source.csv"
    path.write_text("file,performer,url\n0010.mp3,A,https://example.org/1.mp3")
    with pytest.raises(ValueError, match="performer"):
        ci.read_sources(tracks, path)


@pytest.mark.parametrize("header,extra", [("", ""), (",rights", ",")])
def test_optional_rights(tracks, header, extra):
    path = ci.WORK / "source.csv"
    url = "https://example.org/1.mp3"
    path.write_text(f"file,url{header}\n0010.mp3,{url}{extra}")
    assert ci.read_sources(tracks, path) == {"0010.mp3": url}


def test_post_and_source_scope(tracks):
    post = SimpleNamespace(
        audio=SimpleNamespace(mime_type="audio/mpeg", size=12000), noforwards=False,
        file=SimpleNamespace(performer="Sadraddin", title="Аэропорт", duration=180),
    )
    assert ci.match_post(post, ci.title_index(tracks)) == "0010.mp3"
    post.noforwards = True
    assert ci.match_post(post, ci.title_index(tracks)) is None
    (ci.WORK / "MP3" / "0001.mp3").write_bytes(b"data")
    assert not ci.queue(tracks, {}, None, 3, "publish", only_matches=True)


async def test_resume_and_uncertain_delivery(tracks, monkeypatch):
    sources = {name: "https://example.org/" + name for name in list(tracks)[:3]}
    monkeypatch.setattr(ci.music, "download", lambda url, dest: dest.write_bytes(b"data"))
    monkeypatch.setattr(ci.music, "validate", lambda path: 120)
    send = AsyncMock(side_effect=[42, TimeoutError()])
    monkeypatch.setattr(ci.music, "send_audio", send)
    monkeypatch.setattr(ci.asyncio, "sleep", AsyncMock())
    jobs = ci.queue(tracks, sources, None, 2, "publish")
    ci.preview(jobs)
    recover = AsyncMock()
    monkeypatch.setattr(ci, "recover", recover)
    client = object()
    assert await ci.process(jobs, True, client, "bot") == 1
    recover.assert_awaited_once_with(client, "bot", tracks, only="0002.mp3")
    assert send.await_count == 2
    assert [j[0] for j in ci.queue(tracks, sources, None, 3, "publish")] == ["0003.mp3"]
    assert len(list(ci.music.HOME.glob("*.pending"))) == 1
    assert len(list(ci.music.HOME.glob("*.sent"))) == 1
