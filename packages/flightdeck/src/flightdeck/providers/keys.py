"""Where API keys come from: an environment variable or a private file outside the repository.

A key is held in an ApiKey, whose repr and str hide the value, so a key that
ends up in a log call or an exception message prints as a placeholder.
"""

from __future__ import annotations

import stat
from collections.abc import Mapping
from pathlib import Path

from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError

__all__ = ["ApiKey", "KeySource"]

_GROUP_OR_OTHER = stat.S_IRWXG | stat.S_IRWXO


class ApiKey:
    """An API key. ``reveal`` is called in one place: building the Authorization header."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not value:
            raise ConfigError("an API key must not be empty")
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "ApiKey(<hidden>)"

    __str__ = __repr__


class KeySource:
    """Loads the key a ProviderConfig names.

    ``environ`` is injected so tests never touch the real environment;
    ``repository_root`` is where key files must not be, because anything there
    can end up committed.
    """

    __slots__ = ("_environ", "_root")

    def __init__(self, environ: Mapping[str, str], repository_root: Path) -> None:
        self._environ = environ
        self._root = repository_root.resolve()

    def load(self, config: ProviderConfig) -> ApiKey | None:
        """The configured key, or None when the provider needs none (a local server)."""
        if config.api_key_env and config.api_key_file:
            raise ConfigError("set api_key_env or api_key_file, not both")
        if config.api_key_env:
            return self._from_env(config.api_key_env)
        if config.api_key_file:
            return self._from_file(Path(config.api_key_file).expanduser())
        return None

    def _from_env(self, name: str) -> ApiKey:
        value = self._environ.get(name, "").strip()
        if not value:
            raise ConfigError(f"environment variable {name} is not set")
        return ApiKey(value)

    def _from_file(self, path: Path) -> ApiKey:
        resolved = path.resolve()
        if resolved.is_relative_to(self._root):
            raise ConfigError(f"API key file {path} is inside the repository; move it outside")
        try:
            info = resolved.stat()
        except OSError as exc:
            raise ConfigError(f"API key file {path} cannot be read: {exc.strerror}") from exc
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError(f"API key file {path} is not a regular file")
        if info.st_mode & _GROUP_OR_OTHER:
            raise ConfigError(f"API key file {path} must be mode 600 (chmod 600 {path})")
        return ApiKey(resolved.read_text(encoding="utf-8").strip())
