from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_RPC_WS_ENDPOINTS = (
    "wss://api.taostats.io/api/v1/rpc/ws/finney_lite",
    "wss://entrypoint-finney.opentensor.ai:443",
    "wss://lite.chain.opentensor.ai:443",
    "wss://archive.chain.opentensor.ai:443",
)


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_float(value: str | None, default: float) -> float:
    if value is None or value == "":
        return default
    return float(value)


def _parse_int(value: str | None, default: int) -> int:
    if value is None or value == "":
        return default
    return int(value)


def _parse_csv(value: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    if value is None or value == "":
        return default
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _parse_csv_int(value: str | None) -> tuple[int, ...]:
    if value is None or value == "":
        return ()
    return tuple(int(item.strip()) for item in value.split(",") if item.strip())


@dataclass(slots=True, frozen=True)
class Settings:
    taostats_api_key: str = ""
    taostats_base_url: str = "https://api.taostats.io"
    taostats_cache_ttl_sec: int = 60
    taostats_rate_limit_per_min: int = 5
    taostats_snapshot_only: bool = True
    rpc_ws_endpoints: tuple[str, ...] = DEFAULT_RPC_WS_ENDPOINTS
    optional_taoflute_ws_endpoint: str | None = None
    rebalance_interval_min: int = 30
    exit_watch_interval_sec: int = 30
    min_pool_tao: float = 0.0
    max_pool_tao: float = 50000.0
    max_alpha_price_tao: float = 0.10
    max_rsi_14: float = 75.0
    max_gini: float = 0.85
    max_slippage_pct: float = 5.0
    daily_kill_switch_drawdown_pct: float = 20.0
    stop_loss_pct: float = 20.0
    trailing_stop_pct: float = 10.0
    stale_price_abort_pct: float = 5.0
    min_positions: int = 13
    max_positions: int = 20
    gas_reserve_tao: float = 0.20
    max_position_pct: float = 0.10
    min_trade_tao: float = 0.10
    initial_cash_tao: float = 100.0
    dry_run: bool = True
    sqlite_path: Path = Path("data/subnet_trader.db")
    export_path: Path = Path("data/exports")
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8080
    universe_allowlist: tuple[int, ...] = ()
    max_order_pool_fraction: float = 0.02
    ema_period_4h: int = 18
    ema_cross_period_4h: int = 43
    rsi_period: int = 14
    health_fail_threshold: int = 3

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            taostats_api_key=os.getenv("TAOSTATS_API_KEY", ""),
            taostats_base_url=os.getenv("TAOSTATS_BASE_URL", "https://api.taostats.io"),
            taostats_cache_ttl_sec=_parse_int(os.getenv("TAOSTATS_CACHE_TTL_SEC"), 60),
            taostats_rate_limit_per_min=_parse_int(os.getenv("TAOSTATS_RATE_LIMIT_PER_MIN"), 5),
            taostats_snapshot_only=_parse_bool(os.getenv("TAOSTATS_SNAPSHOT_ONLY"), True),
            rpc_ws_endpoints=_parse_csv(os.getenv("RPC_WS_ENDPOINTS"), DEFAULT_RPC_WS_ENDPOINTS),
            optional_taoflute_ws_endpoint=os.getenv("TAOFLUTE_WS_ENDPOINT") or None,
            rebalance_interval_min=_parse_int(os.getenv("REBALANCE_INTERVAL_MIN"), 30),
            exit_watch_interval_sec=_parse_int(os.getenv("EXIT_WATCH_INTERVAL_SEC"), 30),
            min_pool_tao=_parse_float(os.getenv("MIN_POOL_TAO"), 0.0),
            max_pool_tao=_parse_float(os.getenv("MAX_POOL_TAO"), 50000.0),
            max_alpha_price_tao=_parse_float(os.getenv("MAX_ALPHA_PRICE_TAO"), 0.10),
            max_rsi_14=_parse_float(os.getenv("MAX_RSI_14"), 75.0),
            max_gini=_parse_float(os.getenv("MAX_GINI"), 0.85),
            max_slippage_pct=_parse_float(os.getenv("MAX_SLIPPAGE_PCT"), 5.0),
            daily_kill_switch_drawdown_pct=_parse_float(
                os.getenv("DAILY_KILL_SWITCH_DRAWDOWN_PCT"),
                20.0,
            ),
            stop_loss_pct=_parse_float(os.getenv("STOP_LOSS_PCT"), 20.0),
            trailing_stop_pct=_parse_float(os.getenv("TRAILING_STOP_PCT"), 10.0),
            stale_price_abort_pct=_parse_float(os.getenv("STALE_PRICE_ABORT_PCT"), 5.0),
            min_positions=_parse_int(os.getenv("MIN_POSITIONS"), 13),
            max_positions=_parse_int(os.getenv("MAX_POSITIONS"), 20),
            gas_reserve_tao=_parse_float(os.getenv("GAS_RESERVE_TAO"), 0.20),
            max_position_pct=_parse_float(os.getenv("MAX_POSITION_PCT"), 0.10),
            min_trade_tao=_parse_float(os.getenv("MIN_TRADE_TAO"), 0.10),
            initial_cash_tao=_parse_float(os.getenv("INITIAL_CASH_TAO"), 100.0),
            dry_run=_parse_bool(os.getenv("DRY_RUN"), True),
            sqlite_path=Path(os.getenv("SQLITE_PATH", "data/subnet_trader.db")),
            export_path=Path(os.getenv("EXPORT_PATH", "data/exports")),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            host=os.getenv("HOST", "0.0.0.0"),
            port=_parse_int(os.getenv("PORT"), 8080),
            universe_allowlist=_parse_csv_int(os.getenv("UNIVERSE_ALLOWLIST")),
            max_order_pool_fraction=_parse_float(os.getenv("MAX_ORDER_POOL_FRACTION"), 0.02),
            ema_period_4h=_parse_int(os.getenv("EMA_PERIOD_4H"), 18),
            ema_cross_period_4h=_parse_int(os.getenv("EMA_CROSS_PERIOD_4H"), 43),
            rsi_period=_parse_int(os.getenv("RSI_PERIOD"), 14),
            health_fail_threshold=_parse_int(os.getenv("HEALTH_FAIL_THRESHOLD"), 3),
        )

    def ensure_directories(self) -> None:
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        self.export_path.mkdir(parents=True, exist_ok=True)
