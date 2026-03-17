from __future__ import annotations

from collections.abc import Iterable

from .config import Settings
from .models import Candidate, Position, TradeIntent, TradeSide


class PortfolioManager:
    def __init__(self, settings: Settings):
        self.settings = settings

    def target_weight_for_score(self, score: float) -> float:
        if score >= 75:
            return min(0.10, self.settings.max_position_pct)
        if score >= 45:
            return min(0.08, self.settings.max_position_pct)
        if score >= 35:
            return min(0.05, self.settings.max_position_pct)
        return min(0.03, self.settings.max_position_pct)

    def select_target_candidates(self, candidates: Iterable[Candidate]) -> list[Candidate]:
        passed = [candidate for candidate in candidates if candidate.filters.passed]
        passed.sort(key=lambda candidate: candidate.score.total, reverse=True)
        if not passed:
            return []
        return passed[: self.settings.max_positions]

    def build_rebalance_plan(
        self,
        candidates: list[Candidate],
        positions: dict[int, Position],
        cash_tao: float,
        total_equity_tao: float,
    ) -> list[TradeIntent]:
        target_candidates = self.select_target_candidates(candidates)
        target_ids = {candidate.market.netuid for candidate in target_candidates}
        ranked_candidates = {candidate.market.netuid: candidate for candidate in candidates}
        worst_target_score = target_candidates[-1].score.total if target_candidates else None

        intents: list[TradeIntent] = []
        available_replacements = any(candidate.market.netuid not in positions for candidate in target_candidates)
        full_portfolio = len(positions) >= self.settings.max_positions

        conviction_insertions = [
            candidate
            for candidate in target_candidates
            if candidate.score.total >= 70 and candidate.market.netuid not in positions
        ]
        evicted_by_conviction: set[int] = set()
        if full_portfolio and conviction_insertions:
            remaining = [position for position in positions.values() if position.netuid not in target_ids]
            if not remaining:
                remaining = list(positions.values())
            remaining.sort(key=lambda position: position.score if position.score is not None else float("-inf"))
            evicted_by_conviction = {position.netuid for position in remaining[:2]}

        for netuid, position in positions.items():
            candidate = ranked_candidates.get(netuid)
            current_score = candidate.score.total if candidate is not None else (position.score or 0.0)
            should_rotate = (
                worst_target_score is not None
                and current_score <= worst_target_score - 5.0
                and available_replacements
            )
            if netuid not in target_ids or netuid in evicted_by_conviction or should_rotate:
                intents.append(
                    TradeIntent(
                        side=TradeSide.SELL,
                        netuid=position.netuid,
                        symbol=position.symbol,
                        reason="rotation" if should_rotate or netuid not in target_ids else "conviction_eviction",
                        amount_alpha=position.alpha_amount,
                        amount_tao=position.market_value_tao,
                        score=current_score,
                        target_weight=0.0,
                    )
                )

        target_weights = self._normalized_target_weights(target_candidates, total_equity_tao)
        planned_sells = {intent.netuid for intent in intents if intent.side is TradeSide.SELL}
        liquid_capital_tao = cash_tao + sum(
            positions[netuid].market_value_tao for netuid in planned_sells if netuid in positions
        )

        for candidate in target_candidates:
            target_weight = target_weights.get(candidate.market.netuid, 0.0)
            target_value = total_equity_tao * target_weight
            existing = positions.get(candidate.market.netuid)
            current_value = 0.0
            if existing is not None and candidate.market.netuid not in planned_sells:
                current_value = existing.market_value_tao
            delta = target_value - current_value
            if abs(delta) < self.settings.min_trade_tao:
                continue
            if delta > 0:
                buy_amount = min(delta, liquid_capital_tao - self.settings.gas_reserve_tao)
                if buy_amount < self.settings.min_trade_tao:
                    continue
                liquid_capital_tao -= buy_amount
                intents.append(
                    TradeIntent(
                        side=TradeSide.BUY,
                        netuid=candidate.market.netuid,
                        symbol=candidate.market.symbol,
                        reason="target_allocation",
                        amount_tao=buy_amount,
                        score=candidate.score.total,
                        target_weight=target_weight,
                    )
                )
            elif existing is not None:
                alpha_to_sell = min(abs(delta) / max(candidate.market.price_tao, 1e-9), existing.alpha_amount)
                if alpha_to_sell * candidate.market.price_tao < self.settings.min_trade_tao:
                    continue
                intents.append(
                    TradeIntent(
                        side=TradeSide.SELL,
                        netuid=candidate.market.netuid,
                        symbol=candidate.market.symbol,
                        reason="rebalance_trim",
                        amount_tao=alpha_to_sell * candidate.market.price_tao,
                        amount_alpha=alpha_to_sell,
                        score=candidate.score.total,
                        target_weight=target_weight,
                    )
                )

        return intents

    def _normalized_target_weights(
        self,
        target_candidates: list[Candidate],
        total_equity_tao: float,
    ) -> dict[int, float]:
        if total_equity_tao <= 0:
            return {}
        raw_weights = {
            candidate.market.netuid: self.target_weight_for_score(candidate.score.total)
            for candidate in target_candidates
        }
        max_allocatable = max(1.0 - (self.settings.gas_reserve_tao / total_equity_tao), 0.0)
        total_requested = sum(raw_weights.values())
        if total_requested <= 0 or max_allocatable <= 0:
            return {netuid: 0.0 for netuid in raw_weights}
        if total_requested <= max_allocatable:
            return raw_weights
        scale = max_allocatable / total_requested
        return {netuid: weight * scale for netuid, weight in raw_weights.items()}