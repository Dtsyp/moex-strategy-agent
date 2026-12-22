"""Дневной бэктест long/cash: решение после закрытия, сделка на открытии следующей сессии."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Costs:
    cash: float = 100_000.0
    fee: float = 0.0005
    slippage: float = 0.001


def backtest(bars, first, decisions, costs=Costs()):
    """Прогнать решения по свечам bars[first:].

    decisions[k] - держать ли акцию после закрытия свечи first-1+k.
    """
    if len(decisions) != len(bars) - first:
        raise ValueError("Число решений не совпадает с числом сессий периода.")
    cash, qty = costs.cash, 0.0
    equity, fills, trades = [], [], []
    entry = None
    for bar, hold in zip(bars[first:], decisions):
        if hold and qty == 0:
            price = bar["open"] * (1 + costs.slippage)
            qty = cash / (price * (1 + costs.fee))
            fee = qty * price * costs.fee
            fills.append({"date": bar["date"], "side": "buy", "price": price, "qty": qty, "fee": fee})
            entry = {"entry_date": bar["date"], "entry_price": price, "cost": cash}
            cash = 0.0
        elif not hold and qty > 0:
            price = bar["open"] * (1 - costs.slippage)
            fee = qty * price * costs.fee
            cash = qty * price - fee
            fills.append({"date": bar["date"], "side": "sell", "price": price, "qty": qty, "fee": fee})
            trades.append({**entry, "exit_date": bar["date"], "exit_price": price,
                           "return_pct": 100 * (cash / entry["cost"] - 1)})
            qty, entry = 0.0, None
        equity.append({"date": bar["date"], "equity": cash + qty * bar["close"], "in_market": qty > 0})
    if entry is not None:
        last = equity[-1]
        trades.append({**entry, "exit_date": None, "exit_price": None,
                       "return_pct": 100 * (last["equity"] / entry["cost"] - 1)})
    return {"equity": equity, "fills": fills, "trades": trades, "initial": costs.cash}
