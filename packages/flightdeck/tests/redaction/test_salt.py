"""SaltStore: created once with mode 600, kept outside the repository."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from flightdeck.contracts.config import RedactionConfig
from flightdeck.redaction import SaltFileError, SaltStore
from flightdeck.redaction.salt import SALT_BYTES


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def test_first_use_creates_a_private_salt_and_later_uses_read_it(tmp_path: Path, repo: Path) -> None:
    store = SaltStore(str(tmp_path / "cfg" / "salt"), repo)
    salt = store.load()
    assert len(salt) == SALT_BYTES
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert SaltStore(str(store.path), repo).load() == salt
    assert [p.name for p in store.path.parent.iterdir()] == ["salt"]


def test_salt_path_expands_home(tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    store = SaltStore.from_config(RedactionConfig(salt_file="~/.config/fd/salt"), repo)
    assert store.path == tmp_path / "home" / ".config" / "fd" / "salt"
    assert len(store.load()) == SALT_BYTES


def test_salt_inside_the_repository_is_refused(repo: Path) -> None:
    with pytest.raises(SaltFileError, match="inside the repository"):
        SaltStore(str(repo / ".salt"), repo).load()
    assert not (repo / ".salt").exists()


def test_symlink_into_the_repository_is_refused(tmp_path: Path, repo: Path) -> None:
    target = repo / "salt"
    target.write_bytes(b"x" * 32)
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(SaltFileError, match="inside the repository"):
        SaltStore(str(link), repo).load()


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660])
def test_salt_readable_by_others_is_refused(tmp_path: Path, repo: Path, mode: int) -> None:
    path = tmp_path / "salt"
    path.write_bytes(b"x" * 32)
    path.chmod(mode)
    with pytest.raises(SaltFileError, match="chmod 600"):
        SaltStore(str(path), repo).load()


def test_short_salt_is_refused(tmp_path: Path, repo: Path) -> None:
    path = tmp_path / "salt"
    path.write_bytes(b"x" * 8)
    path.chmod(0o600)
    with pytest.raises(SaltFileError, match="fewer than"):
        SaltStore(str(path), repo).load()


def test_salt_that_is_not_a_regular_file_is_refused(tmp_path: Path, repo: Path) -> None:
    fifo = tmp_path / "salt"
    os.mkfifo(fifo, 0o600)
    with pytest.raises(SaltFileError, match="regular file"):
        SaltStore(str(fifo), repo).load()


def test_concurrent_creation_keeps_the_first_salt(
    tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "salt"
    winner = b"w" * 32
    real_link = os.link

    def racing_link(src: str, dst: Path) -> None:
        path.write_bytes(winner)
        path.chmod(0o600)
        real_link(src, dst)

    monkeypatch.setattr(os, "link", racing_link)
    assert SaltStore(str(path), repo).load() == winner
    assert [p.name for p in tmp_path.iterdir() if p.name != "repo"] == ["salt"]
