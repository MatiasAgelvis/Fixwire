"""Run a FIX initiator: log on, heartbeat, log out on Ctrl-C.

    python examples/initiator.py --transport tcp --port 9876

If the acceptor goes away, the initiator logs the drop and retries with
jittered backoff (``FIXSessionRunner.reconnect``). Start the acceptor again
and it comes back.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal

import structlog

from common import add_connection_args, initiator_transport
from fixwire.core.message import FIXMessage
from fixwire.core.session import FIXSession, SessionConfig
from fixwire.logging import configure_logging
from fixwire.runner import FIXSessionRunner

logger = structlog.get_logger()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    add_connection_args(parser)
    parser.add_argument(
        "--heartbeat",
        type=int,
        default=5,
        help="HeartBtInt in seconds (default: 5)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=10,
        help="Reconnect attempts before giving up (default: 10)",
    )
    return parser.parse_args()


def _log_inbound(msg: FIXMessage) -> None:
    logger.info("example.inbound", msg_type=msg.msg_type, seq=msg.sequence)


async def main() -> None:
    args = parse_args()
    configure_logging()

    session = FIXSession(
        SessionConfig(
            sender_comp_id="CLIENT",
            target_comp_id="SERVER",
            heartbeat_interval=args.heartbeat,
            # The runner's default is 3 attempts (~2s). A human restarting
            # the acceptor needs longer than that.
            max_retries=args.retries,
        )
    )
    session.on_message(_log_inbound)
    runner = FIXSessionRunner(session, initiator_transport(args))

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    try:
        await runner.connect()
    except Exception as e:
        logger.error("example.initiator.connect_failed",
                     error=str(e),
                     transport=args.transport,
                     port=args.port)
        raise SystemExit(1) from e

    logger.info("example.initiator.logged_on", transport=args.transport)

    async def keep_alive() -> None:
        """Reconnect after a drop until the user asks us to stop."""
        while not stop.is_set():
            await runner.wait_closed()
            if stop.is_set():
                return
            logger.warning("example.initiator.disconnected")
            try:
                await runner.reconnect()
            except Exception as e:
                logger.error("example.initiator.reconnect_failed",
                             error=str(e))
                return
            logger.info("example.initiator.reconnected")

    watcher = asyncio.create_task(keep_alive())
    await stop.wait()
    watcher.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await watcher

    await runner.disconnect()
    logger.info("example.initiator.logged_out")


if __name__ == "__main__":
    asyncio.run(main())
