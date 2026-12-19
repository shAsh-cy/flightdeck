"""``flightdeck ui``: serve ui/dist and site/data read-only on 127.0.0.1.

Only GET and HEAD, only regular files inside the two roots, a fixed content type
table, and the Content-Security-Policy of the built index.html sent as a header.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Route

from flightdeck.contracts.errors import ConfigError

CONTENT_TYPES: Final = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}
# The policy itself contains single quotes ('self'), so the value runs to the same
# quote character that opened it.
_CSP: Final = re.compile(
    r"""<meta\s+http-equiv=["']Content-Security-Policy["']\s+content=(["'])(.+?)\1""",
    re.IGNORECASE | re.DOTALL,
)


def csp_of(index_html: str) -> str:
    """The policy declared in the page, so the header and the page never disagree."""
    match = _CSP.search(index_html)
    if match is None:
        raise ConfigError("index.html declares no Content-Security-Policy")
    return " ".join(match.group(2).split())


class StaticSite:
    """Maps URL paths to files: ``/data/...`` from the site data folder, the rest from dist."""

    def __init__(self, dist: Path, data: Path) -> None:
        index = dist / "index.html"
        if not index.is_file():
            raise ConfigError(f"no built UI at {dist}; run make ui-build first")
        self._dist = dist.resolve()
        self._data = data.resolve()
        self._headers = {
            "Content-Security-Policy": csp_of(index.read_text(encoding="utf-8")),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-cache",
        }

    def resolve(self, url_path: str) -> Path | None:
        """The file for ``url_path`` (already percent-decoded), or None. Hidden names,
        empty, ``.`` and ``..`` segments are refused before any file system access."""
        parts = [p for p in url_path.split("/") if p != ""] or ["index.html"]
        if any(p.startswith(".") or "\\" in p or "\x00" in p for p in parts):
            return None
        root, rel = (self._data, parts[1:]) if parts[0] == "data" else (self._dist, parts)
        if not rel:
            return None
        candidate = root.joinpath(*rel).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            return None
        return candidate

    async def endpoint(self, request: Request) -> Response:
        path = self.resolve(request.url.path)
        if path is None:
            return PlainTextResponse("not found", status_code=404, headers=self._headers)
        media_type = CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
        return FileResponse(path, media_type=media_type, headers=self._headers)

    def app(self) -> Starlette:
        return Starlette(routes=[Route("/{path:path}", self.endpoint, methods=["GET", "HEAD"])])


__all__ = ["CONTENT_TYPES", "StaticSite", "csp_of"]
