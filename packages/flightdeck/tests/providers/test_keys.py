"""KeySource: environment variables, private key files, and keys that never print."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError
from flightdeck.providers import ApiKey, KeySource

SECRET = "sk-test-0123456789abcdef"


def config(**kwargs: str) -> ProviderConfig:
    return ProviderConfig(kind="openai", model="m", base_url="https://api.groq.com/openai/v1", **kwargs)


def key_file(directory: Path, mode: int, content: str = SECRET + "\n") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "key"
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def test_key_from_environment_variable(repo: Path) -> None:
    key = KeySource({"GROQ_API_KEY": f"  {SECRET} "}, repo).load(config(api_key_env="GROQ_API_KEY"))
    assert key is not None
    assert key.reveal() == SECRET


def test_missing_environment_variable_names_the_variable(repo: Path) -> None:
    with pytest.raises(ConfigError, match="GROQ_API_KEY is not set"):
        KeySource({}, repo).load(config(api_key_env="GROQ_API_KEY"))


def test_no_key_configured_means_no_key(repo: Path) -> None:
    assert KeySource({"GROQ_API_KEY": SECRET}, repo).load(config()) is None


def test_both_sources_configured_is_ambiguous(repo: Path, tmp_path: Path) -> None:
    path = key_file(tmp_path / "keys", 0o600)
    with pytest.raises(ConfigError, match="not both"):
        KeySource({"K": SECRET}, repo).load(config(api_key_env="K", api_key_file=str(path)))


def test_key_from_private_file_outside_the_repository(repo: Path, tmp_path: Path) -> None:
    path = key_file(tmp_path / "keys", 0o600)
    key = KeySource({}, repo).load(config(api_key_file=str(path)))
    assert key is not None
    assert key.reveal() == SECRET


def test_read_only_private_file_is_accepted(repo: Path, tmp_path: Path) -> None:
    path = key_file(tmp_path / "keys", 0o400)
    assert KeySource({}, repo).load(config(api_key_file=str(path))) is not None


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o660])
def test_file_readable_by_others_is_refused(repo: Path, tmp_path: Path, mode: int) -> None:
    path = key_file(tmp_path / "keys", mode)
    with pytest.raises(ConfigError, match="mode 600") as info:
        KeySource({}, repo).load(config(api_key_file=str(path)))
    assert SECRET not in str(info.value)


def test_file_inside_the_repository_is_refused_even_when_private(repo: Path) -> None:
    path = key_file(repo / "secrets", 0o600)
    with pytest.raises(ConfigError, match="inside the repository"):
        KeySource({}, repo).load(config(api_key_file=str(path)))


def test_symlink_out_of_the_repository_to_a_file_inside_is_refused(repo: Path, tmp_path: Path) -> None:
    target = key_file(repo / "secrets", 0o600)
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(ConfigError, match="inside the repository"):
        KeySource({}, repo).load(config(api_key_file=str(link)))


def test_missing_file_and_directory_are_refused(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot be read"):
        KeySource({}, repo).load(config(api_key_file=str(tmp_path / "absent")))
    with pytest.raises(ConfigError, match="not a regular file"):
        KeySource({}, repo).load(config(api_key_file=str(tmp_path)))


def test_empty_key_file_is_refused(repo: Path, tmp_path: Path) -> None:
    path = key_file(tmp_path / "keys", 0o600, content="\n")
    with pytest.raises(ConfigError, match="empty"):
        KeySource({}, repo).load(config(api_key_file=str(path)))


def test_home_directory_is_expanded(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    key_file(home / ".config", 0o600)
    monkeypatch.setenv("HOME", str(home))
    key = KeySource({}, repo).load(config(api_key_file="~/.config/key"))
    assert key is not None
    assert key.reveal() == SECRET


def test_api_key_never_prints_its_value() -> None:
    key = ApiKey(SECRET)
    assert SECRET not in repr(key)
    assert SECRET not in str(key)
    assert SECRET not in f"{key} {key!r}"


def test_key_file_check_uses_the_real_permission_bits(repo: Path, tmp_path: Path) -> None:
    path = key_file(tmp_path / "keys", 0o600)
    os.chmod(path, 0o620)  # noqa: PTH101 - exercising the raw syscall path
    with pytest.raises(ConfigError):
        KeySource({}, repo).load(config(api_key_file=str(path)))
