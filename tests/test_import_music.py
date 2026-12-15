import sys
from pathlib import Path

import pytest
from app.tools.import_music import main, read_manifest


def test_local_check_without_bot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = tmp_path / "tracks.csv"
    manifest.write_text("file,performer,title\na.mp3,А,Б\n", encoding="utf-8-sig")
    monkeypatch.setattr(sys, "argv", ["import_music", str(manifest), str(tmp_path)])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    (tmp_path / "a.mp3").write_bytes(b"test")
    main()


@pytest.mark.parametrize("extra", ["../b.mp3,C,D", "a.mp3,C,D", "b.mp3,A,B", "c.exe,A,C"])
def test_invalid_batch(tmp_path: Path, extra: str) -> None:
    manifest = tmp_path / "tracks.csv"
    manifest.write_text(f"file,performer,title\na.mp3,A,B\n{extra}\n")
    with pytest.raises(ValueError):
        list(read_manifest(manifest, tmp_path))
