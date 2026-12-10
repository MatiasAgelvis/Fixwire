"""The ``fixwire`` command line.

Three verbs:

- ``check`` loads and validates the configuration and prints what ``serve``
  would actually use.
- ``serve`` runs an acceptor until SIGINT or SIGTERM.
- ``healthcheck`` probes ``/health/ready`` and exits 0 or 1, for a container
  ``HEALTHCHECK`` in an image that has no ``curl``.

Exit codes: 0 success, 2 configuration error, 1 runtime failure or unhealthy.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import signal
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import structlog
from pydantic import ValidationError

from fixwire import __version__
from fixwire.config import (
    LOG_LEVELS,
    AppConfig,
    ConfigError,
    build_storage,
    format_validation_error,
    load_config,
    resolve_message_handler,
)
from fixwire.core.session import SessionRole
from fixwire.health import HealthReport, HealthServer
from fixwire.logging import configure_logging
from fixwire.server import FIXServer, MessageHandler
from fixwire.transport import TcpServer, Transport
from fixwire.transport.tls import TLSError, build_ssl_context
from fixwire.transport.websocket import (
    WebSocketServer,
    WebSocketTransportAdapter,
)

logger = structlog.get_logger()

EXIT_OK = 0
EXIT_UNHEALTHY = 1
EXIT_CONFIG_ERROR = 2

TransportHandler = Callable[[Transport], Awaitable[None]]


def _common_parser() -> argparse.ArgumentParser:
    """Flags shared by every verb: they beat the file and the environment."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=None, metavar="PATH",
                        help="TOML configuration file")
    common.add_argument("--transport", choices=("tcp", "ws"), default=None,
                        help="Wire to use (overrides the file)")
    common.add_argument("--host", default=None, help="Listen address")
    common.add_argument("--port", type=int, default=None, help="Listen port")
    common.add_argument("--log-level", choices=LOG_LEVELS, default=None)
    # None when absent, so the flag can only turn JSON on, never off.
    common.add_argument("--log-json", action="store_true", default=None,
                        help="Log JSON instead of the console renderer")
    common.add_argument("--log-file", type=Path, default=None, metavar="PATH",
                        help="Write logs to this file (overrides the file)")
    return common


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser (also used by the tests)."""
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog="fixwire", description="FIX 4.4 session engine"
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser(
        "check",
        parents=[common],
        help="Validate the configuration and print it",
    )
    subcommands.add_parser(
        "serve",
        parents=[common],
        help="Run an acceptor until interrupted",
    )
    healthcheck = subcommands.add_parser(
        "healthcheck",
        help="Probe /health/ready: exit 0 when ready, 1 otherwise",
    )
    healthcheck.add_argument(
        "--config", type=Path, default=None, metavar="PATH",
        help="Read the probe address from this file",
    )
    healthcheck.add_argument(
        "--url", default=None,
        help="Probe URL (overrides --config)",
    )
    healthcheck.add_argument(
        "--timeout", type=float, default=2.0,
        help="Seconds to wait for an answer (default: 2)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``fixwire`` and ``python -m fixwire``."""
    args = build_parser().parse_args(argv)

    if args.command == "healthcheck":
        return _healthcheck(args)

    try:
        config = _load(args)
    except ConfigError as error:
        print(f"fixwire: {error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    if args.command == "check":
        try:
            resolved = _resolved(config)
        except ConfigError as error:
            print(f"fixwire: {error}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        print(json.dumps(resolved, indent=2))
        return EXIT_OK

    configure_logging(
        level=getattr(logging, config.log.level),
        json=config.log.json_output,
        logfile=config.log.file,
        max_bytes=config.log.max_bytes,
        backup_count=config.log.backup_count,
    )
    try:
        handler = (
            resolve_message_handler(config.server.on_message)
            if config.server.on_message is not None
            else None
        )
    except ConfigError as error:
        print(f"fixwire: {error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    # Platforms without signal handlers land here instead of on the
    # graceful path; the listener and the server still stop.
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_serve(config, handler))
    return EXIT_OK


def _healthcheck(args: argparse.Namespace) -> int:
    """Probe the readiness endpoint: 0 when ready, 1 when not."""
    if args.url is not None:
        url = args.url
    else:
        try:
            config = load_config(args.config) if args.config else None
        except ConfigError as error:
            print(f"fixwire: {error}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        if config is not None and not config.health.enabled:
            print(
                "fixwire: [health] is disabled; there is nothing to check",
                file=sys.stderr,
            )
            return EXIT_UNHEALTHY
        host = config.health.host if config is not None else "127.0.0.1"
        port = config.health.port if config is not None else 8080
        if host in ("0.0.0.0", "::"):
            # A listen address is not a destination.
            host = "127.0.0.1"
        url = f"http://{host}:{port}/health/ready"

    try:
        with urlopen(url, timeout=args.timeout) as response:
            print(response.read().decode("utf-8", "replace").strip())
            return EXIT_OK
    except HTTPError as error:
        # A 503 carries the reason; keep it in the container log.
        body = error.read().decode("utf-8", "replace").strip()
        print(body or f"HTTP {error.code}", file=sys.stderr)
        return EXIT_UNHEALTHY
    except (URLError, OSError, ValueError) as error:
        print(f"fixwire: health check failed for {url}: {error}",
              file=sys.stderr)
        return EXIT_UNHEALTHY


def _load(args: argparse.Namespace) -> AppConfig:
    return _apply_overrides(load_config(args.config), args)


def _apply_overrides(
    config: AppConfig, args: argparse.Namespace
) -> AppConfig:
    """Apply flags, then re-validate so a bad flag fails like a bad file."""
    data = config.model_dump(mode="python")
    transport = data["transport"]
    if args.transport is not None:
        transport["kind"] = args.transport
    if args.host is not None:
        transport["host"] = args.host
    if args.port is not None:
        transport["port"] = args.port
    log = data["log"]
    if args.log_level is not None:
        log["level"] = args.log_level
    if args.log_json is not None:
        log["json_output"] = args.log_json
    if args.log_file is not None:
        log["file"] = args.log_file

    try:
        return AppConfig.model_validate(data)
    except ValidationError as error:
        raise ConfigError(format_validation_error(error)) from error


def _resolved(config: AppConfig) -> dict[str, Any]:
    """What ``serve`` would use, including what the configuration implies."""
    transport = config.transport
    security = "plaintext"
    tls = config.tls_config(server_side=True)
    if tls is not None:
        # Building the context here is the preflight: a missing certificate
        # or a contradictory pair fails now, not at the first handshake.
        try:
            build_ssl_context(tls)
        except TLSError as error:
            raise ConfigError(f"transport.tls: {error}") from error
        security = "tls"

    if config.server.on_message is not None:
        # Resolving here is the same preflight as the certificate check: a
        # typo must fail ``check``, not the first order after startup.
        resolve_message_handler(config.server.on_message)

    return {
        "transport": {
            **transport.model_dump(mode="json"),
            "listener": f"{transport.kind}://{transport.host}:{transport.port}",
        },
        "session": config.session.model_dump(mode="json"),
        "server": config.server.model_dump(mode="json"),
        "storage": config.storage.model_dump(mode="json"),
        "health": (
            {
                "enabled": True,
                "endpoint": f"http://{config.health.host}:{config.health.port}",
            }
            if config.health.enabled
            else {"enabled": False}
        ),
        "log": config.log.model_dump(mode="json"),
        "effective": {
            "role": SessionRole.ACCEPTOR.value,
            "security": security,
        },
    }


async def _serve(
    config: AppConfig, handler: MessageHandler | None = None
) -> None:
    """Run the acceptor until a signal arrives."""
    storage = build_storage(config)
    fix_server = FIXServer(
        lambda: config.session_config(SessionRole.ACCEPTOR, storage=storage),
        config.server_config(),
        on_message=handler,
    )
    listener = await _start_listener(config, fix_server.serve_connection)
    health = await _start_health(config, listener, fix_server)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    transport = config.transport
    health_endpoint = (
        f"http://{config.health.host}:{health.port}" if health else None
    )
    logger.info("cli.serving",
                listener=f"{transport.kind}://{transport.host}:{transport.port}",
                security="tls" if transport.tls is not None else "plaintext",
                health=health_endpoint)

    await stop.wait()
    logger.info("cli.stopping")
    await _shutdown(
        health,
        fix_server,
        listener,
        timeout=float(config.session.logout_timeout),
    )


async def _shutdown(
    health: HealthServer | None,
    fix_server: FIXServer,
    listener: TcpServer | WebSocketServer,
    *,
    timeout: float,
) -> None:
    """Stop probes, then sessions, then the listener.

    Probes go first: an orchestrator should stop routing before the listener
    drains. Sessions go next, while the listener still holds their
    transports, so each can send a Logout and wait for the reply. Stopping
    the listener first would cancel the session handlers and skip the
    graceful logout entirely.
    """
    if health is not None:
        await health.stop()
    await fix_server.stop(timeout=timeout)
    await listener.stop()


async def _start_listener(
    config: AppConfig, handler: TransportHandler
) -> TcpServer | WebSocketServer:
    """Build and start the listener the configuration asks for."""
    transport = config.transport
    tls = config.tls_config(server_side=True)

    if transport.kind == "tcp":
        tcp = TcpServer(host=transport.host, port=transport.port, tls=tls)
        tcp.on_connection(handler)
        await tcp.start()
        return tcp

    ws = WebSocketServer(host=transport.host, port=transport.port, tls=tls)
    ws.on_connection(
        lambda connection: handler(WebSocketTransportAdapter(connection))
    )
    await ws.start()
    return ws


async def _start_health(
    config: AppConfig,
    listener: TcpServer | WebSocketServer,
    fix_server: FIXServer,
) -> HealthServer | None:
    """Start the probe listener, unless the configuration turns it off."""
    if not config.health.enabled:
        return None

    transport = config.transport

    def report() -> HealthReport:
        running = listener.is_running
        return HealthReport(
            ready=running,
            details={
                "listener": (
                    f"{transport.kind}://{transport.host}:{transport.port}"
                ),
                "listener_running": running,
                "sessions": fix_server.session_count,
            },
        )

    health = HealthServer(
        report=report,
        host=config.health.host,
        port=config.health.port,
    )
    await health.start()
    return health


if __name__ == "__main__":
    sys.exit(main())
