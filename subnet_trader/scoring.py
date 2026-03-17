from __future__ import annotations

from dataclasses import dataclass

from .config import Settings
from .indicators import (
    bollinger,
    candles_since_cross_above,
    clamp,
    consecutive_below,
    ema_series,
    linear_regression_slope,
    rsi,
    safe_mean,
    scale_to_points,
)
from .models import Candidate, FilterResult, Position, ScoreBreakdown, SubnetMarketData


@dataclass(slots=True)
class IndicatorSnapshot:
    ema_72h: float
    ema_cross: float
    rsi_14: float
    bollinger_mid: float
    consecutive_below_ema: int
    candles_since_cross: int | None


class StrategyEngine:
    def __init__(self, settings: Settings):
        self.settings = settings

    def evaluate(self, market: SubnetMarketData) -> Candidate:
        indicators = self._indicators(market)
        filters = self._apply_filters(market, indicators)
        score = self._score_market(market, indicators)
        return Candidate(market=market, filters=filters, score=score)

    def rank(self, markets: list[SubnetMarketData]) -> list[Candidate]:
        ranked = [self.evaluate(market) for market in markets]
        ranked.sort(key=lambda candidate: candidate.score.total, reverse=True)
        for index, candidate in enumerate(ranked, start=1):
            candidate.rank = index
        return ranked

    def check_exit(
        self,
        position: Position,
        market: SubnetMarketData,
        portfolio_value_tao: float,
    ) -> list[str]:
        indicators = self._indicators(market)
        reasons: list[str] = []
        if position.return_pct <= -self.settings.stop_loss_pct:
            reasons.append("stop_loss")
        if portfolio_value_tao > 0:
            position_weight = position.market_value_tao / portfolio_value_tao
            drawdown_from_peak = (
                ((market.price_tao - position.peak_price_tao) / position.peak_price_tao) * 100.0
                if position.peak_price_tao > 0
                else 0.0
            )
            if position_weight >= self.settings.max_position_pct and drawdown_from_peak <= -self.settings.trailing_stop_pct:
                reasons.append("trailing_stop")
        if indicators.consecutive_below_ema >= 6:
            reasons.append("ema_breakdown")
        return reasons

    def _indicators(self, market: SubnetMarketData) -> IndicatorSnapshot:
        closes = [candle.close for candle in market.candles_4h]
        if len(closes) < max(self.settings.ema_cross_period_4h, self.settings.ema_period_4h, self.settings.rsi_period + 1):
            raise ValueError(f"netuid {market.netuid} does not have enough candle history")
        ema_72h_series = ema_series(closes, self.settings.ema_period_4h)
        ema_cross_series = ema_series(closes, self.settings.ema_cross_period_4h)
        rsi_value = rsi(closes, self.settings.rsi_period)
        _, bollinger_mid, _ = bollinger(closes, period=min(20, len(closes)))
        below_count = consecutive_below(closes, ema_72h_series)
        candles_since_cross = candles_since_cross_above(closes, ema_cross_series)
        return IndicatorSnapshot(
            ema_72h=ema_72h_series[-1],
            ema_cross=ema_cross_series[-1],
            rsi_14=rsi_value,
            bollinger_mid=bollinger_mid,
            consecutive_below_ema=below_count,
            candles_since_cross=candles_since_cross,
        )

    def _apply_filters(self, market: SubnetMarketData, indicators: IndicatorSnapshot) -> FilterResult:
        reasons: list[str] = []
        if market.pool_tao > self.settings.max_pool_tao:
            reasons.append("pool_above_maximum")
        if market.price_tao > self.settings.max_alpha_price_tao:
            reasons.append("price_above_cap")
        if market.weekly_return_pct < 0 and market.monthly_return_pct < 0:
            reasons.append("negative_weekly_and_monthly_trend")
        if market.monthly_return_pct < -5:
            reasons.append("monthly_floor_breach")
        if market.monthly_return_pct < 3 and market.weekly_return_pct < 3:
            reasons.append("stagnation_filter")
        if market.daily_return_pct < -5 and market.weekly_return_pct < -3:
            reasons.append("accelerating_selloff")
        if market.price_tao <= indicators.ema_72h:
            reasons.append("below_72h_ema")
        if market.price_tao > indicators.ema_72h * 1.5:
            reasons.append("parabolic_extension")
        if indicators.rsi_14 > self.settings.max_rsi_14:
            reasons.append("rsi_overbought")
        if market.gini is not None and market.gini > self.settings.max_gini:
            reasons.append("gini_above_threshold")
        if abs(market.price_move_since_snapshot_pct) > self.settings.stale_price_abort_pct:
            reasons.append("stale_price_snapshot")
        return FilterResult(passed=not reasons, reasons=reasons)

    def _score_market(self, market: SubnetMarketData, indicators: IndicatorSnapshot) -> ScoreBreakdown:
        closes = [candle.close for candle in market.candles_4h]
        acceleration = self._score_acceleration(closes)
        breakout = self._score_breakout(closes)
        trend = self._score_trend(market)
        ema_freshness = self._score_ema_freshness(closes, indicators)
        recent_flow = self._score_recent_flow(market)
        flow_acceleration = self._score_flow_acceleration(market)
        wallet_ratio_score = self._score_wallet_ratio(market)
        multiplier = self._flow_quality_multiplier(market)
        total = acceleration + breakout + trend + ema_freshness + ((recent_flow + flow_acceleration + wallet_ratio_score) * multiplier)
        return ScoreBreakdown(
            acceleration=round(acceleration, 2),
            breakout=round(breakout, 2),
            trend=round(trend, 2),
            ema_freshness=round(ema_freshness, 2),
            recent_flow=round(recent_flow, 2),
            flow_acceleration=round(flow_acceleration, 2),
            wallet_ratio=round(wallet_ratio_score, 2),
            flow_multiplier=round(multiplier, 2),
            total=round(total, 2),
            degraded_mode=market.degraded_mode,
        )

    def _score_acceleration(self, closes: list[float]) -> float:
        if len(closes) < 12:
            return 0.0
        recent = linear_regression_slope(closes[-6:])
        prior = linear_regression_slope(closes[-12:-6])
        improvement = max(recent - prior, 0.0)
        base = max(recent, 0.0)
        return clamp((base * 140.0) + (improvement * 220.0), 0.0, 13.0)

    def _score_breakout(self, closes: list[float]) -> float:
        lookback = closes[-42:] if len(closes) >= 42 else closes
        current = lookback[-1]
        high = max(lookback)
        if high <= 0:
            return 0.0
        proximity = current / high
        return clamp(((proximity - 0.85) / 0.15) * 11.0, 0.0, 11.0)

    def _score_trend(self, market: SubnetMarketData) -> float:
        weekly_component = scale_to_points(max(market.weekly_return_pct, 0.0), 10.0, 5.0)
        monthly_component = scale_to_points(max(market.monthly_return_pct, 0.0), 20.0, 5.0)
        return weekly_component + monthly_component

    def _score_ema_freshness(self, closes: list[float], indicators: IndicatorSnapshot) -> float:
        if closes[-1] <= indicators.ema_cross:
            return 0.0
        score = 1.0
        if indicators.candles_since_cross is None:
            score = 1.5
        elif indicators.candles_since_cross <= 1:
            score = 6.0
        elif indicators.candles_since_cross <= 3:
            score = 5.0
        elif indicators.candles_since_cross <= 6:
            score = 4.0
        elif indicators.candles_since_cross <= 12:
            score = 2.5
        if closes[-1] > indicators.bollinger_mid:
            score += 0.5
        return clamp(score, 0.0, 6.0)

    def _score_recent_flow(self, market: SubnetMarketData) -> float:
        recent_1h = max(market.flow_1h.normalized(market.pool_tao), 0.0) if market.flow_1h else 0.0
        recent_4h = max(market.flow_4h_recent.normalized(market.pool_tao), 0.0) if market.flow_4h_recent else 0.0
        previous_4h = max(market.flow_4h_previous.normalized(market.pool_tao), 0.0) if market.flow_4h_previous else 0.0
        blend = (recent_1h * 0.60) + (safe_mean([recent_4h, previous_4h]) * 0.40)
        return scale_to_points(blend, 0.05, 34.0)

    def _score_flow_acceleration(self, market: SubnetMarketData) -> float:
        recent_1h = market.flow_1h.normalized(market.pool_tao) if market.flow_1h else 0.0
        recent_4h = market.flow_4h_recent.normalized(market.pool_tao) if market.flow_4h_recent else 0.0
        previous_4h = market.flow_4h_previous.normalized(market.pool_tao) if market.flow_4h_previous else 0.0
        acceleration = max((recent_1h * 0.5) + recent_4h - previous_4h, 0.0)
        return scale_to_points(acceleration, 0.03, 16.0)

    def _score_wallet_ratio(self, market: SubnetMarketData) -> float:
        ratio = 1.0
        if market.flow_4h_recent is not None:
            ratio = market.flow_4h_recent.wallet_ratio
        elif market.flow_1h is not None:
            ratio = market.flow_1h.wallet_ratio
        return clamp(((ratio - 1.0) / 2.0) * 10.0, 0.0, 10.0)

    def _flow_quality_multiplier(self, market: SubnetMarketData) -> float:
        recent_1h = market.flow_1h.normalized(market.pool_tao) if market.flow_1h else 0.0
        recent_4h = market.flow_4h_recent.normalized(market.pool_tao) if market.flow_4h_recent else 0.0
        if recent_1h <= 0 or recent_4h <= 0:
            return 0.5
        if market.daily_return_pct <= 0:
            return 0.5
        if market.pool_tao_change_4h > 1e-9:
            return 1.0
        if abs(market.pool_tao_change_4h) <= 1e-9:
            return 0.75
        return 0.3