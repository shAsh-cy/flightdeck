"""Rotating, size-capped logs under <local_dir>/logs, with every message redacted (I4)."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path
from typing import Final

from flightdeck.contracts.config import RetentionConfig
from flightdeck.runner.observe import redact_text
from flightdeck_core.types import Redactor

LOG_NAME: Final = "flightdeck.log"
_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class RedactingFilter(logging.Filter):
    """Formats each record's message once and runs it through the redactor, so neither
    the message nor its arguments can carry a secret into the file."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self._redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_text(self._redactor, record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = redact_text(
                self._redactor, logging.Formatter().formatException(record.exc_info)
            )
            record.exc_info = None
        return True


class FlightdeckLogHandler(logging.handlers.RotatingFileHandler):
    """Marks the handler configure_logging installs, so configuring twice replaces it."""


def configure_logging(log_dir: Path, retention: RetentionConfig, redactor: Redactor) -> logging.Handler:
    """Attach one rotating file handler to the ``flightdeck`` logger, replacing any earlier
    one. Returns it so a caller can remove it again."""
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("flightdeck")
    for old in [h for h in root.handlers if isinstance(h, FlightdeckLogHandler)]:
        root.removeHandler(old)
        old.close()
    handler = FlightdeckLogHandler(
        log_dir / LOG_NAME,
        maxBytes=retention.log_max_bytes,
        backupCount=retention.log_backups,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter(_FORMAT))
    handler.addFilter(RedactingFilter(redactor))
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return handler


__all__ = ["LOG_NAME", "FlightdeckLogHandler", "RedactingFilter", "configure_logging"]
