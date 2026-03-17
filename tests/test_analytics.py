from __future__ import annotations

import unittest
from datetime import datetime, timezone

from subnet_trader.analytics import summarize_paper_performance
from subnet_trader.models import Position


class PaperPerformanceTests(unittest.TestCase):
    def test_summary_reports_equity_and_pnl(self) -> None:
        positions = {
            2: Position(
                netuid=2,
                symbol="SN2",
                alpha_amount=500.0,
                entry_price_tao=0.02,
                cost_basis_tao=10.0,
                peak_price_tao=0.03,
                last_price_tao=0.024,
                opened_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                updated_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
                score=50.0,
            )
        }
        fills = [
            {
                "netuid": 1,
                "side": "buy",
                "amount_tao": 20.0,
                "amount_alpha": 1000.0,
            },
            {
                "netuid": 1,
                "side": "sell",
                "amount_tao": 25.0,
                "amount_alpha": 1000.0,
            },
            {
                "netuid": 2,
                "side": "buy",
                "amount_tao": 10.0,
                "amount_alpha": 500.0,
            },
        ]
        metrics = [
            {"total_equity_tao": 100.0},
            {"total_equity_tao": 110.0},
            {"total_equity_tao": 107.0},
        ]

        summary = summarize_paper_performance(
            initial_cash_tao=100.0,
            cash_tao=95.0,
            positions=positions,
            fills=fills,
            metrics=metrics,
        )

        self.assertEqual(summary["trade_count"], 3)
        self.assertEqual(summary["sell_count"], 1)
        self.assertEqual(summary["winning_sells"], 1)
        self.assertAlmostEqual(summary["realized_pnl_tao"], 5.0)
        self.assertAlmostEqual(summary["unrealized_pnl_tao"], 2.0)
        self.assertAlmostEqual(summary["current_equity_tao"], 107.0)
        self.assertAlmostEqual(summary["total_return_tao"], 7.0)
        self.assertAlmostEqual(summary["win_rate_pct"], 100.0)
        self.assertAlmostEqual(summary["max_drawdown_pct"], 2.7273, places=4)


if __name__ == "__main__":
    unittest.main()
