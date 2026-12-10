"""Subscribe to the toy venue and print the quotes it publishes.

    python examples/driver.py --transport tcp --port 9876 --symbol EURUSD
    python examples/driver.py --port 9876 --symbol EURUSD --sender CLIENT2

Logs on, sends one MarketDataRequest, prints each snapshot until the time
runs out (or Ctrl-C), then logs out. Give each concurrent instance its own
``--sender``: the venue rejects a duplicate logon for the same identity.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal

import structlog

from common import add_connection_args, initiator_transport
from fixwire.core.message import FIXMessage
from fixwire.core.session import FIXSession, SessionConfig
from fixwire.core.tags import MsgType, Tags
from fixwire.logging import configure_logging
from fixwire.runner import FIXSessionRunner
from toy_venue import market_data_request

logger = structlog.get_logger()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    add_connection_args(parser)
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--sender", default="CLIENT")
    parser.add_argument("--target", default="VENUE")
    parser.add_argument(
        "--seconds", type=float, default=5.0,
        help="How long to listen (default: 5)",
    )
    parser.add_argument(
        "--quiet", action="store_true",
        help="Print quotes only, without session logs",
    )
    return parser.parse_args()


def _print_snapshot(sender: str, msg: FIXMessage) -> None:
    """Print a market data full refresh; ignore session traffic."""
    if msg.msg_type != MsgType.MARKET_DATA_SNAPSHOT_FULL_REFRESH:
        return
    entries = {
        entry[Tags.MD_ENTRY_TYPE]: entry[Tags.MD_ENTRY_PX]
        for entry in msg.group(Tags.NO_MD_ENTRIES)
    }
    print(
        f"[{sender}] {msg.get(Tags.SYMBOL)}  "
        f"bid={entries.get('0', '-')}  ask={entries.get('1', '-')}  "
        f"seq={msg.sequence}",
        flush=True,
    )


async def main() -> None:
    args = parse_args()
    configure_logging(level=logging.WARNING if args.quiet else logging.INFO)

    session = FIXSession(
        SessionConfig(
            sender_comp_id=args.sender, target_comp_id=args.target
        )
    )
    session.on_message(lambda msg: _print_snapshot(args.sender, msg))
    runner = FIXSessionRunner(session, initiator_transport(args))

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    await runner.connect()
    await session.send(market_data_request(args.symbol))
    logger.info("example.driver.subscribed", symbol=args.symbol)

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=args.seconds)

    await runner.disconnect()
    logger.info("example.driver.done")


if __name__ == "__main__":
    asyncio.run(main())
