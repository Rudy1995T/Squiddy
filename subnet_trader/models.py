from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TradeSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(slots=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(slots=True)
class FlowWindow:
    label: str
    net_tao: float
    buyers: int = 0
    sellers: int = 0
    start: datetime | None = None
    end: datetime | None = None

    def normalized(self, pool_tao: float) -> float:
        if pool_tao <= 0:
            return 0.0
        return self.net_tao / pool_tao

    @property
    def wallet_ratio(self) -> float:
        if self.sellers <= 0:
            return float(self.buyers) if self.buyers > 0 else 1.0
        return self.buyers / self.sellers


@dataclass(slots=True)
class SubnetMarketData:
    netuid: int
    symbol: str
    price_tao: float
    pool_tao: float
    pool_alpha: float
    candles_4h: list[Candle]
    daily_return_pct: float
    weekly_return_pct: float
    monthly_return_pct: float
    flow_1h: FlowWindow | None = None
    flow_4h_recent: FlowWindow | None = None
    flow_4h_previous: FlowWindow | None = None
    gini: float | None = None
    pool_tao_4h_ago: float | None = None
    price_move_since_snapshot_pct: float = 0.0
    degraded_mode: bool = False
    snapshot_time: datetime = field(default_factory=utc_now)

    @property
    def pool_tao_change_4h(self) -> float:
        if self.pool_tao_4h_ago is None:
            return 0.0
        return self.pool_tao - self.pool_tao_4h_ago


@dataclass(slots=True)
class FilterResult:
    passed: bool
    reasons: list[str]


@dataclass(slots=True)
class ScoreBreakdown:
    acceleration: float
    breakout: float
    trend: float
    ema_freshness: float
    recent_flow: float
    flow_acceleration: float
    wallet_ratio: float
    flow_multiplier: float
    total: float
    degraded_mode: bool = False

    @property
    def momentum_total(self) -> float:
        return self.acceleration + self.breakout + self.trend + self.ema_freshness

    @property
    def buy_pressure_raw(self) -> float:
        return self.recent_flow + self.flow_acceleration + self.wallet_ratio

    @property
    def buy_pressure_adjusted(self) -> float:
        return self.buy_pressure_raw * self.flow_multiplier


@dataclass(slots=True)
class Candidate:
    market: SubnetMarketData
    filters: FilterResult
    score: ScoreBreakdown
    rank: int = 0


@dataclass(slots=True)
class Position:
    netuid: int
    symbol: str
    alpha_amount: float
    entry_price_tao: float
    cost_basis_tao: float
    peak_price_tao: float
    last_price_tao: float
    opened_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    score: float | None = None

    @property
    def market_value_tao(self) -> float:
        return self.alpha_amount * self.last_price_tao

    @property
    def return_pct(self) -> float:
        if self.entry_price_tao <= 0:
            return 0.0
        return ((self.last_price_tao / self.entry_price_tao) - 1.0) * 100.0

    def refresh_price(self, price_tao: float, score: float | None = None) -> None:
        self.last_price_tao = price_tao
        self.peak_price_tao = max(self.peak_price_tao, price_tao)
        self.updated_at = utc_now()
        self.score = score


@dataclass(slots=True)
class TradeIntent:
    side: TradeSide
    netuid: int
    symbol: str
    reason: str
    amount_tao: float = 0.0
    amount_alpha: float = 0.0
    score: float | None = None
    target_weight: float = 0.0


@dataclass(slots=True)
class Quote:
    netuid: int
    symbol: str
    side: TradeSide
    amount_tao: float
    amount_alpha: float
    expected_alpha: float
    expected_tao: float
    effective_price_tao: float
    slippage_pct: float
    endpoint: str


@dataclass(slots=True)
class Fill:
    netuid: int
    symbol: str
    side: TradeSide
    amount_tao: float
    amount_alpha: float
    price_tao: float
    slippage_pct: float
    endpoint: str
    reason: str
    dry_run: bool
    created_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class ServiceStatus:
    paused: bool = False
    kill_switch_engaged: bool = False
    degraded_mode: bool = False
    last_rebalance_at: datetime | None = None
    last_exit_watch_at: datetime | None = None
    last_error: str | None = None