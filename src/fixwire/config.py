"""Operator-facing configuration.

One TOML file, environment overrides, validated once at startup. The
precedence is fixed and boring on purpose:

    defaults  <  file  <  environment  <  command-line flags

Environment keys mirror the file with ``__`` between levels, so
``FIXWIRE_SESSION__SENDER_COMP_ID`` sets ``session.sender_comp_id``.

The models here are the operator's view. They are converted to the engine's
dataclasses at the edge (``session_config``, ``server_config``,
``tls_config``), so the engine never depends on pydantic.
"""

from __future__ import annotations

import importlib
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from fixwire.core.outbox import DEFAULT_MAX_MESSAGES, Outbox
from fixwire.core.sequence import SequenceStore
from fixwire.core.session import SessionConfig, SessionRole
from fixwire.persistence import FileOutbox, FileSequenceStore
from fixwire.server import MessageHandler, ServerConfig
from fixwire.transport.tls import TLSConfig

ENV_PREFIX = "FIXWIRE_"

LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")


class ConfigError(Exception):
    """The configuration cannot be used. The message is operator-facing."""


class LogSettings(BaseModel):
    """Logging output: level, renderer, and an optional file sink."""

    model_config = ConfigDict(extra="forbid")

    level: str = "INFO"
    # Not ``json``: pydantic warns because BaseModel already has that name.
    json_output: bool = False
    # Unset means stdout, which is what containers and systemd expect.
    file: Path | None = None
    # Filesystem-size rotation. 0 keeps a single file; only meaningful with
    # ``file``, which the validator below enforces rather than ignores.
    max_bytes: int = Field(default=0, ge=0)
    backup_count: int = Field(default=5, ge=0)

    @field_validator("level")
    @classmethod
    def _known_level(cls, value: str) -> str:
        level = value.upper()
        if level not in LOG_LEVELS:
            raise ValueError(
                f"unknown level {value!r}; use one of {', '.join(LOG_LEVELS)}"
            )
        return level

    @model_validator(mode="after")
    def _rotation_needs_a_file(self) -> LogSettings:
        """Refuse rotation settings that stdout would silently drop."""
        if self.file is None and self.max_bytes > 0:
            raise ValueError(
                "log.max_bytes requires log.file: rotating stdout has no "
                "meaning. Set log.file or leave max_bytes at 0."
            )
        return self


class TLSSettings(BaseModel):
    """Where the certificates live. Verification is never configurable."""

    model_config = ConfigDict(extra="forbid")

    ca_file: Path | None = None
    cert_file: Path | None = None
    key_file: Path | None = None
    require_client_cert: bool = False


class TransportSettings(BaseModel):
    """Which wire to listen on."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["tcp", "ws"] = "tcp"
    host: str = "0.0.0.0"
    port: int = Field(default=9876, ge=1, le=65535)
    tls: TLSSettings | None = None


class SessionSettings(BaseModel):
    """Per-session tuning. Identities have no defaults on purpose."""

    model_config = ConfigDict(extra="forbid")

    sender_comp_id: str = Field(min_length=1)
    target_comp_id: str = Field(min_length=1)
    heartbeat_interval: int = Field(default=30, ge=0)
    logon_timeout: int = Field(default=10, ge=1)
    logout_timeout: int = Field(default=10, ge=1)
    max_retries: int = Field(default=3, ge=1)
    retry_delay: float = Field(default=1.0, gt=0)
    send_queue_size: int | None = Field(default=10_000, ge=1)
    callback_queue_size: int | None = Field(default=10_000, ge=1)
    reset_seq_num: bool = False


class ServerSettings(BaseModel):
    """Admission policy for the acceptor."""

    model_config = ConfigDict(extra="forbid")

    max_sessions: int = Field(default=100, ge=1)
    require_tls: bool = True
    # ``module:callable`` for application messages. Imported at startup so a
    # typo fails the process, not the first order. See resolve_message_handler.
    on_message: str | None = None

    @field_validator("on_message")
    @classmethod
    def _handler_reference_is_well_formed(
        cls, value: str | None
    ) -> str | None:
        """Check the ``module:callable`` shape; importability is checked later."""
        if value is None:
            return None
        module, separator, attribute = value.partition(":")
        if not separator or not module or not attribute:
            raise ValueError(
                "on_message must be 'module:callable', for example "
                f"'myapp.handlers:on_message'; got {value!r}"
            )
        return value


class HealthSettings(BaseModel):
    """Liveness and readiness endpoint for orchestrators."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)


class StorageSettings(BaseModel):
    """Where durable state lives between runs. Unset means in memory."""

    model_config = ConfigDict(extra="forbid")

    sequence_dir: Path | None = None
    outbox_dir: Path | None = None
    # FileOutbox silently floors at 2; a smaller value would be a lie.
    outbox_max_messages: int = Field(default=DEFAULT_MAX_MESSAGES, ge=2)
    fsync: bool = False


