from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from .analytics import summarize_paper_performance
from .config import Settings
from .execution import ExecutionError, LiveTradeExecutor, PaperTradeExecutor
from .models import Position, ServiceStatus, TradeIntent, TradeSide
from .portfolio import PortfolioManager
from .providers import TaostatsClient
from .rpc import RpcEndpointPool
from .scoring import StrategyEngine
from .storage import LedgerStore


class TradingService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.logger = logging.getLogger("subnet_trader.service")
        self.provider = TaostatsClient(settings)
        self.rpc_pool = RpcEndpointPool(settings.rpc_ws_endpoints, failure_threshold=settings.health_fail_threshold)
        self.executor = (
            PaperTradeExecutor(settings=settings, rpc_pool=self.rpc_pool)
            if settings.dry_run
            else LiveTradeExecutor(settings=settings, rpc_pool=self.rpc_pool)
        )
        self.strategy = StrategyEngine(settings)
        self.portfolio = PortfolioManager(settings)
        self.store = LedgerStore(settings.sqlite_path, initial_cash_tao=settings.initial_cash_tao)
        self.status = ServiceStatus()
        self.scheduler = AsyncIOScheduler(timezone="UTC")
        self._rebalance_lock = asyncio.Lock()
        self._exit_lock = asyncio.Lock()
        self._started = False
        self._manual_rebalance_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._started:
            return
        self.settings.ensure_directories()
        await self.store.initialize()
        self.status.paused = await self.store.is_paused()
        self.status.kill_switch_engaged = await self.store.kill_switch_enabled()
        self.scheduler.add_job(self.run_rebalance_cycle, "interval", minutes=self.settings.rebalance_interval_min)
        self.scheduler.add_job(self.run_exit_watch, "interval", seconds=self.settings.exit_watch_interval_sec)
        self.scheduler.start()
        self._started = True

    async def stop(self) -> None:
        if not self._started:
            return
        self.scheduler.shutdown(wait=False)
        if self._manual_rebalance_task is not None and not self._manual_rebalance_task.done():
            self._manual_rebalance_task.cancel()
        await self.provider.close()
        await self.store.close()
        self._started = False
        self._manual_rebalance_task = None

    async def pause(self) -> dict[str, Any]:
        self.status.paused = True
        await self.store.set_paused(True)
        return await self.status_payload()

    async def resume(self) -> dict[str, Any]:
        self.status.paused = False
        await self.store.set_paused(False)
        return await self.status_payload()

    async def health_payload(self) -> dict[str, Any]:
        return {
            "ok": self.status.last_error is None,
            "paused": self.status.paused,
            "kill_switch_engaged": self.status.kill_switch_engaged,
            "last_error": self.status.last_error,
            "last_rebalance_at": self._iso(self.status.last_rebalance_at),
            "last_exit_watch_at": self._iso(self.status.last_exit_watch_at),
        }

    async def status_payload(self) -> dict[str, Any]:
        positions = await self.store.list_positions()
        cash_tao = await self.store.get_cash_tao()
        deployed_tao = sum(position.market_value_tao for position in positions.values())
        total_equity = cash_tao + deployed_tao
        return {
            "dry_run": self.settings.dry_run,
            "paused": self.status.paused,
            "kill_switch_engaged": self.status.kill_switch_engaged,
            "degraded_mode": self.status.degraded_mode,
            "rebalance_in_progress": self._rebalance_in_progress(),
            "last_error": self.status.last_error,
            "last_rebalance_at": self._iso(self.status.last_rebalance_at),
            "last_exit_watch_at": self._iso(self.status.last_exit_watch_at),
            "cash_tao": round(cash_tao, 8),
            "deployed_tao": round(deployed_tao, 8),
            "total_equity_tao": round(total_equity, 8),
            "positions": len(positions),
            "rpc_endpoints": [
                {
                    "endpoint": health.endpoint,
                    "healthy": health.healthy,
                    "failures": health.failures,
                    "last_checked_at": self._iso(health.last_checked_at),
                    "last_error": health.last_error,
                }
                for health in self.rpc_pool.health_snapshot()
            ],
        }

    async def positions_payload(self) -> list[dict[str, Any]]:
        positions = await self.store.list_positions()
        payload: list[dict[str, Any]] = []
        for position in positions.values():
            payload.append(
                {
                    "netuid": position.netuid,
                    "symbol": position.symbol,
                    "alpha_amount": position.alpha_amount,
                    "entry_price_tao": position.entry_price_tao,
                    "cost_basis_tao": position.cost_basis_tao,
                    "peak_price_tao": position.peak_price_tao,
                    "last_price_tao": position.last_price_tao,
                    "market_value_tao": position.market_value_tao,
                    "return_pct": position.return_pct,
                    "score": position.score,
                    "opened_at": self._iso(position.opened_at),
                    "updated_at": self._iso(position.updated_at),
                }
            )
        return payload

    async def performance_payload(self) -> dict[str, Any]:
        if not self.settings.dry_run:
            return {
                "available": False,
                "dry_run": False,
                "message": "Paper-trading performance is only available when DRY_RUN=true.",
            }

        positions = await self.store.list_positions()
        cash_tao = await self.store.get_cash_tao()
        fills = await self.store.list_fills(dry_run_only=True, ascending=True)
        metrics = await self.store.list_metrics(ascending=True)
        payload = summarize_paper_performance(
            initial_cash_tao=self.settings.initial_cash_tao,
            cash_tao=cash_tao,
            positions=positions,
            fills=fills,
            metrics=metrics,
        )
        payload["available"] = True
        payload["deployed_tao"] = round(sum(position.market_value_tao for position in positions.values()), 8)
        payload["last_rebalance_at"] = self._iso(self.status.last_rebalance_at)
        payload["last_exit_watch_at"] = self._iso(self.status.last_exit_watch_at)
        payload["open_position_details"] = await self.positions_payload()
        return payload

    async def equity_payload(self, range_key: str) -> dict[str, Any]:
        metrics = await self.store.list_metrics(start_at=self._range_start(range_key), ascending=True)
        return {
            "range": range_key,
            "points": [
                {
                    "timestamp": point["created_at"],
                    "equity_tao": round(float(point["total_equity_tao"]), 8),
                    "cash_tao": round(float(point["cash_tao"]), 8),
                    "drawdown_pct": round(float(point["drawdown_pct"]), 4),
                    "kill_switch": bool(point["kill_switch"]),
                }
                for point in metrics
            ],
        }

    async def fills_payload(
        self,
        *,
        limit: int = 100,
        side: str | None = None,
        netuid: int | None = None,
    ) -> dict[str, Any]:
        fills = await self.store.list_fills(
            limit=limit,
            side=side,
            netuid=netuid,
            ascending=False,
        )
        return {
            "items": [
                {
                    **fill,
                    "dry_run": bool(fill["dry_run"]),
                }
                for fill in fills
            ]
        }

    async def metrics_payload(self, *, limit: int = 500) -> dict[str, Any]:
        metrics = await self.store.list_metrics(limit=limit, ascending=False)
        return {
            "items": [
                {
                    "created_at": point["created_at"],
                    "total_equity_tao": round(float(point["total_equity_tao"]), 8),
                    "cash_tao": round(float(point["cash_tao"]), 8),
                    "drawdown_pct": round(float(point["drawdown_pct"]), 4),
                    "kill_switch": bool(point["kill_switch"]),
                }
                for point in metrics
            ]
        }

    async def export_payload(self) -> dict[str, Any]:
        files = await self.store.export_tables(self.settings.export_path)
        return {"files": files}

    async def run_rebalance_cycle(self, manual: bool = False) -> None:
        async with self._rebalance_lock:
            await self._run_rebalance_cycle(manual=manual)

    async def trigger_rebalance(self) -> dict[str, Any]:
        if self._rebalance_in_progress():
            payload = await self.status_payload()
            payload["rebalance_queued"] = False
            return payload

        self._manual_rebalance_task = asyncio.create_task(self.run_rebalance_cycle(manual=True))
        self._manual_rebalance_task.add_done_callback(self._consume_manual_rebalance_result)
        payload = await self.status_payload()
        payload["rebalance_queued"] = True
        return payload

    async def run_exit_watch(self) -> None:
        async with self._exit_lock:
            await self._run_exit_watch()

    async def _run_rebalance_cycle(self, manual: bool = False) -> None:
        if self.status.kill_switch_engaged or (self.status.paused and not manual):
            self.status.last_rebalance_at = self._now()
            return
        try:
            positions = await self.store.list_positions()
            cash_tao = await self.store.get_cash_tao()
            markets = await self.provider.fetch_market_data(self.settings.universe_allowlist or None)
            candidates = self.strategy.rank(markets)
            market_by_netuid = {candidate.market.netuid: candidate.market for candidate in candidates}
            candidate_by_netuid = {candidate.market.netuid: candidate for candidate in candidates}
            self.status.degraded_mode = any(candidate.score.degraded_mode for candidate in candidates)

            for position in positions.values():
                candidate = candidate_by_netuid.get(position.netuid)
                if candidate is None:
                    continue
                position.refresh_price(candidate.market.price_tao, candidate.score.total)
                await self.store.upsert_position(position)

            total_equity_tao = cash_tao + sum(position.market_value_tao for position in positions.values())
            drawdown_pct = await self._drawdown_pct(total_equity_tao)
            if drawdown_pct >= self.settings.daily_kill_switch_drawdown_pct:
                await self._engage_kill_switch(total_equity_tao, cash_tao, drawdown_pct)
                return

            for candidate in candidates[:50]:
                await self.store.record_decision(
                    decision_type="candidate",
                    reason="ranked",
                    netuid=candidate.market.netuid,
                    symbol=candidate.market.symbol,
                    score=candidate.score.total,
                    passed=candidate.filters.passed,
                    payload={
                        "rank": candidate.rank,
                        "filters": candidate.filters.reasons,
                        "score": asdict(candidate.score),
                    },
                )

            intents = self.portfolio.build_rebalance_plan(candidates, positions, cash_tao, total_equity_tao)
            cash_tao = await self._execute_intents(intents, positions, market_by_netuid, cash_tao)
            total_equity_tao = cash_tao + sum(position.market_value_tao for position in positions.values())
            drawdown_pct = await self._drawdown_pct(total_equity_tao)
            await self.store.record_metric(
                total_equity_tao=total_equity_tao,
                cash_tao=cash_tao,
                drawdown_pct=drawdown_pct,
                kill_switch=self.status.kill_switch_engaged,
            )
            self.status.last_rebalance_at = self._now()
            self.status.last_error = None
        except Exception as exc:
            self.status.last_error = str(exc)
            self.status.last_rebalance_at = self._now()
            self.logger.exception("rebalance cycle failed")

    async def _run_exit_watch(self) -> None:
        if self.status.kill_switch_engaged or (self.status.paused and not manual):
            self.status.last_exit_watch_at = self._now()
            return
        try:
            positions = await self.store.list_positions()
            if not positions:
                self.status.last_exit_watch_at = self._now()
                return
            cash_tao = await self.store.get_cash_tao()
            markets = await self.provider.fetch_market_data(list(positions.keys()))
            market_by_netuid = {market.netuid: market for market in markets}
            total_equity_tao = cash_tao + sum(position.market_value_tao for position in positions.values())
            intents: list[TradeIntent] = []
            for position in positions.values():
                market = market_by_netuid.get(position.netuid)
                if market is None:
                    continue
                position.refresh_price(market.price_tao, position.score)
                reasons = self.strategy.check_exit(position, market, total_equity_tao)
                if reasons:
                    intents.append(
                        TradeIntent(
                            side=TradeSide.SELL,
                            netuid=position.netuid,
                            symbol=position.symbol,
                            reason=",".join(reasons),
                            amount_alpha=position.alpha_amount,
                            amount_tao=position.market_value_tao,
                            score=position.score,
                        )
                    )
            cash_tao = await self._execute_intents(intents, positions, market_by_netuid, cash_tao)
            total_equity_tao = cash_tao + sum(position.market_value_tao for position in positions.values())
            drawdown_pct = await self._drawdown_pct(total_equity_tao)
            await self.store.record_metric(
                total_equity_tao=total_equity_tao,
                cash_tao=cash_tao,
                drawdown_pct=drawdown_pct,
                kill_switch=self.status.kill_switch_engaged,
            )
            self.status.last_exit_watch_at = self._now()
            self.status.last_error = None
        except Exception as exc:
            self.status.last_error = str(exc)
            self.status.last_exit_watch_at = self._now()
            self.logger.exception("exit watch failed")

    async def _execute_intents(
        self,
        intents: list[TradeIntent],
        positions: dict[int, Position],
        market_by_netuid: dict[int, Any],
        cash_tao: float,
    ) -> float:
        for intent in intents:
            market = market_by_netuid.get(intent.netuid)
            if market is None:
                await self.store.record_decision(
                    decision_type="skip",
                    reason="market_missing",
                    netuid=intent.netuid,
                    symbol=intent.symbol,
                    score=intent.score,
                    payload={"intent": asdict(intent)},
                )
                continue
            if abs(market.price_move_since_snapshot_pct) > self.settings.stale_price_abort_pct:
                await self.store.record_decision(
                    decision_type="skip",
                    reason="stale_price_abort",
                    netuid=intent.netuid,
                    symbol=intent.symbol,
                    score=intent.score,
                    payload={"intent": asdict(intent), "price_move_pct": market.price_move_since_snapshot_pct},
                )
                continue
            try:
                fill = await self.executor.execute(intent, market)
            except ExecutionError as exc:
                await self.store.record_decision(
                    decision_type="execution_rejected",
                    reason=str(exc),
                    netuid=intent.netuid,
                    symbol=intent.symbol,
                    score=intent.score,
                    payload={"intent": asdict(intent)},
                )
                continue
            except Exception as exc:
                self.status.last_error = str(exc)
                await self.store.record_decision(
                    decision_type="execution_failed",
                    reason=str(exc),
                    netuid=intent.netuid,
                    symbol=intent.symbol,
                    score=intent.score,
                    payload={"intent": asdict(intent)},
                )
                continue
            cash_tao = await self._apply_fill(fill, positions, market, cash_tao)
        return cash_tao

    async def _apply_fill(
        self,
        fill: Any,
        positions: dict[int, Position],
        market: Any,
        cash_tao: float,
    ) -> float:
        if fill.side is TradeSide.BUY:
            cash_tao -= fill.amount_tao
            position = positions.get(fill.netuid)
            if position is None:
                position = Position(
                    netuid=fill.netuid,
                    symbol=fill.symbol,
                    alpha_amount=fill.amount_alpha,
                    entry_price_tao=fill.price_tao,
                    cost_basis_tao=fill.amount_tao,
                    peak_price_tao=market.price_tao,
                    last_price_tao=market.price_tao,
                    score=None,
                )
                positions[fill.netuid] = position
            else:
                position.cost_basis_tao += fill.amount_tao
                position.alpha_amount += fill.amount_alpha
                position.entry_price_tao = position.cost_basis_tao / max(position.alpha_amount, 1e-9)
                position.refresh_price(market.price_tao, position.score)
            await self.store.upsert_position(position)
        else:
            cash_tao += fill.amount_tao
            position = positions.get(fill.netuid)
            if position is not None:
                average_cost = position.cost_basis_tao / max(position.alpha_amount, 1e-9)
                position.alpha_amount = max(position.alpha_amount - fill.amount_alpha, 0.0)
                position.cost_basis_tao = max(position.cost_basis_tao - (average_cost * fill.amount_alpha), 0.0)
                if position.alpha_amount <= 1e-9:
                    positions.pop(fill.netuid, None)
                    await self.store.delete_position(fill.netuid)
                else:
                    position.entry_price_tao = position.cost_basis_tao / max(position.alpha_amount, 1e-9)
                    position.refresh_price(market.price_tao, position.score)
                    await self.store.upsert_position(position)

        await self.store.record_fill(fill)
        await self.store.set_cash_tao(cash_tao)
        await self.store.record_decision(
            decision_type="fill",
            reason=fill.reason,
            netuid=fill.netuid,
            symbol=fill.symbol,
            score=None,
            payload={
                "fill": {
                    "netuid": fill.netuid,
                    "symbol": fill.symbol,
                    "side": fill.side.value,
                    "amount_tao": fill.amount_tao,
                    "amount_alpha": fill.amount_alpha,
                    "price_tao": fill.price_tao,
                    "slippage_pct": fill.slippage_pct,
                    "endpoint": fill.endpoint,
                    "dry_run": fill.dry_run,
                }
            },
        )
        return cash_tao

    async def _drawdown_pct(self, total_equity_tao: float) -> float:
        starting_equity = await self.store.starting_equity_for_day()
        if starting_equity is None or starting_equity <= 0:
            return 0.0
        return max(((starting_equity - total_equity_tao) / starting_equity) * 100.0, 0.0)

    async def _engage_kill_switch(self, total_equity_tao: float, cash_tao: float, drawdown_pct: float) -> None:
        self.status.kill_switch_engaged = True
        await self.store.set_kill_switch(True)
        await self.store.record_decision(
            decision_type="kill_switch",
            reason="daily_drawdown_limit_breached",
            payload={"drawdown_pct": drawdown_pct},
        )
        await self.store.record_metric(
            total_equity_tao=total_equity_tao,
            cash_tao=cash_tao,
            drawdown_pct=drawdown_pct,
            kill_switch=True,
        )

    def _rebalance_in_progress(self) -> bool:
        return self._rebalance_lock.locked() or (
            self._manual_rebalance_task is not None and not self._manual_rebalance_task.done()
        )

    def _consume_manual_rebalance_result(self, task: asyncio.Task[None]) -> None:
        try:
            task.result()
        except asyncio.CancelledError:
            return
        except Exception:
            self.logger.exception("manual rebalance task failed")

    def _iso(self, value: datetime | None) -> str | None:
        return value.isoformat() if value is not None else None

    def _range_start(self, range_key: str) -> datetime | None:
        offsets = {
            "24h": timedelta(hours=24),
            "7d": timedelta(days=7),
            "30d": timedelta(days=30),
            "all": None,
        }
        offset = offsets.get(range_key)
        if offset is None:
            return None
        return datetime.now(timezone.utc) - offset

    def _now(self) -> datetime:
        return datetime.now().astimezone()









