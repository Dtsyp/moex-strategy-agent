"""Поддерживаемые стратегии long/cash: параметры, описание и дневные сигналы."""

from dataclasses import dataclass
from datetime import date

from .universe import STOCKS, name

MA_NAMES = {"sma": "простой", "ema": "экспоненциальной"}
MA_NOMINATIVE = {"sma": "простая", "ema": "экспоненциальная"}


@dataclass(frozen=True)
class Param:
    label: str
    default: int
    low: int
    high: int


@dataclass(frozen=True)
class Strategy:
    title: str
    idea: str
    params: dict
    example: str


STRATEGIES = {
    "price_ma": Strategy(
        title="Цена выше скользящей средней",
        idea="Скользящая средняя - средняя цена закрытия за последние N торговых дней. "
             "Когда цена выше средней, акция в восходящем движении: держим её. "
             "Когда цена опускается ниже, выходим в деньги.",
        params={"window": Param("Окно средней, дней", 20, 2, 250)},
        example="Держи Сбербанк, пока цена выше 50-дневной средней, иначе в деньги. С 2023 по 2024 год.",
    ),
    "ma_cross": Strategy(
        title="Пересечение двух средних",
        idea="Быстрая средняя (короткое окно) реагирует на изменения раньше медленной. "
             "Пока быстрая выше медленной, держим акцию, иначе деньги. "
             "Классический вариант - 50 и 200 дней («золотой крест»).",
        params={"fast": Param("Быстрая средняя, дней", 20, 2, 100),
                "slow": Param("Медленная средняя, дней", 50, 5, 250)},
        example="Покупай Лукойл, когда 20-дневная средняя пересекает 50-дневную снизу вверх, продавай при обратном пересечении. 2022-2024.",
    ),
    "rsi": Strategy(
        title="RSI: перепроданность и перекупленность",
        idea="RSI - индекс относительной силы от 0 до 100. Ниже 30 акция считается перепроданной "
             "после сильного падения, выше 70 - перекупленной. Покупаем на перепроданности "
             "и продаём на перекупленности.",
        params={"period": Param("Период RSI, дней", 14, 2, 50),
                "buy_below": Param("Покупать, когда RSI ниже", 30, 5, 50),
                "sell_above": Param("Продавать, когда RSI выше", 70, 50, 95)},
        example="Газпром: покупать, когда RSI(14) ниже 30, продавать, когда выше 70. За 2024 год.",
    ),
    "breakout": Strategy(
        title="Пробой максимума",
        idea="Покупаем, когда цена закрытия обновляет максимум за последние N дней, "
             "и продаём, когда опускается ниже минимума за M дней (каналы Дончиана).",
        params={"entry": Param("Вход: максимум за дней", 20, 5, 250),
                "exit": Param("Выход: минимум за дней", 10, 2, 250)},
        example="Норникель: входить на пробое 20-дневного максимума, выходить ниже 10-дневного минимума, 2021-2024.",
    ),
}


def defaults(kind):
    params = {key: spec.default for key, spec in STRATEGIES[kind].params.items()}
    if kind in ("price_ma", "ma_cross"):
        params["ma"] = "sma"
    return params


