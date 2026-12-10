"""A tiny price simulation for the demo venue.

Deliberately free of FIX imports: the walk is arithmetic, so it can be unit
tested without a socket, a session, or a message.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field


@dataclass
class PriceWalk:
    """A bounded random walk around a starting mid price."""

    price: float
    step: float = 0.001
    spread: float = 0.0002
    minimum: float = 0.0001
    # Injected so a test can make the walk reproducible; None uses the
    # module-level generator.
    rng: random.Random | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.price = max(self.minimum, self.price)

    def next_mid(self) -> float:
        """Advance one tick and return the new mid price."""
        uniform = self.rng.uniform if self.rng is not None else random.uniform
        drift = uniform(-self.step, self.step)
        self.price = max(self.minimum, round(self.price + drift, 6))
        return self.price

    def quote(self) -> tuple[float, float]:
        """Current ``(bid, ask)`` around the mid."""
        half = self.spread / 2
        bid = max(self.minimum, round(self.price - half, 6))
        ask = round(self.price + half, 6)
        return bid, ask
