"""Дневной бэктест long/cash: решение после закрытия, сделка на открытии следующей сессии."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Costs:
    cash: float = 100_000.0
    fee: float = 0.0005
    slippage: float = 0.001


def backtest(bars, first, decisions, costs=Costs(), events=()):
    """Прогнать решения по свечам bars[first:].

    decisions[k] - держать ли акцию после закрытия свечи first-1+k.
    """
    if len(decisions) != len(bars) - first:
        raise ValueError("Число решений не совпадает с числом сессий периода.")
    cash, qty = costs.cash, 0.0
    equity, fills, trades = [], [], []
    # Доход по праву на дивиденд не попадает в торговый остаток даже после продажи.
    calendar = {e["ex_date"]: e for e in events}
    income, trade_income, accruals = 0.0, 0.0, []
    entry = None
    for bar, hold in zip(bars[first:], decisions):
        # На первом открытии без дивиденда право уже принадлежит вчерашнему владельцу.
        if event := calendar.get(bar["date"]):
            amount = qty * event["rub_per_share"]
            income += amount
            trade_income += amount
            accruals.append({**event, "qty": qty, "amount": amount})
        if hold and qty == 0:
            trade_income = 0.0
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
                           "return_pct": 100 * ((cash + trade_income) / entry["cost"] - 1)})
            qty, entry = 0.0, None
        equity.append({"date": bar["date"], "equity": cash + qty * bar["close"] + income, "in_market": qty > 0})
    if entry is not None:
        trades.append({**entry, "exit_date": None, "exit_price": None,
                       "return_pct": 100 * ((qty * bars[-1]["close"] + trade_income) / entry["cost"] - 1)})
    return {"accruals": accruals, "dividend_income": income, "equity": equity,
            "fills": fills, "trades": trades, "initial": costs.cash}
