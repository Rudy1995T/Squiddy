from __future__ import annotations

import unittest

from subnet_trader.indicators import ema, gini_coefficient, rsi


class IndicatorTests(unittest.TestCase):
    def test_ema_matches_expected_value(self) -> None:
        self.assertAlmostEqual(ema([1.0, 2.0, 3.0, 4.0], period=3), 3.125)

    def test_rsi_is_high_for_consistent_uptrend(self) -> None:
        value = rsi([float(index) for index in range(1, 20)], period=14)
        self.assertGreater(value, 90.0)

    def test_gini_detects_concentration(self) -> None:
        self.assertAlmostEqual(gini_coefficient([1.0, 1.0, 1.0, 1.0]), 0.0)
        self.assertGreater(gini_coefficient([0.0, 0.0, 0.0, 100.0]), 0.70)


if __name__ == "__main__":
    unittest.main()