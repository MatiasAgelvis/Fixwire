"""The demo price walk: pure arithmetic, no FIX, no socket."""

import random

from random_walk import PriceWalk


class TestPriceWalk:
    def test_starts_at_the_configured_price(self):
        """The simulator seeds itself from the constructor."""
        assert PriceWalk(price=1.1).price == 1.1

    def test_a_tick_moves_at_most_one_step(self):
        """The step bounds the movement, so the demo cannot jump."""
        # Arrange
        walk = PriceWalk(price=1.0, step=0.01, rng=random.Random(0))

        # Act + Assert
        for _ in range(200):
            previous = walk.price
            assert abs(walk.next_mid() - previous) <= 0.01

    def test_the_walk_never_goes_below_the_floor(self):
        """A big step still cannot push the price negative."""
        # Arrange
        walk = PriceWalk(
            price=0.001, step=1.0, minimum=0.005, rng=random.Random(1)
        )

        # Act + Assert
        for _ in range(50):
            assert walk.next_mid() >= 0.005

    def test_a_seed_makes_the_walk_reproducible(self):
        """Tests inject the RNG; production leaves it on the module generator."""
        # Arrange
        first = PriceWalk(price=1.0, step=0.01, rng=random.Random(42))
        second = PriceWalk(price=1.0, step=0.01, rng=random.Random(42))

        # Act
        first_prices = [first.next_mid() for _ in range(10)]
        second_prices = [second.next_mid() for _ in range(10)]

        # Assert
        assert first_prices == second_prices

    def test_the_quote_brackets_the_mid(self):
        """Bid is below the mid, ask is above it."""
        # Arrange
        walk = PriceWalk(price=1.1, spread=0.0002)

        # Act
        bid, ask = walk.quote()

        # Assert
        assert bid < walk.price < ask
