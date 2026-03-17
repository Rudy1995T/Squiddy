from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from subnet_trader.config import Settings
from subnet_trader.models import Candle, FlowWindow, Position, SubnetMarketData
from subnet_trader.portfolio import PortfolioManager
from subnet_trader.scoring import StrategyEngine


def make_candles(count: int, start_price: float = 0.01, step: float = 0.0001) -> list[Candle]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles: list[Candle] = []
    for index in range(count):
        close = start_price + (step * index)
        candles.append(
            Candle(
                timestamp=start + timedelta(hours=4 * index),
                open=close - (step / 2),
                high=close + (step / 2),
                low=max(close - step, 0.0001),
                close=close,
                volume=1000 + index,
            )
        )
    return candles


def make_market(
    netuid: int,
    pool_tao: float = 6000.0,
    price_tao: float = 0.02,
    daily_return_pct: float = 4.0,
    weekly_return_pct: float = 12.0,
    monthly_return_pct: float = 30.0,
    gini: float = 0.40,
    price_move_since_snapshot_pct: float = 0.0,
) -> SubnetMarketData:
    candles = make_candles(220, start_price=price_tao / 2, step=price_tao / 500)
    candles[-1].close = price_tao
    candles[-1].high = price_tao * 1.01
    candles[-1].low = price_tao * 0.99
    return SubnetMarketData(
        netuid=netuid,
        symbol=f"SN{netuid}",
        price_tao=price_tao,
        pool_tao=pool_tao,
        pool_alpha=pool_tao / price_tao,
        candles_4h=candles,
        daily_return_pct=daily_return_pct,
        weekly_return_pct=weekly_return_pct,
        monthly_return_pct=monthly_return_pct,
        flow_1h=FlowWindow(label="1h", net_tao=120.0, buyers=20, sellers=5),
        flow_4h_recent=FlowWindow(label="4h_recent", net_tao=260.0, buyers=30, sellers=10),
        flow_4h_previous=FlowWindow(label="4h_previous", net_tao=100.0, buyers=18, sellers=12),
        gini=gini,
        pool_tao_4h_ago=pool_tao - 150.0,
        price_move_since_snapshot_pct=price_move_since_snapshot_pct,
    )


class StrategyTests(unittest.TestCase):
    def test_price_cap_blocks_expensive_alpha(self) -> None:
        engine = StrategyEngine(Settings())
        candidate = engine.evaluate(make_market(netuid=1, price_tao=0.12))
        self.assertFalse(candidate.filters.passed)
        self.assertIn("price_above_cap", candidate.filters.reasons)

    def test_stale_price_guard_blocks_execution_candidate(self) -> None:
        engine = StrategyEngine(Settings())
        candidate = engine.evaluate(make_market(netuid=2, price_move_since_snapshot_pct=6.0))
        self.assertFalse(candidate.filters.passed)
        self.assertIn("stale_price_snapshot", candidate.filters.reasons)

    def test_stronger_flow_scores_higher_than_weaker_flow(self) -> None:
        engine = StrategyEngine(Settings())
        strong = make_market(netuid=3)
        weak = make_market(netuid=4)
        weak.flow_1h = FlowWindow(label="1h", net_tao=10.0, buyers=3, sellers=4)
        weak.flow_4h_recent = FlowWindow(label="4h_recent", net_tao=20.0, buyers=4, sellers=5)
        weak.flow_4h_previous = FlowWindow(label="4h_previous", net_tao=15.0, buyers=4, sellers=4)
        strong_candidate = engine.evaluate(strong)
        weak_candidate = engine.evaluate(weak)
        self.assertGreater(strong_candidate.score.total, weak_candidate.score.total)


class PortfolioTests(unittest.TestCase):
    def test_rebalance_rotates_weaker_position_for_stronger_candidate(self) -> None:
        settings = Settings(min_positions=1, max_positions=1, gas_reserve_tao=0.0, min_trade_tao=0.01)
        engine = StrategyEngine(settings)
        portfolio = PortfolioManager(settings)

        incumbent_market = make_market(netuid=10, daily_return_pct=1.0, weekly_return_pct=3.5, monthly_return_pct=6.0)
        challenger_market = make_market(netuid=11, price_tao=0.018)
        challenger_market.flow_1h = FlowWindow(label="1h", net_tao=200.0, buyers=25, sellers=4)
        challenger_market.flow_4h_recent = FlowWindow(label="4h_recent", net_tao=350.0, buyers=35, sellers=8)
        challenger_market.flow_4h_previous = FlowWindow(label="4h_previous", net_tao=120.0, buyers=20, sellers=10)

        incumbent = engine.evaluate(incumbent_market)
        challenger = engine.evaluate(challenger_market)
        incumbent.filters.passed = True
        incumbent.filters.reasons = []
        challenger.filters.passed = True
        challenger.filters.reasons = []
        incumbent.score.total = 20.0
        challenger.score.total = 80.0

        positions = {
            10: Position(
                netuid=10,
                symbol="SN10",
                alpha_amount=1000.0,
                entry_price_tao=0.02,
                cost_basis_tao=20.0,
                peak_price_tao=0.02,
                last_price_tao=0.02,
                score=20.0,
            )
        }
        intents = portfolio.build_rebalance_plan([challenger, incumbent], positions, cash_tao=5.0, total_equity_tao=25.0)
        sell_intents = [intent for intent in intents if intent.side.value == "sell"]
        buy_intents = [intent for intent in intents if intent.side.value == "buy"]

        self.assertTrue(any(intent.netuid == 10 for intent in sell_intents))
        self.assertTrue(any(intent.netuid == 11 for intent in buy_intents))


if __name__ == "__main__":
    unittest.main()
