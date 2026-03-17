from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from subnet_trader.config import Settings
from subnet_trader.providers import TaostatsClient, _pool_alpha_from_row, _pool_tao_from_row


def make_snapshot_payload() -> dict[str, list[dict[str, object]]]:
    start = datetime(2026, 3, 1, tzinfo=timezone.utc)
    seven_day_prices = [
        {
            "timestamp": (start + timedelta(hours=index)).isoformat().replace("+00:00", "Z"),
            "price": round(0.01 + (index * 0.0001), 6),
        }
        for index in range(120)
    ]
    return {
        "data": [
            {
                "netuid": 1,
                "symbol": "SN1",
                "price": 0.023,
                "total_tao": "2300000000",
                "alpha_in_pool": "100000000000",
                "seven_day_prices": seven_day_prices,
            }
        ]
    }


class TaostatsAuthTests(unittest.TestCase):
    def test_client_sends_raw_authorization_token(self) -> None:
        client = TaostatsClient(Settings(taostats_api_key="test-key"))
        try:
            self.assertEqual(client.client.headers["Authorization"], "test-key")
            self.assertEqual(client.client.headers["X-API-Key"], "test-key")
        finally:
            asyncio.run(client.close())

    def test_pool_helpers_map_current_taostats_fields(self) -> None:
        row = {
            "total_tao": "1571715082",
            "alpha_in_pool": "636247637",
        }
        self.assertAlmostEqual(_pool_tao_from_row(row), 1.571715082)
        self.assertAlmostEqual(_pool_alpha_from_row(row), 0.636247637)


class TaostatsLowRateTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_market_data_reuses_cached_snapshot(self) -> None:
        client = TaostatsClient(Settings(taostats_cache_ttl_sec=120, taostats_snapshot_only=True))
        self.addAsyncCleanup(client.close)
        client._get = AsyncMock(return_value=make_snapshot_payload())

        markets = await client.fetch_market_data()
        markets_again = await client.fetch_market_data([1])

        self.assertEqual(client._get.await_count, 1)
        self.assertEqual(len(markets), 1)
        self.assertEqual(len(markets_again), 1)
        self.assertGreaterEqual(len(markets[0].candles_4h), 20)
        self.assertTrue(markets[0].degraded_mode)

    async def test_snapshot_only_mode_avoids_subnet_fanout(self) -> None:
        client = TaostatsClient(Settings(taostats_snapshot_only=True))
        self.addAsyncCleanup(client.close)
        client._get = AsyncMock(return_value=make_snapshot_payload())
        client._fetch_single_market = AsyncMock()

        markets = await client.fetch_market_data([1])

        client._fetch_single_market.assert_not_awaited()
        self.assertEqual(len(markets), 1)
        self.assertAlmostEqual(markets[0].price_tao, 0.023)


if __name__ == "__main__":
    unittest.main()
