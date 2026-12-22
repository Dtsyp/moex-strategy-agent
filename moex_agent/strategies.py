"""Поддерживаемые стратегии long/cash: параметры, описание и дневные сигналы."""

from dataclasses import dataclass
from datetime import date

from .universe import STOCKS, name

MA_NAMES = {"sma": "простой", "ema": "экспоненциальной"}
MA_NOMINATIVE = {"sma": "простая", "ema": "экспоненциальная"}


def plural(n, one, few, many):
    """Слово в форме для числа n: 1 день, 2 дня, 5 дней, 21 день."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def count(n, one, few, many):
    return f"{n} {plural(n, one, few, many)}"


def days(n):
    return count(n, "день", "дня", "дней")


def sessions(n):
    return count(n, "торговый день", "торговых дня", "торговых дней")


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
             "Покупаем, когда цена закрытия поднимается выше средней, и продаём, "
             "когда опускается ниже.",
        params={"window": Param("Окно средней, дней", 20, 2, 250)},
        example="Держи Сбербанк, пока цена выше 50-дневной средней, а когда опустится ниже - продавай. "
                "С 2023 по 2024 год.",
    ),
    "ma_cross": Strategy(
        title="Пересечение двух средних",
        idea="Быстрая средняя (короткое окно) реагирует на изменения раньше медленной. "
             "Покупаем, когда быстрая поднимается выше медленной, и продаём, когда опускается ниже. "
             "Классический вариант - 50 и 200 дней («золотой крест»).",
        params={"fast": Param("Быстрая средняя, дней", 20, 2, 100),
                "slow": Param("Медленная средняя, дней", 50, 5, 250)},
        example="Покупай Лукойл, когда 20-дневная средняя пересекает 50-дневную снизу вверх, продавай при обратном пересечении. 2022-2024.",
    ),
    "rsi": Strategy(
        title="RSI: перепроданность",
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
        params={"entry": Param("Покупка: максимум за N дней", 20, 5, 250),
                "exit": Param("Продажа: минимум за N дней", 10, 2, 250)},
        example="Норникель: входить на пробое 20-дневного максимума, выходить ниже 10-дневного минимума, 2021-2024.",
    ),
    "buy_hold": Strategy(
        title="Купить и держать",
        idea="Покупаем на открытии первого дня периода и держим до конца. Продать раньше можно по "
             "тейк-профиту или стопу: они проверяются по цене закрытия, а не по внутридневному проколу.",
        params={},
        example="Лукойл: купить на открытии и держать, тейк-профит +10%, стоп -5% после 2 закрытий подряд, 2023-2024.",
    ),
}

# Необязательные выходы поверх любой стратегии. Уровни считаются от цены открытия дня покупки,
# срабатывание проверяется по закрытию, продажа - на открытии следующего дня.
EXITS = {
    "take_profit_pct": ("Тейк-профит, %", 0.1, 500.0),
    "stop_loss_pct": ("Стоп, %", 0.1, 90.0),
    "stop_price": ("Стоп по цене, ₽", 0.01, 1_000_000.0),
    "confirm": ("Закрытий для стопа", 1, 10),
}
STOP_KEYS = ("stop_loss_pct", "stop_price")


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
    normalized = {"ticker": ticker, "start": start.isoformat(), "end": end.isoformat(),
                  "strategy": kind, "params": params}
    exits = validate_exits(rule.get("exits") or {})
    if exits:
        normalized["exits"] = exits
    return normalized


def validate_exits(exits):
    unknown = set(exits) - set(EXITS)
    if unknown:
        raise ValueError(f"Лишние условия выхода: {', '.join(sorted(unknown))}.")
    exits = {key: value for key, value in exits.items() if value is not None}
    out = {}
    for key, (label, low, high) in EXITS.items():
        if key not in exits:
            continue
        value = exits[key]
        if key == "confirm":
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{label}: целое число от {low} до {high}.")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{label}: число от {low:g} до {high:g}.")
            value = float(value)
        out[key] = value
    has_stop = any(key in out for key in STOP_KEYS)
    if "confirm" in out and not has_stop:
        del out["confirm"]
    if has_stop:
        out.setdefault("confirm", 1)
    return out


def describe(rule):
    """Правило одной фразой для карточки подтверждения."""
    p = rule["params"]
    stock = f"{name(rule['ticker'])} ({rule['ticker']})"
    if rule["strategy"] == "price_ma":
        text = (f"Покупать {stock}, когда цена закрытия поднимается выше {p['window']}-дневной "
                f"{MA_NAMES[p['ma']]} средней, и продавать при равенстве или снижении ниже неё.")
    elif rule["strategy"] == "ma_cross":
        text = (f"Покупать {stock}, когда {p['fast']}-дневная {MA_NOMINATIVE[p['ma']]} средняя поднимается "
                f"выше {p['slow']}-дневной, и продавать при равенстве или снижении ниже неё.")
    elif rule["strategy"] == "rsi":
        text = (f"Покупать {stock}, когда RSI({p['period']}) опускается ниже {p['buy_below']}, "
                f"и продавать, когда поднимается выше {p['sell_above']}.")
    elif rule["strategy"] == "breakout":
        text = (f"Покупать {stock}, когда цена закрытия поднимается выше максимума за {days(p['entry'])}, "
                f"и продавать, когда опускается ниже минимума за {days(p['exit'])}.")
    else:
        until = "" if rule.get("exits") else " до конца периода"
        text = f"Купить {stock} на открытии первого дня периода и держать{until}."
    return text + describe_exits(rule.get("exits") or {})


def number(value):
    return f"{value:g}".replace(".", ",")


def describe_exits(exits):
    parts = []
    if "take_profit_pct" in exits:
        parts.append(f"Тейк-профит: продать, если цена закрытия вырастет на "
                     f"{number(exits['take_profit_pct'])}% от цены покупки.")
    stops = []
    if "stop_loss_pct" in exits:
        stops.append(f"упадёт на {number(exits['stop_loss_pct'])}% от цены покупки")
    if "stop_price" in exits:
        stops.append(f"опустится до {number(exits['stop_price'])} руб. или ниже")
    if stops:
        n = exits["confirm"]
        when = "" if n == 1 else f" и продержится там {count(n, 'закрытие', 'закрытия', 'закрытий')} подряд"
        parts.append(f"Стоп: продать, если цена закрытия {' или '.join(stops)}{when}.")
    return (" " + " ".join(parts)) if parts else ""


def warmup(rule):
    """Сколько сессий до начала периода нужно, чтобы индикатор был определён в первый день."""
    p = rule["params"]
    ma_factor = 3 if p.get("ma") == "ema" else 1
    return {
        "price_ma": lambda: p["window"] * ma_factor,
        "ma_cross": lambda: p["slow"] * ma_factor,
        "rsi": lambda: p["period"] * 3,
        "breakout": lambda: max(p["entry"], p["exit"]) + 1,
        "buy_hold": lambda: 1,
    }[rule["strategy"]]()


def sma(values, n):
    # В CSV максимум шесть знаков после запятой. Суммирование в целых единицах
    # исключает ложное пересечение при равенстве средней и цены закрытия.
    units = [round(price * 1_000_000) for price in values]
    out, total = [None] * len(values), 0
    for i, value in enumerate(units):
        total += value
        if i >= n:
            total -= units[i - n]
        if i >= n - 1:
            out[i] = total / (n * 1_000_000)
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
    if rule["strategy"] == "buy_hold":
        return {}
    highs, lows = [bar["high"] for bar in bars], [bar["low"] for bar in bars]
    upper = [None] * len(bars)
    lower = [None] * len(bars)
    for i in range(len(bars)):
        if i >= p["entry"]:
            upper[i] = max(highs[i - p["entry"]:i])
        if i >= p["exit"]:
            lower[i] = min(lows[i - p["exit"]:i])
    return {f"Максимум {p['entry']} дн.": upper, f"Минимум {p['exit']} дн.": lower}


def base_signals(rule, bars, first):
    """Решения самого правила без тейк-профита и стопа."""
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
        elif rule["strategy"] == "breakout":
            if not holding and closes[i] > values[0]:
                holding = True
            elif holding and closes[i] < values[1]:
                holding = False
        else:
            holding = True
        decisions.append(holding)
    return decisions


def signal_details(rule, bars, first):
    """(решения, причины выходов по дате продажи).

    Решение после закрытия каждой сессии с first-1 по предпоследнюю: держать акцию или нет.
    Сделка исполняется на открытии следующей сессии. Тейк-профит и стоп сравнивают закрытие
    с ценой открытия дня покупки; стоп срабатывает после confirm закрытий подряд на уровне или ниже.
    После выхода по ним новая покупка - только когда сигнал правила сначала погаснет.
    """
    base = base_signals(rule, bars, first)
    exits = rule.get("exits") or {}
    if not exits:
        return base, {}
    take = exits.get("take_profit_pct")
    decisions, reasons = [], {}
    holding, blocked, entry, streak = False, False, None, 0
    for k, signal in enumerate(base):
        i = first - 1 + k
        close = bars[i]["close"]
        if holding:
            level = stop_level(exits, entry)
            streak = streak + 1 if level is not None and close <= level else 0
            reason = None
            if take is not None and close >= entry * (1 + take / 100):
                reason = "тейк-профит"
            elif level is not None and streak >= exits["confirm"]:
                reason = "стоп"
            if reason:
                holding, blocked = False, signal
                reasons[bars[i + 1]["date"]] = reason
            elif not signal:
                holding = False
        else:
            if blocked and not signal:
                blocked = False
            if signal and not blocked:
                holding, entry, streak = True, bars[i + 1]["open"], 0
        decisions.append(holding)
    return decisions, reasons


def stop_level(exits, entry):
    """Самый высокий из заданных уровней стопа: в процентах от входа или в рублях. None - стопа нет."""
    levels = []
    if "stop_loss_pct" in exits:
        levels.append(entry * (1 - exits["stop_loss_pct"] / 100))
    if "stop_price" in exits:
        levels.append(exits["stop_price"])
    return max(levels) if levels else None


def signals(rule, bars, first):
    return signal_details(rule, bars, first)[0]
