from __future__ import annotations

import math
import statistics
from collections.abc import Sequence


def clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def pct_change(new_value: float, old_value: float) -> float:
    if old_value == 0:
        return 0.0
    return ((new_value - old_value) / old_value) * 100.0


def ema_series(values: Sequence[float], period: int) -> list[float]:
    if period <= 0:
        raise ValueError("period must be positive")
    if not values:
        raise ValueError("values must not be empty")
    multiplier = 2.0 / (period + 1)
    ema_values: list[float] = [float(values[0])]
    for value in values[1:]:
        ema_values.append((float(value) - ema_values[-1]) * multiplier + ema_values[-1])
    return ema_values


def ema(values: Sequence[float], period: int) -> float:
    return ema_series(values, period)[-1]


def rsi(values: Sequence[float], period: int = 14) -> float:
    if period <= 0:
        raise ValueError("period must be positive")
    if len(values) <= period:
        raise ValueError("not enough values to compute RSI")
    gains: list[float] = []
    losses: list[float] = []
    for previous, current in zip(values[:-1], values[1:]):
        delta = float(current) - float(previous)
        gains.append(max(delta, 0.0))
        losses.append(abs(min(delta, 0.0)))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = ((avg_gain * (period - 1)) + gain) / period
        avg_loss = ((avg_loss * (period - 1)) + loss) / period

    if avg_loss == 0:
        return 100.0
    relative_strength = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + relative_strength))


def bollinger(values: Sequence[float], period: int = 20, stddev: float = 2.0) -> tuple[float, float, float]:
    if len(values) < period:
        raise ValueError("not enough values to compute Bollinger bands")
    window = [float(value) for value in values[-period:]]
    middle = statistics.fmean(window)
    sigma = statistics.pstdev(window)
    upper = middle + (stddev * sigma)
    lower = middle - (stddev * sigma)
    return lower, middle, upper


def linear_regression_slope(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    xs = list(range(len(values)))
    ys = [float(value) for value in values]
    x_mean = statistics.fmean(xs)
    y_mean = statistics.fmean(ys)
    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    denominator = sum((x - x_mean) ** 2 for x in xs)
    if denominator == 0:
        return 0.0
    slope = numerator / denominator
    baseline = ys[0] if ys[0] != 0 else 1.0
    return slope / baseline


def candles_since_cross_above(prices: Sequence[float], ema_values: Sequence[float]) -> int | None:
    if len(prices) != len(ema_values):
        raise ValueError("price and EMA series must be the same length")
    for index in range(len(prices) - 1, 0, -1):
        current_above = prices[index] > ema_values[index]
        previous_above = prices[index - 1] > ema_values[index - 1]
        if current_above and not previous_above:
            return (len(prices) - 1) - index
    return None


def consecutive_below(prices: Sequence[float], ema_values: Sequence[float]) -> int:
    count = 0
    for price, ema_value in zip(reversed(prices), reversed(ema_values)):
        if price < ema_value:
            count += 1
            continue
        break
    return count


def gini_coefficient(values: Sequence[float]) -> float:
    data = [abs(float(value)) for value in values if float(value) >= 0]
    if not data:
        return 0.0
    data.sort()
    cumulative = 0.0
    weighted_sum = 0.0
    for index, value in enumerate(data, start=1):
        cumulative += value
        weighted_sum += index * value
    if cumulative == 0:
        return 0.0
    n = len(data)
    return ((2 * weighted_sum) / (n * cumulative)) - ((n + 1) / n)


def safe_mean(values: Sequence[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def scale_to_points(value: float, full_score_at: float, max_points: float) -> float:
    if full_score_at <= 0:
        raise ValueError("full_score_at must be positive")
    return clamp(value / full_score_at, 0.0, 1.0) * max_points


def normalize_basis_points(ratio: float) -> float:
    return ratio * 10_000.0


def log_safe(value: float) -> float:
    if value <= 0:
        return 0.0
    return math.log(value)