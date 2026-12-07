"""Independent interval-based accounting for the checkpoint 2 verifier."""

from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import accumulate, groupby


def _number(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Некорректное числовое значение") from exc
    if not number.is_finite():
        raise ValueError("Ожидается конечное число")
    return number


def _summarize(equity, trades):
    balances = [row["equity"] for row in equity]
    peaks = list(accumulate(balances, max))
    drawdowns = [1 - value / peak for value, peak in zip(balances, peaks)]
    trough = drawdowns.index(max(drawdowns))
    peak_date = trough_date = recovery_date = None
    if drawdowns[trough]:
        peak = balances.index(peaks[trough], 0, trough + 1)
        peak_date = equity[peak]["date"]
        trough_date = equity[trough]["date"]
        recovery_date = next(
            (p["date"] for p in equity[trough + 1:] if p["equity"] >= peaks[trough]),
            None,
        )
    elapsed = (date.fromisoformat(equity[-1]["date"]) - date.fromisoformat(equity[1]["date"])).days
    growth = balances[-1] / balances[0]
    return {
        "equity": equity,
        "fills": trades,
        "closed_trades": sum(t["side"] == "sell" for t in trades),
        "open_qty": equity[-1]["qty"],
        "return_pct": (growth - 1) * 100,
        "max_drawdown_pct": drawdowns[trough] * 100,
        "peak_date": peak_date,
        "trough_date": trough_date,
        "recovery_date": recovery_date,
        "annualized_return_pct": (growth ** (365.25 / elapsed) - 1) * 100 if elapsed else None,
    }


def _intervals(rows, holdings, cash, fee, slip):
    """Value consecutive cash / stock intervals, settling each at its boundary."""
    equity = [{"date": "initial", "qty": 0.0, "cash": float(cash), "equity": float(cash)}]
    trades = []
    quantity = Decimal(0)
    for in_stock, group in groupby(enumerate(holdings), key=lambda indexed: indexed[1]):
        indices = [index for index, _ in group]
        start = indices[0]
        day, opening, _ = rows[start]
        if in_stock or quantity:
            price = opening * (1 + slip if in_stock else 1 - slip)
            traded = cash / (price * (1 + fee)) if in_stock else quantity
            turnover = traded * price
            commission = turnover * fee
            trades.append({
                "signal_date": rows[start - 1][0] if start else None,
                "fill_date": day,
                "side": "buy" if in_stock else "sell",
                "price": float(price),
                "qty": float(traded),
                "commission": float(commission),
            })
            cash = Decimal(0) if in_stock else turnover - commission
            quantity = traded if in_stock else Decimal(0)
        for i in indices:
            day, _, close = rows[i]
            equity.append({"date": day, "qty": float(quantity), "cash": float(cash),
                           "equity": float(cash + quantity * close)})
    return _summarize(equity, trades)


def calculate(bars, rule, cash=100000.0, fee=0.0005, slippage=0.001):
    """Calculate target holdings from raw closes, then price independent runs."""
    cash, fee, slippage = map(_number, (cash, fee, slippage))
    if cash <= 0 or not 0 <= fee < 1 or not 0 <= slippage < 1:
        raise ValueError("Недопустимые издержки или капитал")
    window = rule["window"]
    if type(window) is not int or window < 1:
        raise ValueError("Некорректное окно SMA")
    start_date, end_date = (date.fromisoformat(rule[key]).isoformat() for key in ("from", "to"))
    rows = []
    for bar in bars:
        day = date.fromisoformat(bar["date"]).isoformat()
        opening, closing = _number(bar["open"]), _number(bar["close"])
        if opening <= 0 or closing <= 0 or (rows and day <= rows[-1][0]):
            raise ValueError("Положительные цены и строго возрастающие даты обязательны")
        if bar.get("secid", bar.get("symbol", rule["symbol"])) != rule["symbol"]:
            raise ValueError("Бумага свечи не совпадает с правилом")
        rows.append((day, opening, closing))
    indices = [i for i, (day, _, _) in enumerate(rows) if start_date <= day <= end_date]
    if not indices or indices[0] < window - 1:
        raise ValueError("Нет свечей периода или предыстории для первого сигнала")

    # Each session's holding reflects the immediately preceding in-period close.
    holdings = [False]
    for i in indices[:-1]:
        closes = [bar[2] for bar in rows[i - window + 1:i + 1]]
        holdings.append(closes[-1] * window > sum(closes))
    period = [rows[i] for i in indices]
    return {
        "strategy": _intervals(period, holdings, cash, fee, slippage),
        "buy_hold": _intervals(period, [True] * len(period), cash, fee, slippage),
    }
