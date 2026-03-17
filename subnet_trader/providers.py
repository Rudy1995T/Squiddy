from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .config import Settings
from .indicators import gini_coefficient, pct_change
from .models import Candle, FlowWindow, SubnetMarketData


def _utc_from_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    text = str(value)
    if text.endswith("Z"):
        text = text.replace("Z", "+00:00")
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def _coerce_float(row: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in row and row[key] is not None:
            return float(row[key])
    return default


def _coerce_int(row: dict[str, Any], *keys: str, default: int = 0) -> int:
    for key in keys:
        if key in row and row[key] is not None:
            return int(row[key])
    return default


def _coerce_text(row: dict[str, Any], *keys: str, default: str = "") -> str:
    for key in keys:
        if key in row and row[key] is not None:
            return str(row[key])
    return default


def _extract_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("data", "results", "items", "history", "rows"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def _coerce_rao_to_tao(row: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in row and row[key] is not None:
            return float(row[key]) / 1_000_000_000.0
    return default


def _pool_tao_from_row(row: dict[str, Any]) -> float:
    direct = _coerce_float(row, "tao_in", "pool_tao", default=0.0)
    if direct > 0:
        return direct
    return _coerce_rao_to_tao(row, "total_tao", "tao_in_pool", default=0.0)


def _pool_alpha_from_row(row: dict[str, Any]) -> float:
    direct = _coerce_float(row, "alpha_in", "pool_alpha", default=0.0)
    if direct > 0:
        return direct
    return _coerce_rao_to_tao(row, "alpha_in_pool", "total_alpha", default=0.0)


class TaostatsClient:
    def __init__(self, settings: Settings):
        headers = {"Accept": "application/json"}
        if settings.taostats_api_key:
            headers["Authorization"] = settings.taostats_api_key
            headers["X-API-Key"] = settings.taostats_api_key
        self.settings = settings
        self.logger = logging.getLogger("subnet_trader.taostats")
        self._latest_snapshot: dict[int, dict[str, Any]] = {}
        self._snapshot_loaded_at: float | None = None
        self._request_timestamps: list[float] = []
        self._request_lock = asyncio.Lock()
        self._market_fetch_limit = asyncio.Semaphore(4)
        self.client = httpx.AsyncClient(
            base_url=settings.taostats_base_url,
            headers=headers,
            timeout=httpx.Timeout(20.0),
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def _load_latest_snapshot(self, force: bool = False) -> dict[int, dict[str, Any]]:
        ttl = max(self.settings.taostats_cache_ttl_sec, 0)
        if (
            not force
            and self._latest_snapshot
            and self._snapshot_loaded_at is not None
            and ttl > 0
            and (time.monotonic() - self._snapshot_loaded_at) < ttl
        ):
            return self._latest_snapshot

        payload = await self._get("/api/dtao/pool/latest/v1", params={"limit": 256})
        rows = _extract_rows(payload)
        snapshot: dict[int, dict[str, Any]] = {}
        for row in rows:
            netuid = _coerce_int(row, "netuid", "subnet_id", default=-1)
            if netuid > 0:
                snapshot[netuid] = row
        self._latest_snapshot = snapshot
        self._snapshot_loaded_at = time.monotonic()
        return snapshot

    async def discover_subnets(self) -> list[int]:
        if self.settings.universe_allowlist:
            return [netuid for netuid in self.settings.universe_allowlist if netuid != 0]
        snapshot = await self._load_latest_snapshot()
        return sorted(snapshot.keys())

    async def fetch_market_data(self, netuids: Iterable[int] | None = None) -> list[SubnetMarketData]:
        snapshot = await self._load_latest_snapshot()
        target_netuids = list(netuids) if netuids is not None else sorted(snapshot.keys())
        if self.settings.taostats_snapshot_only:
            return self._markets_from_snapshot(target_netuids)

        tasks = [self._fetch_single_market(netuid) for netuid in target_netuids if netuid != 0]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        markets: list[SubnetMarketData] = []
        for netuid, result in zip(target_netuids, results, strict=False):
            if isinstance(result, Exception):
                self.logger.warning("failed to fetch market data for netuid %s: %s", netuid, result)
                continue
            markets.append(result)
        return markets

    def _markets_from_snapshot(self, netuids: Iterable[int]) -> list[SubnetMarketData]:
        markets: list[SubnetMarketData] = []
        for netuid in netuids:
            if netuid == 0:
                continue
            latest = self._latest_snapshot.get(netuid)
            if latest is None:
                continue
            try:
                markets.append(self._market_from_snapshot(netuid, latest))
            except Exception as exc:
                self.logger.warning("failed to build snapshot market data for netuid %s: %s", netuid, exc)
        return markets

    def _market_from_snapshot(self, netuid: int, latest: dict[str, Any]) -> SubnetMarketData:
        symbol = _coerce_text(latest, "symbol", "ticker", "subnet_name", default=f"SN{netuid}")
        pool_tao = _pool_tao_from_row(latest)
        pool_alpha = _pool_alpha_from_row(latest)
        if pool_tao <= 0 or pool_alpha <= 0:
            raise ValueError(f"invalid pool reserves for netuid {netuid}")

        latest_price = _coerce_float(latest, "price", "price_tao", default=0.0)
        if latest_price <= 0 and pool_alpha > 0:
            latest_price = pool_tao / pool_alpha
        if latest_price <= 0:
            raise ValueError(f"invalid price for netuid {netuid}")

        candles = self._snapshot_candles(latest, latest_price)
        if len(candles) < 20:
            raise ValueError(f"not enough candles for netuid {netuid}")

        flow_windows = self._fallback_flow(candles, pool_tao)
        daily_return, weekly_return, monthly_return = self._returns_from_candles(candles)

        return SubnetMarketData(
            netuid=netuid,
            symbol=symbol,
            price_tao=latest_price,
            pool_tao=pool_tao,
            pool_alpha=pool_alpha,
            candles_4h=candles,
            daily_return_pct=daily_return,
            weekly_return_pct=weekly_return,
            monthly_return_pct=monthly_return,
            flow_1h=flow_windows[0],
            flow_4h_recent=flow_windows[1],
            flow_4h_previous=flow_windows[2],
            gini=None,
            pool_tao_4h_ago=pool_tao,
            degraded_mode=True,
        )

    def _snapshot_candles(self, latest: dict[str, Any], latest_price: float) -> list[Candle]:
        points = self._price_points_from_snapshot(latest)
        candles = self._candles_from_price_points(points, interval_hours=4)

        spot_timestamp = points[-1][0] if points else datetime.now(timezone.utc)
        if candles:
            if spot_timestamp <= candles[-1].timestamp:
                spot_timestamp = candles[-1].timestamp + timedelta(minutes=1)
        candles.append(
            Candle(
                timestamp=spot_timestamp,
                open=latest_price,
                high=latest_price,
                low=latest_price,
                close=latest_price,
                volume=0.0,
            )
        )
        return self._ensure_min_candles(candles, minimum=20)

    def _price_points_from_snapshot(self, latest: dict[str, Any]) -> list[tuple[datetime, float]]:
        points: list[tuple[datetime, float]] = []
        for row in latest.get("seven_day_prices", []):
            if not isinstance(row, dict):
                continue
            timestamp = row.get("timestamp") or row.get("time") or row.get("ts") or row.get("datetime")
            price = row.get("price") or row.get("close") or row.get("c")
            if timestamp is None or price is None:
                continue
            price_value = float(price)
            if price_value <= 0:
                continue
            points.append((_utc_from_timestamp(timestamp), price_value))
        points.sort(key=lambda item: item[0])
        return points

    def _candles_from_price_points(self, points: list[tuple[datetime, float]], interval_hours: int) -> list[Candle]:
        if not points:
            return []

        buckets: list[tuple[datetime, list[float]]] = []
        current_start: datetime | None = None
        current_prices: list[float] = []
        for timestamp, price in points:
            bucket_start = self._bucket_start(timestamp, interval_hours)
            if current_start != bucket_start:
                if current_start is not None and current_prices:
                    buckets.append((current_start, current_prices))
                current_start = bucket_start
                current_prices = [price]
            else:
                current_prices.append(price)
        if current_start is not None and current_prices:
            buckets.append((current_start, current_prices))

        if len(buckets) > 1:
            buckets = buckets[:-1]

        candles: list[Candle] = []
        for bucket_start, prices in buckets:
            candles.append(
                Candle(
                    timestamp=bucket_start,
                    open=prices[0],
                    high=max(prices),
                    low=min(prices),
                    close=prices[-1],
                    volume=float(len(prices)),
                )
            )
        return candles

    def _ensure_min_candles(self, candles: list[Candle], minimum: int) -> list[Candle]:
        if not candles:
            return candles
        padded = list(candles)
        while len(padded) < minimum:
            first = padded[0]
            padded.insert(
                0,
                Candle(
                    timestamp=first.timestamp - timedelta(hours=4),
                    open=first.open,
                    high=first.high,
                    low=first.low,
                    close=first.close,
                    volume=0.0,
                ),
            )
        return padded

    def _bucket_start(self, timestamp: datetime, interval_hours: int) -> datetime:
        timestamp = timestamp.astimezone(timezone.utc)
        bucket_hour = timestamp.hour - (timestamp.hour % interval_hours)
        return timestamp.replace(hour=bucket_hour, minute=0, second=0, microsecond=0)

    async def _fetch_single_market(self, netuid: int) -> SubnetMarketData:
        async with self._market_fetch_limit:
            pool_payload, candle_payload, flow_payload, distribution_payload = await asyncio.gather(
                self._get("/api/dtao/pool/history/v1", params={"netuid": netuid, "interval": "4h", "limit": 2}),
                self._get(
                    "/api/dtao/tradingview/udf/history",
                    params={"netuid": netuid, "resolution": 240, "countback": 240},
                ),
                self._get("/api/dtao/tao_flow/v1", params={"netuid": netuid}),
                self._get("/api/subnet/distribution/coldkey/v1", params={"netuid": netuid}),
                return_exceptions=True,
            )

        pool_rows = [] if isinstance(pool_payload, Exception) else self._sort_rows(_extract_rows(pool_payload))
        latest = self._latest_snapshot.get(netuid) or (pool_rows[-1] if pool_rows else None)
        if latest is None:
            raise ValueError(f"pool snapshot missing for netuid {netuid}")
        symbol = _coerce_text(latest, "symbol", "ticker", "subnet_name", default=f"SN{netuid}")
        pool_tao = _pool_tao_from_row(latest)
        pool_alpha = _pool_alpha_from_row(latest)
        if pool_tao <= 0 or pool_alpha <= 0:
            raise ValueError(f"invalid pool reserves for netuid {netuid}")

        candles = self._parse_candles(candle_payload)
        if not candles and latest.get("seven_day_prices"):
            candles = self._parse_candles({"data": latest["seven_day_prices"]})
        if not candles and pool_rows:
            candles = self._candles_from_pool_history(pool_rows)
        if len(candles) < 20:
            raise ValueError(f"not enough candles for netuid {netuid}")

        flow_windows, degraded_mode = self._parse_flow(flow_payload, candles, pool_tao)
        gini = self._parse_distribution(distribution_payload)
        daily_return, weekly_return, monthly_return = self._returns_from_candles(candles)
        latest_price = candles[-1].close

        return SubnetMarketData(
            netuid=netuid,
            symbol=symbol,
            price_tao=latest_price,
            pool_tao=pool_tao,
            pool_alpha=pool_alpha,
            candles_4h=candles,
            daily_return_pct=daily_return,
            weekly_return_pct=weekly_return,
            monthly_return_pct=monthly_return,
            flow_1h=flow_windows[0],
            flow_4h_recent=flow_windows[1],
            flow_4h_previous=flow_windows[2],
            gini=gini,
            pool_tao_4h_ago=_pool_tao_from_row(pool_rows[-2]) if len(pool_rows) >= 2 else pool_tao,
            degraded_mode=degraded_mode,
        )

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        for attempt in range(3):
            await self._wait_for_slot()
            response = await self.client.get(path, params=params)
            if response.status_code == 429 and attempt < 2:
                retry_after = float(response.headers.get("Retry-After") or 0.0)
                await asyncio.sleep(max(retry_after, float(2 ** attempt)))
                continue
            response.raise_for_status()
            return response.json()
        raise RuntimeError(f"Taostats request exhausted retries for {path}")

    async def _wait_for_slot(self) -> None:
        limit = max(self.settings.taostats_rate_limit_per_min, 0)
        if limit <= 0:
            return
        async with self._request_lock:
            while True:
                now = time.monotonic()
                cutoff = now - 60.0
                self._request_timestamps = [timestamp for timestamp in self._request_timestamps if timestamp > cutoff]
                if len(self._request_timestamps) < limit:
                    self._request_timestamps.append(now)
                    return
                sleep_for = 60.0 - (now - self._request_timestamps[0]) + 0.05
                await asyncio.sleep(max(sleep_for, 0.05))

    def _sort_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            return rows
        sortable: list[tuple[datetime, dict[str, Any]]] = []
        unsortable: list[dict[str, Any]] = []
        for row in rows:
            timestamp = row.get("timestamp") or row.get("time") or row.get("ts") or row.get("datetime")
            if timestamp is None:
                unsortable.append(row)
                continue
            sortable.append((_utc_from_timestamp(timestamp), row))
        sortable.sort(key=lambda item: item[0])
        return [row for _, row in sortable] + unsortable

    def _parse_candles(self, payload: Any) -> list[Candle]:
        if isinstance(payload, dict) and all(key in payload for key in ("t", "o", "h", "l", "c")):
            volumes = payload.get("v") or [0.0] * len(payload["t"])
            candles: list[Candle] = []
            for timestamp, open_price, high, low, close, volume in zip(
                payload["t"],
                payload["o"],
                payload["h"],
                payload["l"],
                payload["c"],
                volumes,
                strict=False,
            ):
                candles.append(
                    Candle(
                        timestamp=_utc_from_timestamp(timestamp),
                        open=float(open_price),
                        high=float(high),
                        low=float(low),
                        close=float(close),
                        volume=float(volume),
                    )
                )
            return candles

        rows = self._sort_rows(_extract_rows(payload))
        candles: list[Candle] = []
        for row in rows:
            timestamp = row.get("timestamp") or row.get("time") or row.get("ts") or row.get("datetime")
            if timestamp is None:
                continue
            candles.append(
                Candle(
                    timestamp=_utc_from_timestamp(timestamp),
                    open=_coerce_float(row, "open", "o", "price", "price_tao"),
                    high=_coerce_float(row, "high", "h", "price", "price_tao"),
                    low=_coerce_float(row, "low", "l", "price", "price_tao"),
                    close=_coerce_float(row, "close", "c", "price", "price_tao"),
                    volume=_coerce_float(row, "volume", "v"),
                )
            )
        return candles

    def _candles_from_pool_history(self, rows: list[dict[str, Any]]) -> list[Candle]:
        candles: list[Candle] = []
        for row in rows:
            timestamp = row.get("timestamp") or row.get("time") or row.get("ts") or row.get("datetime")
            if timestamp is None:
                continue
            tao_in = _pool_tao_from_row(row)
            alpha_in = _pool_alpha_from_row(row)
            price = _coerce_float(row, "price_tao", "price", default=0.0)
            if price <= 0 and alpha_in > 0:
                price = tao_in / alpha_in
            candles.append(
                Candle(
                    timestamp=_utc_from_timestamp(timestamp),
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=0.0,
                )
            )
        return candles

    def _parse_flow(
        self,
        payload: Any,
        candles: list[Candle],
        pool_tao: float,
    ) -> tuple[tuple[FlowWindow, FlowWindow, FlowWindow], bool]:
        if isinstance(payload, Exception):
            return self._fallback_flow(candles, pool_tao), True
        rows = self._sort_rows(_extract_rows(payload))
        if not rows:
            return self._fallback_flow(candles, pool_tao), True

        one_hour = self._match_flow_row(rows, {"1h", "60m", "hour", "last_1h"})
        four_hour_rows = [
            row for row in rows
            if _coerce_text(row, "window", "interval", "lookback", "bucket", "label", "period").lower().replace(" ", "") in {"4h", "240m", "last_4h"}
        ]
        recent_4h = four_hour_rows[-1] if four_hour_rows else None
        previous_4h = four_hour_rows[-2] if len(four_hour_rows) >= 2 else None
        if one_hour is None or recent_4h is None or previous_4h is None:
            return self._fallback_flow(candles, pool_tao), True
        return (
            self._flow_window("1h", one_hour),
            self._flow_window("4h_recent", recent_4h),
            self._flow_window("4h_previous", previous_4h),
        ), False

    def _match_flow_row(self, rows: list[dict[str, Any]], accepted: set[str]) -> dict[str, Any] | None:
        for row in rows:
            label = _coerce_text(row, "window", "interval", "lookback", "bucket", "label", "period").lower().replace(" ", "")
            if label in accepted:
                return row
        return None

    def _flow_window(self, label: str, row: dict[str, Any]) -> FlowWindow:
        return FlowWindow(
            label=label,
            net_tao=_coerce_float(row, "net_tao_flow", "net_flow", "net_tao", default=0.0),
            buyers=_coerce_int(row, "buyers", "unique_buyers", default=0),
            sellers=_coerce_int(row, "sellers", "unique_sellers", default=0),
        )

    def _fallback_flow(self, candles: list[Candle], pool_tao: float) -> tuple[FlowWindow, FlowWindow, FlowWindow]:
        closes = [candle.close for candle in candles]
        if len(closes) < 3:
            empty = FlowWindow(label="empty", net_tao=0.0)
            return empty, empty, empty
        recent_4h_return = pct_change(closes[-1], closes[-2]) / 100.0
        previous_4h_return = pct_change(closes[-2], closes[-3]) / 100.0
        liquidity_scale = min(1.0, 5000.0 / max(pool_tao, 1.0))
        recent_4h_ratio = recent_4h_return * liquidity_scale
        previous_4h_ratio = previous_4h_return * liquidity_scale
        one_hour_ratio = recent_4h_ratio / 4.0
        return (
            FlowWindow(label="1h_fallback", net_tao=one_hour_ratio * pool_tao),
            FlowWindow(label="4h_recent_fallback", net_tao=recent_4h_ratio * pool_tao),
            FlowWindow(label="4h_previous_fallback", net_tao=previous_4h_ratio * pool_tao),
        )

    def _parse_distribution(self, payload: Any) -> float | None:
        if isinstance(payload, Exception):
            return None
        if isinstance(payload, dict):
            for key in ("gini", "gini_coefficient"):
                if key in payload and payload[key] is not None:
                    return float(payload[key])
        rows = _extract_rows(payload)
        if not rows:
            return None
        balances = [
            _coerce_float(row, "balance", "stake", "amount", "value", default=0.0)
            for row in rows
        ]
        return gini_coefficient(balances)

    def _returns_from_candles(self, candles: list[Candle]) -> tuple[float, float, float]:
        closes = [candle.close for candle in candles]
        latest = closes[-1]
        daily = pct_change(latest, closes[-7]) if len(closes) >= 7 else pct_change(latest, closes[0])
        weekly = pct_change(latest, closes[-43]) if len(closes) >= 43 else pct_change(latest, closes[0])
        monthly = pct_change(latest, closes[-181]) if len(closes) >= 181 else pct_change(latest, closes[0])
        return daily, weekly, monthly
