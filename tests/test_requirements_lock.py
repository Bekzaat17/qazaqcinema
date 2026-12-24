"""Библиотека из pyproject обязана быть в lock-файле: образ ставится только из него."""

from __future__ import annotations

import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

_ROOT = Path(__file__).resolve().parents[1]


def _locked(name: str) -> dict[str, str]:
    lines = (_ROOT / name).read_text().splitlines()
    pins = (line.split("==") for line in lines if "==" in line)
    return {canonicalize_name(lib): version for lib, version in pins}


def test_lock_files_satisfy_pyproject() -> None:
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text())["project"]
    runtime = _locked("requirements.lock")
    dev = _locked("requirements-dev.lock")
    assert runtime.items() <= dev.items(), "проверки идут на других версиях, чем прод"

    for deps, locked in (
        (project["dependencies"], runtime),
        (project["optional-dependencies"]["dev"], dev),
    ):
        for requirement in map(Requirement, deps):
            version = locked.get(canonicalize_name(requirement.name))
            assert version is not None, f"{requirement.name} нет в lock-файле"
            assert requirement.specifier.contains(version), requirement
