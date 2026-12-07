"""Run a FIX acceptor over TCP or WebSocket.

    python examples/acceptor.py --transport tcp --port 9876
    python examples/acceptor.py --transport ws  --port 9876

This is a demo, not a deployment: it accepts plaintext because a local demo
has no certificates. ``ServerConfig.require_tls`` defaults to on, and it
should stay on for anything another machine can reach.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal

import structlog

from common import add_connection_args, start_acceptor
from fixwire.core.session import SessionConfig
from fixwire.logging import configure_logging
from fixwire.server import FIXServer, ServerConfig

logger = structlog.get_logger()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    add_connection_args(parser)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    configure_logging()

    fix_server = FIXServer(
        # One fresh config per session. FIXServer stamps the acceptor role,
        # so the factory only has to say who we are.
        lambda: SessionConfig(
            sender_comp_id="SERVER", target_comp_id="CLIENT"
        ),
        # Demo only: no certificates here, so plaintext has to be allowed.
        config=ServerConfig(require_tls=False),
    )

    listener = await start_acceptor(args, fix_server.serve_connection)
    logger.info("example.acceptor.ready",
                transport=args.transport,
                host=args.host,
                port=args.port)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    await stop.wait()
    logger.info("example.acceptor.stopping")
    await listener.stop()
    await fix_server.stop(timeout=5.0)


if __name__ == "__main__":
    asyncio.run(main())
