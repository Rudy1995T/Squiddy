from __future__ import annotations

import asyncio
import shutil
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

from subnet_trader.config import Settings
from subnet_trader.models import Fill, TradeSide

try:
    from subnet_trader.storage import LedgerStore
except ModuleNotFoundError:
    LedgerStore = None

try:
    from subnet_trader.service import TradingService
except ModuleNotFoundError:
    TradingService = None

try:
    from fastapi.testclient import TestClient
    from subnet_trader.api import create_app
except ModuleNotFoundError:
    TestClient = None
    create_app = None


TEST_TEMP_ROOT = Path(".tmp") / "test-dashboard"


def make_tempdir() -> Path:
    TEST_TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = TEST_TEMP_ROOT / uuid.uuid4().hex
    path.mkdir(parents=True, exist_ok=False)
    return path


@unittest.skipIf(LedgerStore is None, "storage dependencies are not installed in the current environment")
class DashboardStoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tempdir = make_tempdir()
        self.store = LedgerStore(self.tempdir / "ledger.db", initial_cash_tao=100.0)
        await self.store.initialize()

    async def asyncTearDown(self) -> None:
        await self.store.close()
        shutil.rmtree(self.tempdir, ignore_errors=True)

    async def test_list_fills_supports_dashboard_filters(self) -> None:
        base_time = datetime(2026, 3, 17, 12, 0, tzinfo=timezone.utc)
        await self.store.record_fill(
            Fill(
                netuid=19,
                symbol="SN19",
                side=TradeSide.BUY,
                amount_tao=4.0,
                amount_alpha=188.2,
                price_tao=0.02125,
                slippage_pct=1.7,
                endpoint="wss://primary",
                reason="target_allocation",
                dry_run=True,
                created_at=base_time,
            )
        )
        await self.store.record_fill(
            Fill(
                netuid=8,
                symbol="SN8",
                side=TradeSide.SELL,
                amount_tao=5.5,
                amount_alpha=210.0,
                price_tao=0.02619,
                slippage_pct=1.2,
                endpoint="wss://secondary",
                reason="stop_loss",
                dry_run=True,
                created_at=base_time + timedelta(minutes=5),
            )
        )

        filtered = await self.store.list_fills(side="sell", netuid=8, ascending=False)

        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["symbol"], "SN8")
        self.assertEqual(filtered[0]["side"], "sell")


@unittest.skipIf(
    LedgerStore is None or TradingService is None,
    "service dependencies are not installed in the current environment",
)
class DashboardServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tempdir = make_tempdir()
        settings = Settings(
            sqlite_path=self.tempdir / "service.db",
            export_path=self.tempdir / "exports",
        )
        self.service = TradingService(settings)
        await self.service.store.initialize()

    async def asyncTearDown(self) -> None:
        await self.service.store.close()
        shutil.rmtree(self.tempdir, ignore_errors=True)

    async def test_equity_payload_filters_to_requested_range(self) -> None:
        now = datetime.now(timezone.utc)
        await self.service.store.record_metric(100.0, 100.0, 0.0, False)
        assert self.service.store.db is not None
        await self.service.store.db.execute(
            "UPDATE metrics SET created_at = ? WHERE created_at = (SELECT MIN(created_at) FROM metrics)",
            ((now - timedelta(days=10)).isoformat(),),
        )
        await self.service.store.db.commit()
        await self.service.store.record_metric(112.5, 40.0, 3.4, False)

        payload = await self.service.equity_payload("7d")

        self.assertEqual(payload["range"], "7d")
        self.assertEqual(len(payload["points"]), 1)
        self.assertAlmostEqual(payload["points"][0]["equity_tao"], 112.5)

    async def test_trigger_rebalance_runs_live_service_cycle(self) -> None:
        expected = {
            "last_rebalance_at": "2026-03-17T21:09:06+00:00",
            "rebalance_in_progress": True,
        }
        self.service.run_rebalance_cycle = AsyncMock()
        self.service.status_payload = AsyncMock(return_value=expected)

        payload = await self.service.trigger_rebalance()
        await asyncio.sleep(0)
        if self.service._manual_rebalance_task is not None:
            await self.service._manual_rebalance_task

        self.service.run_rebalance_cycle.assert_awaited_once_with(manual=True)
        self.assertTrue(payload["rebalance_queued"])
        self.assertTrue(payload["rebalance_in_progress"])


@unittest.skipIf(
    LedgerStore is None or TradingService is None or TestClient is None or create_app is None,
    "FastAPI or service dependencies are not installed in the current environment",
)
class DashboardRouteTests(unittest.TestCase):
    def test_ui_and_dashboard_endpoints_are_served(self) -> None:
        tempdir = make_tempdir()
        try:
            db_path = tempdir / "app.db"
            seed_store = LedgerStore(db_path, initial_cash_tao=100.0)
            asyncio.run(seed_store.initialize())
            asyncio.run(
                seed_store.record_fill(
                    Fill(
                        netuid=11,
                        symbol="SN11",
                        side=TradeSide.BUY,
                        amount_tao=3.0,
                        amount_alpha=150.0,
                        price_tao=0.02,
                        slippage_pct=1.0,
                        endpoint="wss://rpc",
                        reason="target_allocation",
                        dry_run=True,
                        created_at=datetime(2026, 3, 17, 15, 0, tzinfo=timezone.utc),
                    )
                )
            )
            asyncio.run(seed_store.record_metric(103.0, 97.0, 0.5, False))
            asyncio.run(seed_store.close())

            settings = Settings(sqlite_path=db_path, export_path=tempdir / "exports")
            service = TradingService(settings)
            app = create_app(service)

            with TestClient(app) as client:
                service.trigger_rebalance = AsyncMock(
                    return_value={
                        "dry_run": True,
                        "paused": False,
                        "kill_switch_engaged": False,
                        "degraded_mode": True,
                        "last_error": None,
                        "last_rebalance_at": "2026-03-17T21:09:06+00:00",
                        "last_exit_watch_at": None,
                        "cash_tao": 97.0,
                        "total_equity_tao": 103.0,
                        "positions": 1,
                        "rpc_endpoints": [],
                    }
                )
                ui_response = client.get("/ui")
                equity_response = client.get("/paper/equity?range=all")
                fills_response = client.get("/fills/recent?limit=10")
                rebalance_response = client.post("/rebalance")

                self.assertEqual(ui_response.status_code, 200)
                self.assertIn("Subnet Trader Desk", ui_response.text)
                self.assertIn("Rebalance now", ui_response.text)
                self.assertEqual(equity_response.status_code, 200)
                self.assertEqual(equity_response.json()["points"][0]["equity_tao"], 103.0)
                self.assertEqual(fills_response.status_code, 200)
                self.assertEqual(fills_response.json()["items"][0]["symbol"], "SN11")
                self.assertEqual(rebalance_response.status_code, 200)
                self.assertEqual(rebalance_response.json()["last_rebalance_at"], "2026-03-17T21:09:06+00:00")
                service.trigger_rebalance.assert_awaited_once()
        finally:
            shutil.rmtree(tempdir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

