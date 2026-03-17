from __future__ import annotations

from dataclasses import dataclass

from .config import Settings
from .indicators import clamp, pct_change
from .models import Fill, Quote, SubnetMarketData, TradeIntent, TradeSide
from .rpc import RpcEndpointPool


class ExecutionError(RuntimeError):
    """Raised when a trade cannot be safely executed."""


@dataclass(slots=True)
class PaperTradeExecutor:
    settings: Settings
    rpc_pool: RpcEndpointPool

    async def quote(self, intent: TradeIntent, market: SubnetMarketData) -> Quote:
        async def _operation(endpoint: str) -> Quote:
            return self._build_quote(endpoint, intent, market)

        return await self.rpc_pool.run_with_failover(_operation)

    async def execute(self, intent: TradeIntent, market: SubnetMarketData) -> Fill:
        quote = await self.quote(intent, market)
        if quote.slippage_pct > self.settings.max_slippage_pct:
            raise ExecutionError(
                f"quoted slippage {quote.slippage_pct:.2f}% exceeded max {self.settings.max_slippage_pct:.2f}%"
            )
        return Fill(
            netuid=quote.netuid,
            symbol=quote.symbol,
            side=quote.side,
            amount_tao=quote.amount_tao if quote.side is TradeSide.BUY else quote.expected_tao,
            amount_alpha=quote.expected_alpha if quote.side is TradeSide.BUY else quote.amount_alpha,
            price_tao=quote.effective_price_tao,
            slippage_pct=quote.slippage_pct,
            endpoint=quote.endpoint,
            reason=intent.reason,
            dry_run=self.settings.dry_run,
        )

    def _build_quote(self, endpoint: str, intent: TradeIntent, market: SubnetMarketData) -> Quote:
        spot_price = market.price_tao if market.price_tao > 0 else market.pool_tao / max(market.pool_alpha, 1e-9)
        if intent.side is TradeSide.BUY:
            tao_amount = self._cap_buy_amount(intent.amount_tao, market)
            expected_alpha = self._alpha_out_for_tao(tao_amount, market.pool_tao, market.pool_alpha)
            if expected_alpha <= 0:
                raise ExecutionError("quote returned zero alpha")
            effective_price = tao_amount / expected_alpha
            slippage_pct = max(pct_change(effective_price, spot_price), 0.0)
            return Quote(
                netuid=market.netuid,
                symbol=market.symbol,
                side=intent.side,
                amount_tao=tao_amount,
                amount_alpha=0.0,
                expected_alpha=expected_alpha,
                expected_tao=0.0,
                effective_price_tao=effective_price,
                slippage_pct=slippage_pct,
                endpoint=endpoint,
            )

        alpha_amount = self._cap_sell_amount(intent.amount_alpha, market)
        expected_tao = self._tao_out_for_alpha(alpha_amount, market.pool_tao, market.pool_alpha)
        if alpha_amount <= 0 or expected_tao <= 0:
            raise ExecutionError("quote returned zero tao")
        effective_price = expected_tao / alpha_amount
        slippage_pct = abs(min(pct_change(effective_price, spot_price), 0.0))
        return Quote(
            netuid=market.netuid,
            symbol=market.symbol,
            side=intent.side,
            amount_tao=0.0,
            amount_alpha=alpha_amount,
            expected_alpha=0.0,
            expected_tao=expected_tao,
            effective_price_tao=effective_price,
            slippage_pct=slippage_pct,
            endpoint=endpoint,
        )

    def _cap_buy_amount(self, requested_tao: float, market: SubnetMarketData) -> float:
        depth_multiplier = self._depth_multiplier(market.pool_tao)
        capped = market.pool_tao * self.settings.max_order_pool_fraction * depth_multiplier
        return min(requested_tao, capped)

    def _cap_sell_amount(self, requested_alpha: float, market: SubnetMarketData) -> float:
        requested_tao_value = requested_alpha * market.price_tao
        capped_tao_value = market.pool_tao * self.settings.max_order_pool_fraction * self._depth_multiplier(market.pool_tao)
        if requested_tao_value <= capped_tao_value:
            return requested_alpha
        return capped_tao_value / max(market.price_tao, 1e-9)

    def _depth_multiplier(self, pool_tao: float) -> float:
        if pool_tao <= self.settings.min_pool_tao:
            return 0.5
        span = max(self.settings.max_pool_tao - self.settings.min_pool_tao, 1.0)
        ratio = clamp((pool_tao - self.settings.min_pool_tao) / span, 0.0, 1.0)
        return 0.5 + (0.5 * ratio)

    def _alpha_out_for_tao(self, tao_in: float, pool_tao: float, pool_alpha: float) -> float:
        if tao_in <= 0 or pool_tao <= 0 or pool_alpha <= 0:
            return 0.0
        invariant = pool_tao * pool_alpha
        new_pool_tao = pool_tao + tao_in
        new_pool_alpha = invariant / new_pool_tao
        return max(pool_alpha - new_pool_alpha, 0.0)

    def _tao_out_for_alpha(self, alpha_in: float, pool_tao: float, pool_alpha: float) -> float:
        if alpha_in <= 0 or pool_tao <= 0 or pool_alpha <= 0:
            return 0.0
        invariant = pool_tao * pool_alpha
        new_pool_alpha = pool_alpha + alpha_in
        new_pool_tao = invariant / new_pool_alpha
        return max(pool_tao - new_pool_tao, 0.0)


@dataclass(slots=True)
class LiveTradeExecutor:
    settings: Settings
    rpc_pool: RpcEndpointPool

    async def quote(self, intent: TradeIntent, market: SubnetMarketData) -> Quote:
        raise ExecutionError(
            "Live execution is not wired to the Bittensor SDK yet. Keep DRY_RUN=true until a signer adapter is added."
        )

    async def execute(self, intent: TradeIntent, market: SubnetMarketData) -> Fill:
        raise ExecutionError(
            "Live execution is not wired to the Bittensor SDK yet. Keep DRY_RUN=true until a signer adapter is added."
        )
