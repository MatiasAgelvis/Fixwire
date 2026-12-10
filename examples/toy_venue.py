"""A toy FIX venue: quotes a random walk to subscribed clients.

The venue is an *application*: it knows what a symbol is, which is exactly
what the engine must not. It plugs into ``FIXServer.on_message`` and answers
MarketDataRequest with MarketDataSnapshotFullRefresh, so the repeating-group
support is exercised end to end.

    python examples/toy_venue.py --transport tcp --port 9876
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import random
import signal

import structlog

from common import add_connection_args, start_acceptor
from fixwire.core.message import FIXMessage
from fixwire.core.session import FIXSession, SessionConfig, SessionStatus
from fixwire.core.tags import MsgType, Tags
from fixwire.logging import configure_logging
from fixwire.server import FIXServer, ServerConfig
from random_walk import PriceWalk

logger = structlog.get_logger()

DEFAULT_SYMBOL = "EURUSD"


def market_data_request(
    symbol: str, req_id: str = "DEMO", *, subscribe: bool = True
) -> FIXMessage:
    """Build the MarketDataRequest a client sends to the venue."""
    msg = FIXMessage()
    msg.msg_type = MsgType.MARKET_DATA_REQUEST
    msg[Tags.MD_REQ_ID] = req_id
    msg[Tags.SUBSCRIPTION_REQUEST_TYPE] = "1" if subscribe else "2"
    msg[Tags.MARKET_DEPTH] = "0"
    msg[Tags.SYMBOL] = symbol
    return msg


class Venue:
    """Quotes every subscribed session from a per-symbol price walk."""

    def __init__(
        self, walks: dict[str, PriceWalk], *, update_interval: float = 1.0
    ) -> None:
        """Initialize the venue.

        Args:
            walks: One price simulation per quoted symbol.
            update_interval: Seconds between publishes, used by the runner.
        """
        self.walks = walks
        self.update_interval = update_interval
        # session -> {symbol: req_id}. FIXSession hashes by identity, so a
        # session that disconnects is pruned on the next publish.
        self._subscriptions: dict[FIXSession, dict[str, str]] = {}

    async def handle(self, session: FIXSession, msg: FIXMessage) -> None:
        """``FIXServer.on_message`` hook: answer application traffic."""
        if msg.msg_type == MsgType.MARKET_DATA_REQUEST:
            await self._handle_request(session, msg)
        elif msg.msg_type == MsgType.NEW_ORDER_SINGLE:
            # A real venue would price the order; this one only quotes.
            logger.info("example.venue.trading_not_enabled",
                        client=session.config.target_comp_id)

    async def _handle_request(
        self, session: FIXSession, msg: FIXMessage
    ) -> None:
        symbol = msg.get(Tags.SYMBOL)
        req_id = msg.get(Tags.MD_REQ_ID, symbol)
        request_type = msg.get(Tags.SUBSCRIPTION_REQUEST_TYPE, "1")

        if symbol not in self.walks:
            logger.warning("example.venue.unknown_symbol", symbol=symbol)
            return

        if request_type == "2":  # unsubscribe
            self._subscriptions.get(session, {}).pop(symbol, None)
            return

        if request_type == "1":  # subscribe
            self._subscriptions.setdefault(session, {})[symbol] = req_id

        # Snapshot requests and new subscriptions both get one full refresh.
        await session.send(self.snapshot(symbol, req_id))

    def snapshot(self, symbol: str, req_id: str) -> FIXMessage:
        """A full refresh with a bid and an ask for ``symbol``."""
        bid, ask = self.walks[symbol].quote()
        msg = FIXMessage()
        msg.msg_type = MsgType.MARKET_DATA_SNAPSHOT_FULL_REFRESH
        msg[Tags.MD_REQ_ID] = req_id
        msg[Tags.SYMBOL] = symbol
        self._entry(msg, "0", bid)  # bid
        self._entry(msg, "1", ask)  # offer
        return msg

    @staticmethod
    def _entry(msg: FIXMessage, entry_type: str, price: float) -> None:
        entry = msg.add_group(Tags.NO_MD_ENTRIES)
        entry[Tags.MD_ENTRY_TYPE] = entry_type
        entry[Tags.MD_ENTRY_PX] = f"{price:.6f}"
        entry[Tags.MD_ENTRY_SIZE] = "1000000"

    async def publish(self) -> int:
        """Advance every quoted symbol once, then send one snapshot each.

        Returns:
            How many snapshots were queued.
        """
        symbols = {
            symbol
            for subscriptions in self._subscriptions.values()
            for symbol in subscriptions
        }
        # Sorted so the fan-out order is stable; with seeded walks the price
        # sequence is reproducible across runs.
        for symbol in sorted(symbols):
            self.walks[symbol].next_mid()

        sent = 0
        for session, subscriptions in list(self._subscriptions.items()):
            if session.status != SessionStatus.LOGGED_ON:
                self._subscriptions.pop(session, None)
                continue
            for symbol, req_id in list(subscriptions.items()):
                await session.send(self.snapshot(symbol, req_id))
                sent += 1
        return sent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    add_connection_args(parser)
    parser.add_argument(
        "--symbols", default=DEFAULT_SYMBOL,
        help="Comma-separated instruments (default: EURUSD)",
    )
    parser.add_argument(
        "--price", type=float, default=1.1000,
        help="Starting mid for every symbol (default: 1.1000)",
    )
    parser.add_argument(
        "--step", type=float, default=0.0010,
        help="Maximum movement per tick (default: 0.0010)",
    )
    parser.add_argument(
        "--seed", type=int, default=None,
        help="Seed the price walk so runs are reproducible",
    )
    parser.add_argument(
        "--interval", type=float, default=1.0,
        help="Seconds between updates (default: 1)",
    )
    parser.add_argument("--sender", default="VENUE")
    return parser.parse_args()


async def _tick(venue: Venue, stop: asyncio.Event) -> None:
    """Publish on a fixed cadence until shutdown."""
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                stop.wait(), timeout=venue.update_interval
            )
        if stop.is_set():
            return
        await venue.publish()


async def main() -> None:
    args = parse_args()
    configure_logging()

    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]

    def price_walk(symbol: str) -> PriceWalk:
        # Per-symbol RNG derived from the seed. ``random.Random`` hashes a
        # string seed with sha512, so this is stable across processes.
        rng = (
            None if args.seed is None
            else random.Random(f"{args.seed}:{symbol}")
        )
        return PriceWalk(price=args.price, step=args.step, rng=rng)

    venue = Venue(
        {symbol: price_walk(symbol) for symbol in symbols},
        update_interval=args.interval,
    )
    fix_server = FIXServer(
        # One fresh config per session. The acceptor learns the peer's
        # identity from its Logon; "CLIENT" is only a placeholder.
        lambda: SessionConfig(
            sender_comp_id=args.sender, target_comp_id="CLIENT"
        ),
        ServerConfig(require_tls=False),  # Demo only: no certificates.
        on_message=venue.handle,
    )

    listener = await start_acceptor(args, fix_server.serve_connection)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    tick = asyncio.create_task(_tick(venue, stop))
    logger.info("example.venue.ready",
                transport=args.transport,
                host=args.host,
                port=listener.port,
                symbols=symbols)

    await stop.wait()
    logger.info("example.venue.stopping")
    tick.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await tick
    await listener.stop()
    await fix_server.stop(timeout=5.0)


if __name__ == "__main__":
    asyncio.run(main())
