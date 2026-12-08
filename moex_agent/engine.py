"""Дневной симулятор long/cash. Сигнал появляется после закрытия сессии."""

from collections import deque
from datetime import date
from decimal import Decimal, InvalidOperation
from math import isfinite


def _number(value, name):
    try:
        value = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f"Некорректное число в {name}") from error
    if not value.is_finite():
        raise ValueError(f"Неконечное число в {name}")
    return value


class _Portfolio:
    def __init__(self, cash, fee, slippage):
        self.cash = cash
        self.qty = Decimal(0)
        self.fee = fee
        self.slippage = slippage
        self.curve = [("initial", cash, self.qty, cash)]
        self.fills = []
        self.closed = 0

    def rebalance(self, hold, opening_price, signal_date, fill_date):
        if hold == (self.qty > 0):
            return
        if hold:
            side = "buy"
            price = opening_price * (1 + self.slippage)
            qty = self.cash / (price * (1 + self.fee))
            commission = qty * price * self.fee
            self.cash = Decimal(0)
            self.qty = qty
        else:
            side = "sell"
            price = opening_price * (1 - self.slippage)
            qty = self.qty
            commission = qty * price * self.fee
            self.cash = qty * price - commission
            self.qty = Decimal(0)
            self.closed += 1
        self.fills.append({
            "signal_date": signal_date, "fill_date": fill_date, "side": side,
            "price": float(price), "qty": float(qty), "commission": float(commission),
        })

    def mark(self, session, close):
        self.curve.append((session, self.cash, self.qty, self.cash + self.qty * close))

    def result(self):
        dates = [point[0] for point in self.curve]
        exact = [point[3] for point in self.curve]
        # Пик просадки выбираем по float, как reference._summarize, чтобы на
        # одинаковой кривой даты peak/trough совпадали между движками.
        values = [float(value) for value in exact]
        peaks = []
        high = values[0]
        for value in values:
            if value > high:
                high = value
            peaks.append(high)
        drawdowns = [0.0 if peak == 0 else 1 - value / peak for value, peak in zip(values, peaks)]
        trough = max(range(len(drawdowns)), key=drawdowns.__getitem__)
        peak = trough_date = recovery = None
        depth = drawdowns[trough]
        if depth:
            peak = values.index(peaks[trough], 0, trough + 1)
            trough_date = dates[trough]
            recovery = next((dates[i] for i in range(trough + 1, len(values))
                             if values[i] >= peaks[trough]), None)
        days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[1])).days
        growth = exact[-1] / exact[0]
        annual = None
        if days:
            projected = (growth ** (Decimal("365.25") / days) - 1) * 100
            if isfinite(float(projected)):
                annual = float(projected)
        return {
            "equity": [{"date": d, "cash": float(c), "qty": float(q), "equity": float(v)}
                       for d, c, q, v in self.curve],
            "fills": self.fills,
            "closed_trades": self.closed,
            "open_qty": float(self.qty),
            "return_pct": float((growth - 1) * 100),
            "max_drawdown_pct": float(depth * 100),
            "peak_date": dates[peak] if peak is not None else None,
            "trough_date": trough_date,
            "recovery_date": recovery,
            "annualized_return_pct": annual,
        }


def calculate(bars, rule, cash=100000.0, fee=0.0005, slippage=0.001):
    """Рассчитать обе кривые в рублях по отсортированным сессиям одной бумаги.

    Вход включает предысторию перед rule['from']. Там прогревается только SMA.
    Начальная точка измеряет капитал до первой покупки. Процентные результаты
    выражены в процентах, ставки fee и slippage на входе — в долях единицы.
    """
    cash = _number(cash, "cash")
    fee = _number(fee, "fee")
    slippage = _number(slippage, "slippage")
    if cash <= 0 or not (0 <= fee < 1 and 0 <= slippage < 1):
        raise ValueError("Проверьте начальный капитал, комиссию и проскальзывание")
    window = rule["window"]
    if type(window) is not int or window < 1:
        raise ValueError("Окно SMA должно быть положительным целым")
    start = date.fromisoformat(rule["from"])
    end = date.fromisoformat(rule["to"])
    if start > end:
        raise ValueError("Конец периода раньше начала")
    if rule.get("kind", "close_above_sma") != "close_above_sma" or rule.get("on_equal", "cash") != "cash":
        raise ValueError("Поддерживается только close_above_sma с выходом в деньги при равенстве")
    closes = deque(maxlen=window)
    strategy = _Portfolio(cash, fee, slippage)
    buy_hold = _Portfolio(cash, fee, slippage)
    signal_date = previous_session = None
    target = False
    for bar in bars:
        secid = bar.get("secid", bar.get("symbol"))
        if secid is not None and secid != rule["symbol"]:
            raise ValueError("Тикер входного ряда расходится с тикером правила")
        session = date.fromisoformat(bar["date"])
        if previous_session is not None and session <= previous_session:
            raise ValueError("Сессии должны быть уникальны и упорядочены по дате")
        previous_session = session
        if session > end:
            continue
        close = _number(bar["close"], "close")
        opening = _number(bar["open"], "open")
        if close <= 0 or opening <= 0:
            raise ValueError("Цены должны быть положительными")
        closes.append(close)
        if session < start:
            continue
        if len(closes) != window:
            raise ValueError("Не хватает торговых сессий для прогрева SMA")
        day = session.isoformat()
        buy_hold.rebalance(True, opening, None, day)
        strategy.rebalance(target, opening, signal_date, day)
        buy_hold.mark(day, close)
        strategy.mark(day, close)
        # Десятичное сравнение по исходной цене сохраняет равенство SMA.
        target = close * window > sum(closes)
        signal_date = day
    if signal_date is None:
        raise ValueError("В выбранном периоде нет торговых сессий")
    return {"strategy": strategy.result(), "buy_hold": buy_hold.result()}
