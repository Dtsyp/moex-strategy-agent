"""Метрики кривой капитала. Проценты - в процентах, безрисковая ставка 0."""

from datetime import date
from math import sqrt
from statistics import mean, stdev

TRADING_DAYS = 252


def drawdown(equity, initial):
    """Максимальная просадка: глубина, даты пика, дна и восстановления."""
    peak, peak_date = initial, equity[0]["date"]
    depth = 0.0
    worst_peak = worst_peak_date = trough_date = None
    for point in equity:
        if point["equity"] > peak:
            peak, peak_date = point["equity"], point["date"]
        if 1 - point["equity"] / peak > depth:
            depth = 1 - point["equity"] / peak
            worst_peak, worst_peak_date, trough_date = peak, peak_date, point["date"]
    recovery = None
    if trough_date:
        recovery = next((p["date"] for p in equity
                         if p["date"] > trough_date and p["equity"] >= worst_peak), None)
    return {"max_drawdown_pct": 100 * depth, "peak_date": worst_peak_date,
            "trough_date": trough_date, "recovery_date": recovery}


def summarize(result):
    equity, initial = result["equity"], result["initial"]
    values = [initial] + [p["equity"] for p in equity]
    daily = [values[i] / values[i - 1] - 1 for i in range(1, len(values))]
    total = values[-1] / initial - 1
    years = (date.fromisoformat(equity[-1]["date"]) - date.fromisoformat(equity[0]["date"])).days / 365.25
    volatility = stdev(daily) * sqrt(TRADING_DAYS) if len(daily) > 1 else 0.0
    closed = [t for t in result["trades"] if t["exit_date"]]
    wins = [t for t in closed if t["return_pct"] > 0]
    return {
        "return_pct": 100 * total,
        "cagr_pct": 100 * ((1 + total) ** (1 / years) - 1) if years >= 0.5 and total > -1 else None,
        "volatility_pct": 100 * volatility,
        "sharpe": mean(daily) * TRADING_DAYS / volatility if volatility else None,
        **drawdown(equity, initial),
        "exposure_pct": 100 * sum(p["in_market"] for p in equity) / len(equity),
        "trades": len(result["trades"]),
        "win_rate_pct": 100 * len(wins) / len(closed) if closed else None,
        "best_trade_pct": max((t["return_pct"] for t in result["trades"]), default=None),
        "worst_trade_pct": min((t["return_pct"] for t in result["trades"]), default=None),
        "final_equity": values[-1],
        "dividend_income": result.get("dividend_income", 0.0),
    }
