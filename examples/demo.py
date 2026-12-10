"""Run the market-data demo end to end.

    python examples/demo.py
    python examples/demo.py --clients 2 --seconds 4 --seed 7

Starts the toy venue on a free port, runs one or more drivers against it,
prints the quotes they receive, and tears everything down. The venue's own
logs are suppressed; the drivers print only quotes unless you pass
``--verbose``.
"""

from __future__ import annotations

import argparse
import contextlib
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
PYTHON = sys.executable


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int, default=2)
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument(
        "--interval", type=float, default=0.5,
        help="Seconds between venue ticks (default: 0.5)",
    )
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument(
        "--seed", type=int, default=42,
        help="Seed the price walk so every run is reproducible",
    )
    parser.add_argument(
        "--port", type=int, default=0,
        help="Venue port; 0 asks the OS (default: 0)",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Show the drivers' session logs too",
    )
    return parser.parse_args()


def free_port() -> int:
    """Ask the OS for an unused port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main() -> int:
    args = parse_args()
    port = args.port or free_port()

    print(
        f"Toy FIX venue on 127.0.0.1:{port} — "
        f"{args.clients} client(s), {args.seconds:g}s, seed {args.seed}"
    )
    venue = subprocess.Popen(
        [
            PYTHON, str(EXAMPLES / "toy_venue.py"),
            "--host", "127.0.0.1", "--port", str(port),
            "--symbols", args.symbol, "--interval", str(args.interval),
            "--seed", str(args.seed),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    drivers: list[subprocess.Popen] = []
    try:
        time.sleep(0.6)
        if venue.poll() is not None:
            print("venue failed to start", file=sys.stderr)
            return 1

        for index in range(args.clients):
            command = [
                PYTHON, str(EXAMPLES / "driver.py"),
                "--host", "127.0.0.1", "--port", str(port),
                "--sender", f"CLIENT{index + 1}",
                "--target", "VENUE",
                "--symbol", args.symbol,
                "--seconds", str(args.seconds),
            ]
            if not args.verbose:
                command.append("--quiet")
            drivers.append(subprocess.Popen(command, cwd=ROOT))

        codes = [driver.wait() for driver in drivers]
    except KeyboardInterrupt:
        print("\nInterrupted.")
        codes = [1]
    finally:
        for driver in drivers:
            if driver.poll() is None:
                driver.terminate()
        for driver in drivers:
            with contextlib.suppress(subprocess.TimeoutExpired):
                driver.wait(timeout=5)
        venue.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            venue.wait(timeout=5)

    if codes and all(code == 0 for code in codes):
        print("Demo finished.")
        return 0
    print("Demo failed.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
