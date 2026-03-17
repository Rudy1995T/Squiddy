from __future__ import annotations

from collections import defaultdict
from typing import Any

from .models import Position


def summarize_paper_performance(
    *,
    initial_cash_tao: float,
    cash_tao: float,
    positions: dict[int, Position],
    fills: list[dict[str, Any]],
    metrics: list[dict[str, Any]],
) -> dict[str, Any]:
    current_equity_tao = cash_tao + sum(position.market_value_tao for position in positions.values())
    realized_pnl_tao, winning_sells, losing_sells = _realized_pnl_from_fills(fills)
    unrealized_pnl_tao = sum(position.market_value_tao - position.cost_basis_tao for position in positions.values())
    total_return_tao = current_equity_tao - initial_cash_tao
    total_return_pct = (total_return_tao / initial_cash_tao * 100.0) if initial_cash_tao > 0 else 0.0
    max_drawdown_pct = _max_drawdown_pct(metrics, initial_cash_tao)
    trade_count = len(fills)
    sell_count = sum(1 for fill in fills if fill.get("side") == "sell")
    win_rate_pct = (winning_sells / sell_count * 100.0) if sell_count > 0 else 0.0

    return {
        "dry_run": True,
        "initial_cash_tao": round(initial_cash_tao, 8),
        "cash_tao": round(cash_tao, 8),
        "current_equity_tao": round(current_equity_tao, 8),
        "total_return_tao": round(total_return_tao, 8),
        "total_return_pct": round(total_return_pct, 4),
        "realized_pnl_tao": round(realized_pnl_tao, 8),
        "unrealized_pnl_tao": round(unrealized_pnl_tao, 8),
        "winning_sells": winning_sells,
        "losing_sells": losing_sells,
        "sell_count": sell_count,
        "trade_count": trade_count,
        "open_positions": len(positions),
        "win_rate_pct": round(win_rate_pct, 4),
        "max_drawdown_pct": round(max_drawdown_pct, 4),
        "equity_peak_tao": round(_equity_peak(metrics, initial_cash_tao, current_equity_tao), 8),
        "recent_fills": fills[-10:],
    }


def _realized_pnl_from_fills(fills: list[dict[str, Any]]) -> tuple[float, int, int]:
    inventory: dict[int, dict[str, float]] = defaultdict(lambda: {"alpha": 0.0, "cost": 0.0})
    realized_pnl_tao = 0.0
    winning_sells = 0
    losing_sells = 0

    for fill in fills:
        netuid = int(fill["netuid"])
        side = str(fill["side"])
        amount_tao = float(fill["amount_tao"])
        amount_alpha = float(fill["amount_alpha"])
        position = inventory[netuid]

        if side == "buy":
            position["alpha"] += amount_alpha
            position["cost"] += amount_tao
            continue

        if side != "sell":
            continue

        alpha_before = position["alpha"]
        if alpha_before <= 0 or amount_alpha <= 0:
            continue
        average_cost = position["cost"] / alpha_before
        matched_alpha = min(amount_alpha, alpha_before)
        matched_cost = average_cost * matched_alpha
        pnl = amount_tao - matched_cost
        realized_pnl_tao += pnl
        if pnl > 0:
            winning_sells += 1
        elif pnl < 0:
            losing_sells += 1
        position["alpha"] = max(alpha_before - matched_alpha, 0.0)
        position["cost"] = max(position["cost"] - matched_cost, 0.0)

    return realized_pnl_tao, winning_sells, losing_sells


def _max_drawdown_pct(metrics: list[dict[str, Any]], initial_cash_tao: float) -> float:
    if not metrics:
        return 0.0
    peak = initial_cash_tao
    max_drawdown = 0.0
    for point in metrics:
        equity = float(point["total_equity_tao"])
        peak = max(peak, equity)
        if peak <= 0:
            continue
        drawdown = ((peak - equity) / peak) * 100.0
        max_drawdown = max(max_drawdown, drawdown)
    return max_drawdown


def _equity_peak(metrics: list[dict[str, Any]], initial_cash_tao: float, current_equity_tao: float) -> float:
    if not metrics:
        return max(initial_cash_tao, current_equity_tao)
    return max(max(float(point["total_equity_tao"]) for point in metrics), initial_cash_tao, current_equity_tao)