def validate_rule(rule):
    """Проверить правило и вернуть нормализованную копию. Ошибки - понятным текстом."""
    ticker = rule.get("ticker")
    if ticker not in STOCKS:
        raise ValueError(f"Акция {ticker} не поддерживается. Доступны: {', '.join(STOCKS)}.")
    kind = rule.get("strategy")
    if kind not in STRATEGIES:
        raise ValueError(f"Неизвестная стратегия {kind}.")
    try:
        start, end = date.fromisoformat(rule["start"]), date.fromisoformat(rule["end"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Период задаётся датами в формате ГГГГ-ММ-ДД.") from exc
    if start >= end:
        raise ValueError("Начало периода должно быть раньше конца.")
    if (end - start).days < 20:
        raise ValueError("Слишком короткий период: нужно хотя бы несколько недель торгов.")
    params = {**defaults(kind), **(rule.get("params") or {})}
    for key, spec in STRATEGIES[kind].params.items():
        value = params[key]
        if type(value) is not int or not spec.low <= value <= spec.high:
            raise ValueError(f"{spec.label}: нужно целое число от {spec.low} до {spec.high}.")
    if params.get("ma", "sma") not in MA_NAMES:
        raise ValueError("Тип средней: sma (простая) или ema (экспоненциальная).")
    if kind == "ma_cross" and params["fast"] >= params["slow"]:
        raise ValueError("Быстрая средняя должна быть короче медленной.")
    if kind == "rsi" and params["buy_below"] >= params["sell_above"]:
        raise ValueError("Уровень покупки RSI должен быть ниже уровня продажи.")
    unknown = set(params) - set(defaults(kind))
    if unknown:
        raise ValueError(f"Лишние параметры: {', '.join(sorted(unknown))}.")
    return {"ticker": ticker, "start": start.isoformat(), "end": end.isoformat(),
            "strategy": kind, "params": params}


def describe(rule):
    """Правило одной фразой для карточки подтверждения."""
    p = rule["params"]
    stock = f"{name(rule['ticker'])} ({rule['ticker']})"
    if rule["strategy"] == "price_ma":
        text = (f"Держать {stock}, пока цена закрытия выше {p['window']}-дневной "
                f"{MA_NAMES[p['ma']]} средней. Иначе - деньги.")
    elif rule["strategy"] == "ma_cross":
        text = (f"Держать {stock}, пока {p['fast']}-дневная {MA_NOMINATIVE[p['ma']]} средняя "
                f"выше {p['slow']}-дневной. Иначе - деньги.")
    elif rule["strategy"] == "rsi":
        text = (f"Купить {stock}, когда RSI({p['period']}) опускается ниже {p['buy_below']}, "
                f"продать, когда поднимается выше {p['sell_above']}.")
    else:
        text = (f"Купить {stock} при закрытии выше максимума за {p['entry']} дней, "
                f"продать при закрытии ниже минимума за {p['exit']} дней.")
    return text


def warmup(rule):
    """Сколько сессий до начала периода нужно, чтобы индикатор был определён в первый день."""
    p = rule["params"]
    ma_factor = 3 if p.get("ma") == "ema" else 1
    return {
        "price_ma": lambda: p["window"] * ma_factor,
        "ma_cross": lambda: p["slow"] * ma_factor,
        "rsi": lambda: p["period"] * 3,
        "breakout": lambda: max(p["entry"], p["exit"]) + 1,
    }[rule["strategy"]]()


def sma(values, n):
    out, total = [None] * len(values), 0.0
    for i, value in enumerate(values):
        total += value
        if i >= n:
            total -= values[i - n]
        if i >= n - 1:
            out[i] = total / n
    return out


def ema(values, n):
    out = [None] * len(values)
    if len(values) < n:
        return out
    alpha = 2 / (n + 1)
    out[n - 1] = sum(values[:n]) / n
    for i in range(n, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def rsi(closes, n):
    """RSI по Уайлдеру."""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gain = sum(max(c, 0) for c in changes[:n]) / n
    loss = sum(max(-c, 0) for c in changes[:n]) / n
    for i in range(n, len(closes)):
        if i > n:
            change = changes[i - 1]
            gain = (gain * (n - 1) + max(change, 0)) / n
            loss = (loss * (n - 1) + max(-change, 0)) / n
        out[i] = 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)
    return out


def indicators(rule, bars):
    """Ряды индикаторов для графика и сигналов, по одному значению на свечу."""
    p = rule["params"]
    closes = [bar["close"] for bar in bars]
    average = ema if p.get("ma") == "ema" else sma
    if rule["strategy"] == "price_ma":
        return {f"{p['ma'].upper()}({p['window']})": average(closes, p["window"])}
    if rule["strategy"] == "ma_cross":
        return {f"{p['ma'].upper()}({p['fast']})": average(closes, p["fast"]),
                f"{p['ma'].upper()}({p['slow']})": average(closes, p["slow"])}
    if rule["strategy"] == "rsi":
        return {f"RSI({p['period']})": rsi(closes, p["period"])}
    highs, lows = [bar["high"] for bar in bars], [bar["low"] for bar in bars]
    upper = [None] * len(bars)
    lower = [None] * len(bars)
    for i in range(len(bars)):
        if i >= p["entry"]:
            upper[i] = max(highs[i - p["entry"]:i])
        if i >= p["exit"]:
            lower[i] = min(lows[i - p["exit"]:i])
    return {f"Максимум {p['entry']} дн.": upper, f"Минимум {p['exit']} дн.": lower}


def signals(rule, bars, first):
    """Решение после закрытия каждой сессии с first-1 по предпоследнюю: держать акцию или нет.

    Сделка по решению исполняется на открытии следующей сессии, поэтому решение
    после закрытия first-1 определяет позицию в первый день периода.
    """
    p = rule["params"]
    closes = [bar["close"] for bar in bars]
    series = list(indicators(rule, bars).values())
    decisions, holding = [], False
    for i in range(first - 1, len(bars) - 1):
        values = [line[i] for line in series]
        if any(value is None for value in values):
            raise ValueError("Не хватает истории для расчёта индикатора.")
        if rule["strategy"] == "price_ma":
            holding = closes[i] > values[0]
        elif rule["strategy"] == "ma_cross":
            holding = values[0] > values[1]
        elif rule["strategy"] == "rsi":
            if not holding and values[0] < p["buy_below"]:
                holding = True
            elif holding and values[0] > p["sell_above"]:
                holding = False
        else:
            if not holding and closes[i] > values[0]:
                holding = True
            elif holding and closes[i] < values[1]:
                holding = False
        decisions.append(holding)
    return decisions
