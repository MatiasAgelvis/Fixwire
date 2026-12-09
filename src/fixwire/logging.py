"""structlog configuration for FIXwire's audit events.

The library emits events but does not decide where they go. An application
configures rendering once at startup; see ``docs/AUDIT_LOGGING.md`` for the
event taxonomy and level meanings.

Structlog events and third-party stdlib ``logging`` records are rendered by
one formatter onto one handler. That keeps a deployment to a single log
stream instead of structlog on stdout and library noise on stderr.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

import structlog

# Marks the handler this module installed, so a second call replaces it
# instead of stacking another one on the root logger.
_OUR_HANDLER = "_fixwire_handler"


def configure_logging(
    *,
    level: int = logging.INFO,
    json: bool = False,
    logfile: Path | None = None,
    max_bytes: int = 0,
    backup_count: int = 5,
) -> None:
    """Configure structlog and stdlib logging to share one destination.

    Safe to call more than once; later calls replace the configuration.

    Args:
        level: Minimum level to emit, as a ``logging`` constant. ``DEBUG``
            carries per-message traces and scales with traffic, so it is
            normally a deliberate, time-boxed setting.
        json: Render one JSON object per line. Use it when shipping to a
            collector; the console renderer is for humans reading a
            terminal.
        logfile: Write to this file instead of stdout. Parent directories
            are created. Unset keeps the default stdout stream.
        max_bytes: Rotate the file once it reaches this size. ``0`` keeps a
            single file. Only meaningful with ``logfile``.
        backup_count: Rotated files to keep. Only meaningful when rotating.
    """
    handler = _build_handler(logfile, max_bytes, backup_count)
    renderer = (
        structlog.processors.JSONRenderer()
        if json
        else structlog.dev.ConsoleRenderer(colors=_stream_is_a_tty(handler))
    )
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=[
                structlog.contextvars.merge_contextvars,
                structlog.stdlib.add_log_level,
                structlog.processors.TimeStamper(fmt="iso", utc=True),
            ],
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                renderer,
            ],
        )
    )
    _install_handler(handler, level)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def _build_handler(
    logfile: Path | None, max_bytes: int, backup_count: int
) -> logging.Handler:
    """Pick the handler the application asked for."""
    if logfile is None:
        return logging.StreamHandler(sys.stdout)

    path = Path(logfile)
    path.parent.mkdir(parents=True, exist_ok=True)
    if max_bytes > 0:
        return logging.handlers.RotatingFileHandler(
            path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
    return logging.FileHandler(path, encoding="utf-8")


def _install_handler(handler: logging.Handler, level: int) -> None:
    """Put ``handler`` on the root logger, replacing a previous one of ours."""
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _OUR_HANDLER, False):
            root.removeHandler(existing)
            existing.close()
    setattr(handler, _OUR_HANDLER, True)
    root.addHandler(handler)
    root.setLevel(level)


def _stream_is_a_tty(handler: logging.Handler) -> bool:
    """Colours only when a human is looking at a terminal, never in a file."""
    stream = getattr(handler, "stream", None)
    isatty = getattr(stream, "isatty", None)
    return bool(isatty is not None and isatty())
