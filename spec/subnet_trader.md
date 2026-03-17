# Bittensor Subnet Flow-Momentum Trading Bot

> Spec and architecture for an automated trading daemon for subnet alpha tokens on the Bittensor network.

---

## Table of Contents

- [Context and Constraints](#context-and-constraints)
- [Data and Integration Points](#data-and-integration-points)
  - [On-Chain Primitives](#on-chain-primitives-to-model)
  - [Market Data: Taostats Pro](#market-data-taostats-pro-api)
  - [Chain Connectivity: RPC Strategy](#chain-connectivity-replacing-flamewire-with-taostats-hosted-rpc--official-fallbacks)
  - [Units and Signing](#units-and-signing)
- [Strategy Specification](#strategy-specification-flow-momentum-scoring-filters-and-portfolio-construction)
  - [Universe and Scanning Cadence](#universe-and-scanning-cadence)
  - [Hard Entry Filters](#hard-entry-filters)
  - [Scoring Model](#scoring-model-100-points-total)
  - [Portfolio Construction and Sizing](#portfolio-construction-and-sizing)
- [Execution, Rotation, and Risk Controls](#execution-rotation-and-risk-controls)
  - [Execution Semantics](#execution-semantics-buy-and-sell)
  - [Rotation Rules](#rotation-rules-score-driven)
  - [Exit Rules](#exit-rules)
  - [Slippage and Order Construction](#slippage-price-impact-and-order-construction)
- [System Architecture](#system-architecture-and-full-stack)
  - [Proposed Components](#proposed-components)
  - [RPC Endpoint Pool](#rpc-strategy-endpoint-pool-taostats-hosted--official)
  - [Recommended Stack](#recommended-stack-choices-biased-for-raspberry-pi)
- [Testing, Deployment, and Operations](#testing-deployment-and-operational-checklist)
  - [Testing Approach](#testing-approach)
  - [Deployment Outline](#deployment-outline-for-the-raspberry-pi)
  - [Configuration Surface](#minimal-configuration-surface)
  - [Operational Security](#operational-security-requirements)

---

## Context and Constraints

This spec targets an automated trading daemon for **subnet alpha tokens** on the Bittensor decentralized AI network, designed to run continuously on a low-power device (Raspberry Pi). Bittensor's subnet tokens are acquired and sold through **subnet pools** (AMM-style liquidity) by staking into a subnet (TAO -> alpha) and unstaking (alpha -> TAO).

Two constraints fundamentally shape the strategy:

First, **flow must be normalised by pool depth**, not treated as an absolute "24h net buys" number. A fixed inflow (e.g., 100 TAO) is materially larger in a 2,000-3,000 TAO pool than in a 20,000 TAO pool, and subnet pools specifically produce larger price impact when pools are smaller and/or orders are larger relative to the pool.

Second, the bot must **hard-exclude small liquidity pools**: **never buy any subnet with < 3,000 TAO in the pool** (liquidity / `tao_in`). This addresses both practical execution risk (slippage/price impact) and the explicit requirement to avoid thin markets.

The implementation should reuse proven operational patterns from the existing codebase (FastAPI scheduler loop, SQLite ledger, Telegram control, and watchdog-style self-healing) while replacing the now-unusable FlameWire dependency with Taostats Pro + Taostats-hosted RPC, and leaving an integration slot for TAOFlute as an optional additional provider.

### Existing Architectural Patterns to Reuse

- **Backend runtime:** FastAPI + APScheduler
- **Execution layer:** swap quoting/execution via Bittensor SDK + wallet, with a configurable RPC endpoint and fallback
- **Persistence:** SQLite with WAL mode for durability
- **Operations:** health endpoint plus bash watchdog restarting failed services

---

## Data and Integration Points

### On-Chain Primitives to Model

Subnet trading is mediated by **subnet pools** that contain two reserves (`alpha_in` and `tao_in`) and follow a constant-product invariant conceptually similar to Uniswap's `x * y = k`.

Because the pool is an AMM, **execution quality is dominated by pool depth**:

- Larger orders increase price impact.
- Smaller pools increase price impact.

This justifies:

- The **minimum liquidity filter** (>= 3,000 TAO).
- Slippage-aware sizing and hard slippage caps at execution time.

The existing executor already estimates slippage and blocks trades above a configured maximum.

### Market Data: Taostats Pro (API)

Taostats positions its API as a primary way to access Bittensor ecosystem data and requires an API key obtained via their dashboard.

For this strategy, the relevant Taostats endpoints are:

| Endpoint | Purpose | URL |
|----------|---------|-----|
| **Pool history** | `tao_in`, `alpha_in`, price series, derived candles | `GET /api/dtao/pool/history/v1` |
| **TAO flow** | Net staking flow metrics (normalise by pool depth) | `GET /api/dtao/tao_flow/v1` |
| **TradingView UDF history** | OHLC candles at 1h/4h without building from raw reserves | `GET /api/dtao/tradingview/udf/history` |
| **Coldkey distribution** | Concentration/Gini to exclude whale-dominated subnets | `GET /api/subnet/distribution/coldkey/v1` |

All endpoints are under `https://api.taostats.io`.

Taostats documentation defines **flow** as TAO moving in/out "through staking actions" and explicitly notes flow is not emission/root proportion/registration. Flow is also used in emission logic and is smoothed with an EMA in their emission model.

### Chain Connectivity: Replacing FlameWire with Taostats-Hosted RPC + Official Fallbacks

The current bot uses a FlameWire RPC client (HTTP JSON-RPC + optional WS subscriptions) and a config-driven endpoint template. This dependency is no longer viable.

Taostats offers **hosted RPC connectivity** with a WebSocket endpoint (Finney lite):

```
wss://api.taostats.io/api/v1/rpc/ws/finney_lite
```

In addition, Bittensor documentation lists official network endpoints including "mainnet", "mainnet lite", and "archive" variants.

**Spec requirement:** implement an RPC endpoint pool:

| Priority | Endpoint | Notes |
|----------|----------|-------|
| Primary | `wss://api.taostats.io/api/v1/rpc/ws/finney_lite` | Taostats hosted lite WS |
| Secondary | `wss://entrypoint-finney.opentensor.ai:443` | Official mainnet entrypoint |
| Tertiary | `wss://lite.chain.opentensor.ai:443` | Official lite node |
| Quaternary | `wss://archive.chain.opentensor.ai:443` | Official archive (if needed) |
| Optional | TAOFlute WS endpoint (if available) | Configured but not hard-coded |

### Units and Signing

Bittensor denominates balances in **RAO** (1e-9 TAO): **1 TAO = 1,000,000,000 RAO**.

The existing executor code already uses `RAO_PER_TAO = 1_000_000_000` and models TAO<->RAO conversion accordingly.

Because trading requires stake/unstake operations, coldkey security is a first-class design constraint. Bittensor documentation recommends using **staking proxies** to avoid exposing a high-value coldkey in an online environment; a staking proxy with delay can limit damage if compromised.

---

## Strategy Specification: Flow-Momentum Scoring, Filters, and Portfolio Construction

This section translates the "flow momentum" strategy into explicit, implementable rules. Where specific values are given, those values are treated as defaults and made configurable.

### Universe and Scanning Cadence

- **Universe:** all active subnets with available pool data, excluding root (netuid 0). Root is treated differently and typically priced at 1 in ecosystem dashboards; trading focus is alpha subnets.
- **Cadence:** rebalance every **30 minutes**, 24/7 (configurable).
- **Target breadth:** **13-20 concurrent positions** (configurable).
- **No minimum hold period:** rotation is allowed immediately.

### Hard Entry Filters

Any failure excludes a subnet regardless of score. All thresholds are configurable defaults.

| # | Filter | Default | Rationale |
|---|--------|---------|-----------|
| 1 | Pool liquidity minimum | `tao_in >= 3000` | Hard rule - execution risk |
| 2 | Pool liquidity maximum | `tao_in <= 50000` | "Too mature" thesis (optional) |
| 3 | Alpha price cap | `price_tao <= 0.04` | Pre-breakout ceiling |
| 4 | Trend regime | Reject if both weekly AND monthly momentum are negative | Avoid downtrends |
| 5 | Monthly floor | Reject if monthly return < -5% | Avoid deep losers |
| 6 | Stagnation | Reject if monthly < +3% AND weekly < +3% | Avoid dead subnets |
| 7 | Accelerating selloff | Reject if daily < -5% AND weekly < -3% | Avoid falling knives |
| 8 | Trend filter | Price must be above 72h EMA (18x 4h candles) | Confirm uptrend |
| 9 | Parabolic filter | Reject if price > 1.5x (72h EMA) | Avoid overextension |
| 10 | RSI filter | Reject if RSI-14 > 75 | Avoid overbought |
| 11 | Concentration | Reject if Gini > 0.85 (from coldkey distribution) | Avoid whale-dominated |
| 12 | Pre-execution freshness | Skip if price moved > 5% since scoring snapshot | Stale data guard |

**Implementation note:** indicators (EMA/RSI) should come from the same candle source used for scoring (prefer TradingView UDF candles from Taostats).

### Scoring Model: 100 Points Total

```
Score = Momentum (40 pts) + Buy Pressure (60 pts, adjusted by flow quality multiplier)
```

#### Momentum: 40 Points

Compute on 4h candles unless otherwise specified.

| Component | Points | Description |
|-----------|--------|-------------|
| **Acceleration / slopeAccel** | 0-13 | Compare slope of last 6x4h candles vs prior 6x4h candles; reward increasing slope (price "speeding up") |
| **Price position vs 7-day highs** | 0-11 | Proximity to 7-day high (breakout condition) |
| **Trend strength** | 0-10 | Sustained direction in weekly + monthly returns (confirm trend) |
| **EMA freshness** | 0-6 | Time since cross above 7-day+2h EMA. Fresh crosses score higher; very old crosses score lower, with optional Bollinger confirmation ("highway filter") |

#### Buy Pressure: 60 Points

Core idea: use **normalised flow ratio** rather than raw buy counts.

| Component | Points | Description |
|-----------|--------|-------------|
| **Recent flow score** | 0-34 | Blend: 1h normalised net inflow ratio (60% weight) + last two 4h normalised net inflow ratios (40% weight) |
| **Flow acceleration** | 0-16 | Inflow rate increasing vs prior windows |
| **Wallet ratio** | 0-10 | Unique buyers vs unique sellers over the lookback |

**Normalised net inflow ratio** (the primary signal):

```
flow_ratio = net_tao_flow / pool_tao
```

- **Preferred source:** Taostats "TAO flow" endpoint to measure net staking flow (TAO in minus TAO out), since flow is defined as staking activity (not emission).
- Express as %, bps, or per-mille.

This directly addresses the requirement that **100 TAO net buying in a 2,000-3,000 TAO pool should score much higher than 100 TAO into a 20,000 TAO pool**.

**Fallback (degraded mode):** if TAO flow endpoint is unavailable, estimate flow pressure from AMM behaviour using price velocity + pool depth. Mark as "degraded mode" because pool reserves can move due to factors other than pure user flow.

#### Flow Quality Multipliers (Applied to Buy Pressure)

Multiply Buy Pressure by a scalar to penalise weak or suspicious flow:

| Condition | Multiplier | Rationale |
|-----------|------------|-----------|
| 1h and last 4h flow measures are NOT both positive | x0.5 | Inconsistent flow |
| Price up + pool TAO growing | x1.0 | Healthy organic growth |
| Price up + pool TAO flat | x0.75 | Ambiguous |
| Price up + pool TAO shrinking | x0.3 | Likely manipulation in thin liquidity |

This aligns with the principle that AMM moves in thin liquidity can be "manufactured" more easily.

### Portfolio Construction and Sizing

Default tiering (configurable):

| Tier | Score Range | Allocation |
|------|-------------|------------|
| **Conviction** | >= 75 | 10% |
| **Tier 1** | 45-74 | 8% |
| **Tier 2** | 35-44 | 5% |
| **Tier 3 (satellite)** | < 35 | 3% |

Hard caps and reserves:

- **Hard cap per subnet:** 10% max (even if the tier implies more).
- **Gas reserve:** keep **0.20 TAO** unallocated for fees and operational flexibility.

Position sizing must also be **slippage-aware**, scaling down order sizes when pool depth is close to the minimum threshold, given that price impact increases with larger order size and smaller pools.

---

## Execution, Rotation, and Risk Controls

### Execution Semantics: "Buy" and "Sell"

In Bittensor, the operational equivalent of "buy alpha" is **staking TAO into a subnet pool** (TAO -> alpha) and "sell alpha" is **unstaking back to TAO** (alpha -> TAO) through the subnet's AMM.

The existing executor implements this as swaps between `netuid=0` (TAO) and `netuid=subnet` (alpha) via a "Swap pallet" abstraction:

1. Quote first
2. Reject if estimated slippage > configured max
3. Submit the swap

### Rotation Rules (Score-Driven)

- **Normal rotation:** if a held position's score is **>= 5 points below** the worst member of the current "top-20" candidate set, rotate out (close) and replace with a higher-ranked candidate.
- **Conviction insertion:** if a candidate with score >= 70 appears and the portfolio is full, **evict the bottom 2** positions immediately to make room.
- **Top-up rule:** if a held position moves to a higher tier but capital is fully deployed, sell the lowest-score position to fund the top-up.

### Exit Rules

#### Hard Exits (Immediate)

| Rule | Trigger | Action |
|------|---------|--------|
| **Stop loss** | -20% from entry | Full exit |
| **Winner protection** | Position > 10% of portfolio AND drops 10% from peak | Full exit (trailing stop) |
| **Kill switch** | Portfolio down > 20% in a day | Halt all trading |

#### Soft Exits

| Rule | Trigger | Action |
|------|---------|--------|
| **EMA breakdown** | Price below 72h EMA for 6+ consecutive 4h candles (24h) | Exit |
| **Score rotation** | Underperforming by 5+ points vs top set AND replacement exists | Rotate out |

### Slippage, Price Impact, and Order Construction

The execution layer must enforce:

- **Max slippage percent** per order (e.g. 2-5%, configurable).
- **Max order size** as a function of pool depth (dynamic sizing).
- **Stale price abort:** if price moved > 5% since scoring, skip that execution.

---

## System Architecture and Full Stack

This architecture is designed to be small, resilient, and Pi-friendly, while making the data and execution parts independently replaceable.

### Proposed Components

#### Core Daemon (Python, asyncio)

- **Strategy loop** (every 30 min) + **fast exit watcher** (every 15-60s for hard exits), modelled after the existing EMA bot's separation of a main cycle and an exit watcher.
- **Data providers:**
  - Taostats REST client (pool history, tradingview candles, tao flow, coldkey distribution)
  - Optional TAOFlute provider adapter (only if an authenticated API/export is available; otherwise keep as "manual advisory input")
- **Scoring engine:**
  - Normalised flow measures as % of pool
  - Momentum indicators (EMA/RSI/Bollinger) from OHLC
  - Manipulation multipliers using pool TAO changes
- **Portfolio manager:**
  - Position sizing tiers + hard caps
  - Rotation logic
  - Exit logic
- **Execution engine:**
  - RPC endpoint pool + health checks
  - Quote -> slippage gate -> submit
  - Retry-on-connection-error with endpoint failover (existing executor already retries after reconnect)

#### Persistence + Audit

- SQLite ledger (WAL mode) for positions, fills, decisions, and metrics snapshots.
- CSV export for reporting.

#### Control Plane

- Minimal HTTP API (FastAPI) with:
  - `/health` - liveness check
  - `/status` - bot state summary
  - `/positions` - current holdings
  - `/decisions/recent` - latest scoring/rotation decisions
  - `/pause` / `/resume` - trading control
  - `/export` - data export
- Optional Telegram bot for alerts and control commands.

#### Self-Healing

- Run as a systemd service with `Restart=always` (preferred), OR
- Keep the existing watchdog approach (curl healthcheck + restart on failure).

### RPC Strategy: Endpoint Pool (Taostats-Hosted + Official)

Implement an `RpcEndpointPool` abstraction used by the executor:

1. Primary: Taostats hosted lite RPC WS
2. Fallbacks: official entrypoint + official lite/archive endpoints
3. Health-check each endpoint periodically; auto-failover on connection loss

This matches the existing executor's pattern of trying a preferred endpoint then falling back.

### Recommended Stack Choices (Biased for Raspberry Pi)

| Component | Choice | Notes |
|-----------|--------|-------|
| Language/runtime | Python 3.11+ with asyncio | Aligns with existing repo |
| Web framework | FastAPI + uvicorn | Already used |
| Scheduler | APScheduler | Already used |
| HTTP client | httpx | Async-native |
| Database | aiosqlite | Already used |
| Frontend | FastAPI-served HTML dashboard OR pre-built static bundle | No Node.js in production on Pi |

**Key management:** implement **staking proxy** support as a first-class deployment mode:

- "Cold" safe wallet stays offline.
- Pi holds a proxy wallet with restricted staking permissions and a delay, per Bittensor security guidance.

This is especially important because this bot runs unattended.

---

## Testing, Deployment, and Operational Checklist

### Testing Approach

Because TAO/alpha trading occurs through AMM pools with meaningful price impact and slippage, tests must validate *execution realism*, not just signal generation.

#### Unit Tests (Deterministic)

- Indicator computations (EMA/RSI/Bollinger)
- Score component mapping to points
- Liquidity filters (including >= 3,000 TAO hard gate)
- Gini computation (using the existing utils implementation)

#### Integration Tests

- Taostats API responses (mocked) for pool history, tradingview candles, tao flow
- RPC endpoint failover logic using a simulated "endpoint down" scenario

#### Paper Trading ("Dry Run") Mode

- Mirror the existing `EMA_DRY_RUN` approach
- Store hypothetical fills and compute slippage from quotes
- Validate strategy performance before risking real TAO

### Deployment Outline for the Raspberry Pi

1. Run the bot as a single **systemd service** with `Restart=always` and a short restart backoff.
2. Keep the `/health` endpoint and either:
   - Rely on systemd watchdog behaviour, or
   - Keep a lightweight watchdog similar to the existing `watchdog.sh` (curl healthcheck + restart).
3. Configure secrets via **environment variables**:
   - Taostats API key (Pro) and any Taostats RPC credential mechanism
   - Wallet paths and hotkey/proxy wallet identifiers
   - RPC endpoint list (Taostats hosted + official fallbacks + optional TAOFlute)

### Minimal Configuration Surface

```ini
# =============================================================================
# Data Sources
# =============================================================================
TAOSTATS_API_KEY=...
TAOSTATS_BASE_URL=https://api.taostats.io

# =============================================================================
# RPC Endpoint Pool (ordered by priority, comma-separated)
# =============================================================================
RPC_WS_ENDPOINTS=wss://api.taostats.io/api/v1/rpc/ws/finney_lite,wss://entrypoint-finney.opentensor.ai:443,wss://lite.chain.opentensor.ai:443

# =============================================================================
# Strategy Cadence
# =============================================================================
REBALANCE_INTERVAL_MIN=30
EXIT_WATCH_INTERVAL_SEC=30

# =============================================================================
# Hard Entry Filters
# =============================================================================
MIN_POOL_TAO=3000
MAX_POOL_TAO=50000
MAX_ALPHA_PRICE_TAO=0.04
MAX_RSI_14=75
MAX_GINI=0.85

# =============================================================================
# Risk Management
# =============================================================================
MAX_SLIPPAGE_PCT=5.0
DAILY_KILL_SWITCH_DRAWDOWN_PCT=20.0
STOP_LOSS_PCT=20.0

# =============================================================================
# Portfolio Construction
# =============================================================================
MIN_POSITIONS=13
MAX_POSITIONS=20
GAS_RESERVE_TAO=0.20
MAX_POSITION_PCT=0.10
```

### Operational Security Requirements

- Prefer a **staking proxy** + delay configuration so routine stake/unstake does not require decrypting a high-value coldkey on an always-on Pi.
- Treat API keys and wallet material as secrets:
  - Never committed to version control
  - Stored in root-owned files with restrictive permissions (e.g. `chmod 600`)
  - Rotated periodically

---

## Summary

This spec provides a full, implementable design that:

1. **Reuses** proven patterns from the existing SubnetTrader runtime (FastAPI, APScheduler, SQLite, Telegram, watchdog).
2. **Replaces** the defunct FlameWire dependency with Taostats-hosted RPC + official Bittensor fallbacks.
3. **Grounds "flow"** in Taostats' documented notion of staking flow (not emission or registration).
4. **Enforces** the critical liquidity-normalised inflow requirement (`flow_ratio = net_tao_flow / pool_tao`).
5. **Hard-gates** on the >= 3,000 TAO pool minimum.
6. **Prioritises security** via staking proxy support for unattended Pi operation.
