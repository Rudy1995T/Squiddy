# Subnet Trader

Flow-momentum trading daemon for Bittensor subnet alpha tokens.

## What Is Implemented

- Taostats REST client for pool history, candles, TAO flow, and coldkey distribution.
- Strategy engine with the liquidity gate, momentum scoring, flow-normalized buy pressure, and exit checks from `subnet_trader.md`.
- Portfolio manager for tiered sizing, rotation, conviction insertion support, and gas reserve handling.
- Paper-trading executor with AMM-style quote simulation and RPC endpoint failover tracking.
- SQLite ledger for positions, fills, decisions, and metrics snapshots.
- FastAPI control plane with `/health`, `/status`, `/positions`, `/paper/performance`, `/decisions/recent`, `/pause`, `/resume`, and `/export`.

## Quick Start

```bash
python -m venv .venv
. .venv/Scripts/activate
pip install -e .
copy .env.example .env
subnet-trader
```

The runtime defaults to `DRY_RUN=true` so it records hypothetical fills rather than sending live orders.

## Required Access

- Taostats Pro API key for market data.
- Public Bittensor RPC WebSocket endpoints for chain connectivity and failover.
- No trading wallet secrets are required while `DRY_RUN=true`.

## Paper Trading

Use `DRY_RUN=true` and check `GET /paper/performance` for equity, realized and unrealized PnL, win rate, drawdown, and recent simulated fills.

## Tests

```bash
python -m unittest discover -s tests -v
```