class AppConfig(BaseModel):
    """The whole configuration, as an operator writes it."""

    model_config = ConfigDict(extra="forbid")

    log: LogSettings = Field(default_factory=LogSettings)
    transport: TransportSettings = Field(default_factory=TransportSettings)
    session: SessionSettings
    server: ServerSettings = Field(default_factory=ServerSettings)
    health: HealthSettings = Field(default_factory=HealthSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)

    @model_validator(mode="after")
    def _tls_is_configured_when_required(self) -> AppConfig:
        """Refuse a configuration that would reject every connection.

        ``require_tls`` defaults to on, so a plaintext deployment must say
        so. Catching the contradiction here turns a silent refusal at
        connect time into a startup error an operator can read.
        """
        if self.server.require_tls and self.transport.tls is None:
            raise ValueError(
                "server.require_tls is true but transport.tls is not "
                "configured: every connection would be refused. Set "
                "require_tls = false for a plaintext deployment."
            )
        return self

    # --- Engine dataclasses ---

    def tls_config(self, *, server_side: bool) -> TLSConfig | None:
        """Build the engine's TLS settings, or ``None`` for plaintext."""
        tls = self.transport.tls
        if tls is None:
            return None
        return TLSConfig(
            ca_file=tls.ca_file,
            cert_file=tls.cert_file,
            key_file=tls.key_file,
            verify=True,
            server_side=server_side,
            require_client_cert=tls.require_client_cert,
        )

    def session_config(
        self, role: SessionRole, *, storage: Storage | None = None
    ) -> SessionConfig:
        """Build a fresh session config for one connection.

        ``storage`` carries the durable stores built once per process; when
        omitted the session falls back to the in-memory defaults. The
        stores are shared across sessions because they are keyed by session
        identity internally.
        """
        session = self.session
        config = SessionConfig(
            sender_comp_id=session.sender_comp_id,
            target_comp_id=session.target_comp_id,
            role=role,
            heartbeat_interval=session.heartbeat_interval,
            logon_timeout=session.logon_timeout,
            logout_timeout=session.logout_timeout,
            reset_seq_num=session.reset_seq_num,
            max_retries=session.max_retries,
            retry_delay=session.retry_delay,
            send_queue_size=session.send_queue_size,
            callback_queue_size=session.callback_queue_size,
        )
        if storage is None:
            return config
        changes: dict[str, Any] = {}
        if storage.sequence_store is not None:
            changes["sequence_store"] = storage.sequence_store
        if storage.outbox is not None:
            changes["outbox"] = storage.outbox
        return replace(config, **changes)

    def server_config(self) -> ServerConfig:
        """Build the engine's server settings."""
        return ServerConfig(
            max_sessions=self.server.max_sessions,
            require_tls=self.server.require_tls,
        )


@dataclass(frozen=True)
class Storage:
    """Durable stores, built once and shared by every session.

    ``None`` means "use the engine default", which is in-memory. Both
    stores key their records by session identity, so one instance serves
    every connection in the process without collisions.
    """

    sequence_store: SequenceStore | None = None
    outbox: Outbox | None = None


def resolve_message_handler(spec: str) -> MessageHandler:
    """Resolve a ``module:callable`` reference into the application handler.

    The import happens at startup, not on the first message: a typo or a
    missing dependency must stop the process with a readable error rather
    than surface later as a dropped order.

    Raises:
        ConfigError: The module cannot be imported, the attribute is missing,
            or it is not callable.
    """
    module_name, _, attribute = spec.partition(":")
    try:
        module = importlib.import_module(module_name)
    except Exception as error:  # operator-facing: any failure is fatal
        raise ConfigError(
            f"server.on_message: cannot import {module_name!r}: {error}"
        ) from error
    handler = getattr(module, attribute, None)
    if not hasattr(module, attribute):
        raise ConfigError(
            f"server.on_message: {module_name!r} has no attribute "
            f"{attribute!r}"
        )
    if not callable(handler):
        raise ConfigError(f"server.on_message: {spec!r} is not callable")
    return cast(MessageHandler, handler)


def build_storage(config: AppConfig) -> Storage:
    """Construct the file-backed stores the configuration asks for.

    A store is built only when its directory is set: an unset directory
    means the session keeps that state in memory, so a restart starts over.
    """
    settings = config.storage
    return Storage(
        sequence_store=(
            FileSequenceStore(settings.sequence_dir, fsync=settings.fsync)
            if settings.sequence_dir is not None
            else None
        ),
        outbox=(
            FileOutbox(
                settings.outbox_dir,
                max_messages=settings.outbox_max_messages,
                fsync=settings.fsync,
            )
            if settings.outbox_dir is not None
            else None
        ),
    )


def load_config(
    path: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> AppConfig:
    """Load, merge and validate the configuration.

    Args:
        path: TOML file to read. ``None`` starts from defaults and the
            environment only.
        environ: Environment to read overrides from; ``os.environ`` when
            omitted. Tests pass a mapping.

    Raises:
        ConfigError: The file is unreadable or malformed, or the merged
            result is invalid. The message names the offending keys.
    """
    data: dict[str, Any] = {}
    if path is not None:
        data = _read_toml(path)

    environment = environ if environ is not None else os.environ
    merged = _deep_merge(data, _environment_layer(environment))
    try:
        return AppConfig.model_validate(merged)
    except ValidationError as error:
        raise ConfigError(format_validation_error(error)) from error


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError as error:
        raise ConfigError(f"config file not found: {path}") from error
    except IsADirectoryError as error:
        raise ConfigError(f"config path is a directory: {path}") from error
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error}") from error
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from error


def _environment_layer(environ: Mapping[str, str]) -> dict[str, Any]:
    """Turn ``FIXWIRE_A__B=v`` entries into ``{"a": {"b": "v"}}``."""
    layer: dict[str, Any] = {}
    for key, value in environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        parts = [part.lower() for part in key[len(ENV_PREFIX):].split("__")]
        if not all(parts):
            continue
        node = layer
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = value
    return layer


def _deep_merge(
    base: Mapping[str, Any], override: Mapping[str, Any]
) -> dict[str, Any]:
    """Merge ``override`` onto ``base``, recursing into tables."""
    merged = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = _deep_merge(current, value)
        else:
            merged[key] = value
    return merged


def format_validation_error(error: ValidationError) -> str:
    """One line per problem, prefixed by the dotted path that caused it."""
    lines = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"]) or "<root>"
        lines.append(f"{location}: {item['msg']}")
    return "invalid configuration:\n  " + "\n  ".join(lines)
