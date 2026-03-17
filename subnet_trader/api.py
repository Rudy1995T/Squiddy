from __future__ import annotations

from typing import Literal

from fastapi import FastAPI, Query

from .service import TradingService
from .ui import register_ui


def create_app(service: TradingService) -> FastAPI:
    app = FastAPI(title="Subnet Trader", version="0.1.0")
    register_ui(app)

    @app.on_event("startup")
    async def _startup() -> None:
        await service.start()

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        await service.stop()

    @app.get("/health")
    async def health() -> dict:
        return await service.health_payload()

    @app.get("/status")
    async def status() -> dict:
        return await service.status_payload()

    @app.get("/positions")
    async def positions() -> list[dict]:
        return await service.positions_payload()

    @app.get("/paper/performance")
    async def paper_performance() -> dict:
        return await service.performance_payload()

    @app.get("/paper/equity")
    async def paper_equity(
        range: Literal["24h", "7d", "30d", "all"] = Query(default="30d"),
    ) -> dict:
        return await service.equity_payload(range_key=range)

    @app.get("/fills/recent")
    async def recent_fills(
        limit: int = Query(default=100, ge=1, le=500),
        side: Literal["buy", "sell"] | None = Query(default=None),
        netuid: int | None = Query(default=None, ge=0),
    ) -> dict:
        return await service.fills_payload(limit=limit, side=side, netuid=netuid)

    @app.get("/decisions/recent")
    async def recent_decisions(limit: int = Query(default=50, ge=1, le=500)) -> list[dict]:
        return await service.store.recent_decisions(limit=limit)

    @app.get("/metrics/recent")
    async def recent_metrics(limit: int = Query(default=500, ge=1, le=1000)) -> dict:
        return await service.metrics_payload(limit=limit)

    @app.post("/pause")
    async def pause() -> dict:
        return await service.pause()

    @app.post("/resume")
    async def resume() -> dict:
        return await service.resume()

    @app.post("/rebalance")
    async def rebalance() -> dict:
        return await service.trigger_rebalance()

    @app.get("/export")
    async def export() -> dict:
        return await service.export_payload()

    return app

