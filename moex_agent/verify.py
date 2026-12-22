"""Автоматическая проверка запуска: данные, индикаторы, сигналы, бэктест и метрики пересчитываются
независимо на pandas/numpy и сверяются с основным расчётом. Человек результат не проверяет:
если хоть одна проверка не прошла, отчёт не показывается.
"""

import logging

import numpy as np
import pandas as pd

from .strategies import indicators, signals

log = logging.getLogger(__name__)

TOLERANCE = 1e-9
JUMP_WARNING = 0.5
LOOKAHEAD_CUTS = (0.25, 0.5, 0.75)


def _close(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return a.shape == b.shape and bool(np.allclose(a, b, rtol=TOLERANCE, atol=TOLERANCE, equal_nan=True))


def _frame(bars):
    frame = pd.DataFrame(bars)
    frame["date"] = pd.to_datetime(frame["date"])
    return frame


def check_data(frame, first, start, end):
    problems, warnings = [], []
    if not frame["date"].is_monotonic_increasing or frame["date"].duplicated().any():
        problems.append("даты свечей не идут строго по возрастанию")
    prices = frame[["open", "high", "low", "close"]]
    if not np.isfinite(prices.to_numpy(dtype=float)).all() or (prices <= 0).any().any():
        problems.append("есть нулевые, отрицательные или пустые цены")
    if (frame["high"] < frame[["open", "close"]].max(axis=1)).any() \
            or (frame["low"] > frame[["open", "close"]].min(axis=1)).any():
        problems.append("максимум или минимум свечи не охватывает цены открытия и закрытия")
    if frame["date"].iloc[first] < pd.Timestamp(start) or frame["date"].iloc[-1] > pd.Timestamp(end) \
            or (first > 0 and frame["date"].iloc[first - 1] >= pd.Timestamp(start)):
        problems.append("сессии периода не совпадают с запрошенными датами")
    jumps = frame["close"].pct_change().abs()
    for i in jumps[jumps > JUMP_WARNING].index:
        warnings.append(f"{frame['date'][i].date()}: цена закрытия изменилась на {100 * jumps[i]:.0f}% за день")
    return problems, warnings


def _seeded(values, n, alpha, seed):
    """Экспоненциальное сглаживание, начатое со значения seed в позиции n-1 (так считают EMA и RSI)."""
    series = pd.Series(np.nan, index=values.index)
    if len(values) < n:
        return series
    series.iloc[n - 1] = seed
    series.iloc[n:] = values.iloc[n:]
    return series.iloc[n - 1:].ewm(alpha=alpha, adjust=False).mean().reindex(values.index)


def reference_indicators(rule, frame):
    p, close = rule["params"], frame["close"]

    def average(n):
        if p.get("ma") == "ema":
            return _seeded(close, n, 2 / (n + 1), close.iloc[:n].mean())
        # Восстанавливаем сумму в единицах точности свечи перед единственным делением.
        return (close.rolling(n).sum() * 1_000_000).round() / (n * 1_000_000)

    if rule["strategy"] == "price_ma":
        return [average(p["window"])]
    if rule["strategy"] == "ma_cross":
        return [average(p["fast"]), average(p["slow"])]
    if rule["strategy"] == "rsi":
        n = p["period"]
        change = close.diff().iloc[1:]
        gain, loss = [_seeded(part, n, 1 / n, part.iloc[:n].mean()).reindex(close.index)
                      for part in (change.clip(lower=0), (-change).clip(lower=0))]
        value = 100 - 100 / (1 + gain / loss)
        return [value.where(loss != 0, 100.0).where(gain.notna())]
    if rule["strategy"] == "buy_hold":
        return []
    return [frame["high"].rolling(p["entry"]).max().shift(1), frame["low"].rolling(p["exit"]).min().shift(1)]


def reference_decisions(rule, frame, lines, first):
    """Решения из уже сверенных индикаторов. Для RSI и пробоя состояние восстанавливается
    через ffill: вход и выход в один день невозможны, потому что уровни входа выше уровней выхода."""
    p, close = rule["params"], frame["close"]
    window = slice(first - 1, len(frame) - 1)
    if rule["strategy"] == "buy_hold":
        return [True] * (len(frame) - first)
    if rule["strategy"] == "price_ma":
        return (close > lines[0]).iloc[window].tolist()
    if rule["strategy"] == "ma_cross":
        return (lines[0] > lines[1]).iloc[window].tolist()
    if rule["strategy"] == "rsi":
        enter, leave = lines[0] < p["buy_below"], lines[0] > p["sell_above"]
    else:
        enter, leave = close > lines[0], close < lines[1]
    state = pd.Series(np.nan, index=frame.index[window])
    state[enter.iloc[window]] = 1.0
    state[leave.iloc[window]] = 0.0
    return state.ffill().fillna(0.0).astype(bool).tolist()


def reference_exits(rule, frame, first, base):
    """Тейк-профит и стоп поверх решений правила, сделка за сделкой: для каждой покупки ищется
    первый день, когда закрытие дошло до тейка, набралось confirm закрытий подряд у стопа
    или погас сигнал. Возвращает (решения, причины выходов по дате продажи)."""
    exits = rule.get("exits") or {}
    if not exits:
        return base, {}
    n = len(base)
    closes = frame["close"].to_numpy()[first - 1:first - 1 + n]
    opens = frame["open"].to_numpy()[first:first + n]
    dates = frame["date"].dt.strftime("%Y-%m-%d").to_numpy()[first:first + n]
    signal = np.asarray(base, dtype=bool)
    decisions, reasons = np.zeros(n, dtype=bool), {}
    k, blocked = 0, False
    while k < n:
        if blocked and not signal[k]:
            blocked = False
        if not signal[k] or blocked:
            k += 1
            continue
        entry = opens[k]
        later = closes[k + 1:]
        take = later >= entry * (1 + exits["take_profit_pct"] / 100) if "take_profit_pct" in exits \
            else np.zeros(len(later), dtype=bool)
        levels = [entry * (1 - exits["stop_loss_pct"] / 100)] if "stop_loss_pct" in exits else []
        levels += [exits["stop_price"]] if "stop_price" in exits else []
        if levels:
            below = pd.Series(later <= max(levels), dtype=float)
            stop = (below.rolling(exits["confirm"]).sum() == exits["confirm"]).to_numpy()
        else:
            stop = np.zeros(len(later), dtype=bool)
        off = ~signal[k + 1:]
        hits = np.flatnonzero(take | stop | off)
        if not len(hits):
            decisions[k:] = True
            break
        j = k + 1 + hits[0]
        decisions[k:j] = True
        if take[hits[0]] or stop[hits[0]]:
            reasons[dates[j]] = "тейк-профит" if take[hits[0]] else "стоп"
            blocked = bool(signal[j])
        k = j + 1
    return decisions.tolist(), reasons


def reference_backtest(frame, first, decisions, costs, events=()):
    """Капитал по закрытым формулам: каждая сделка умножает деньги на
    open_выход * (1 - slip) * (1 - fee) / (open_вход * (1 + slip) * (1 + fee))."""
    period = frame.iloc[first:].reset_index(drop=True)
    hold = np.asarray(decisions, dtype=bool)
    buy = period["open"].to_numpy() * (1 + costs.slippage) * (1 + costs.fee)
    sell = period["open"].to_numpy() * (1 - costs.slippage) * (1 - costs.fee)
    close = period["close"].to_numpy()
    starts = np.flatnonzero(hold & ~np.r_[False, hold[:-1]])
    ends = np.flatnonzero(~hold & np.r_[False, hold[:-1]])
    equity = np.full(len(period), float(costs.cash))
    # Вместо дневного реестра движка используем интервалы владения [вход, выход).
    dates = period["date"].dt.strftime("%Y-%m-%d").tolist()
    idx = {day: i for i, day in enumerate(dates)}
    amounts = np.zeros(len(period))
    quantities = np.zeros(len(period))
    money, trades = float(costs.cash), []
    for k, s in enumerate(starts):
        e = ends[k] if k < len(ends) else len(period)
        equity[s:e] = money * close[s:e] / buy[s]
        earned = 0.0
        for event in events:
            if s <= idx.get(event["last_buy"], -1) < e:
                i = idx[event["ex_date"]]
                quantities[i] = money / buy[s]
                amounts[i] = quantities[i] * event["rub_per_share"]
                earned += amounts[i]
        if e < len(period):
            exit_money = money * sell[e] / buy[s]
            trades.append(100 * ((exit_money + earned) / money - 1))
            money = exit_money
            equity[e:] = money
        else:
            trades.append(100 * ((equity[-1] + earned) / money - 1))
    indices = [idx[event["ex_date"]] for event in events]
    return {"equity": equity + amounts.cumsum(), "starts": starts, "ends": ends, "trades": trades,
            "amounts": amounts[indices], "quantities": quantities[indices]}


def reference_metrics(ref, in_market, initial, dates):
    equity = ref["equity"]
    values = np.r_[initial, equity]
    peaks = np.maximum.accumulate(values)
    daily = np.diff(values) / values[:-1]
    sigma = float(np.std(daily, ddof=1)) if len(daily) > 1 else 0.0
    years = (dates.iloc[-1] - dates.iloc[0]).days / 365.25
    closed = np.asarray(ref["trades"][:len(ref["ends"])])
    return {"return_pct": 100 * (values[-1] / initial - 1),
            "cagr_pct": 100 * ((values[-1] / initial) ** (1 / years) - 1) if years >= 0.5 else None,
            "volatility_pct": 100 * sigma * np.sqrt(252),
            "sharpe": np.mean(daily) * np.sqrt(252) / sigma if sigma else None,
            "win_rate_pct": 100 * np.mean(closed > 0) if len(closed) else None,
            "best_trade_pct": max(ref["trades"], default=None),
            "worst_trade_pct": min(ref["trades"], default=None),
            "max_drawdown_pct": 100 * float(np.max(1 - values / peaks)),
            "exposure_pct": 100 * float(np.mean(in_market)),
            "final_equity": float(values[-1])}


def check_backtest(name, result, frame, first, decisions, costs, events=()):
    problems = []
    ref = reference_backtest(frame, first, decisions, costs, events)
    accruals = result.get("accruals", [])
    if ([{k: row.get(k) for k in event} for event, row in zip(events, accruals)] != list(events)
            or not _close([a.get("amount") for a in accruals], ref["amounts"])
            or not _close([a.get("qty") for a in accruals], ref["quantities"])
            or not _close(result.get("dividend_income", 0), ref["amounts"].sum())
            or not _close(result["metrics"].get("dividend_income", 0), ref["amounts"].sum())):
        problems.append(f"{name}: дивиденды не совпали с расчётом по интервалам владения")
    equity = [p["equity"] for p in result["equity"]]
    if [p["date"] for p in result["equity"]] != frame["date"].iloc[first:].dt.strftime("%Y-%m-%d").tolist():
        problems.append(f"{name}: даты кривой капитала не совпадают с сессиями периода")
    if not _close(equity, ref["equity"]):
        diff = np.max(np.abs(np.asarray(equity) - ref["equity"])) if len(equity) == len(ref["equity"]) else None
        problems.append(f"{name}: капитал не совпал с независимым пересчётом (расхождение {diff})")
    if [p["in_market"] for p in result["equity"]] != list(map(bool, decisions)):
        problems.append(f"{name}: дни в позиции не совпадают с решениями правила")
    if any(v <= 0 for v in equity):
        problems.append(f"{name}: капитал стал неположительным")
    sides = [f["side"] for f in result["fills"]]
    if sides != ["buy", "sell"] * (len(sides) // 2) + ["buy"] * (len(sides) % 2):
        problems.append(f"{name}: покупки и продажи не чередуются")
    dates = frame["date"].iloc[first:].dt.strftime("%Y-%m-%d").to_numpy()
    expected = sorted([*dates[ref["starts"]], *dates[ref["ends"]]])
    if [f["date"] for f in result["fills"]] != expected:
        problems.append(f"{name}: даты сделок не совпадают с моментами смены решения")
    if not _close([t["return_pct"] for t in result["trades"]], ref["trades"]):
        problems.append(f"{name}: доходность сделок не совпала с независимым пересчётом")
    metrics = result["metrics"]
    for key, value in reference_metrics(ref, decisions, costs.cash, frame["date"].iloc[first:]).items():
        if not _close(metrics[key], value):
            problems.append(f"{name}: метрика {key} = {metrics[key]}, независимо {value}")
    if metrics["trades"] != len(ref["starts"]):
        problems.append(f"{name}: число сделок не совпало")
    return problems


def check_lookahead(rule, bars, first, decisions):
    """Решения до дня cut не должны меняться, если все цены начиная с cut резко поднять или опустить:
    правило, подсмотревшее хотя бы одну будущую свечу, почти наверняка перевернёт решение."""
    problems = []
    for share in LOOKAHEAD_CUTS:
        cut = first + max(1, int(share * (len(bars) - first)))
        if cut >= len(bars) - 1:
            continue
        known = cut - first + 1
        for factor in (3.0, 1 / 3):
            future = [{**bar, **{k: bar[k] * factor for k in ("open", "high", "low", "close")}}
                      for bar in bars[cut:]]
            if signals(rule, bars[:cut] + future, first)[:known] != decisions[:known]:
                problems.append(f"решения до {bars[cut]['date']} зависят от более поздних цен")
                break
    return problems


def verify(rule, bars, first, decisions, strategy, buy_hold, facts, costs, events=None):
    """bars - свечи вместе с разгонными, first - индекс первой сессии периода."""
    checks, warnings = [], []

    def record(name, problems):
        checks.append({"name": name, "ok": not problems, "detail": "; ".join(problems)})

    frame = _frame(bars)
    data_problems, warnings = check_data(frame, first, rule["start"], rule["end"])
    record("данные Мосбиржи", data_problems)

    lines = reference_indicators(rule, frame)
    engine_lines = list(indicators(rule, bars).values())
    period = slice(first - 1, len(bars))
    record("индикаторы", [] if all(_close(np.array(a[period], dtype=float), b.iloc[period])
                                   for a, b in zip(engine_lines, lines))
           else ["индикатор не совпал с независимым пересчётом на pandas"])

    base = reference_decisions(rule, frame, lines, first)
    expected, expected_reasons = reference_exits(rule, frame, first, base)
    signal_problems = [] if expected == decisions else ["решения не совпали с независимым пересчётом по индикаторам pandas"]
    reasons = {t["exit_date"]: t.get("reason") for t in strategy["trades"] if t.get("reason") in ("тейк-профит", "стоп")}
    if reasons != expected_reasons:
        signal_problems.append("причины выходов (тейк-профит, стоп) не совпали с независимым пересчётом")
    record("сигналы и выходы", signal_problems)
    record("без заглядывания в будущее", check_lookahead(rule, bars, first, decisions))
    record("бэктест стратегии", check_backtest("стратегия", strategy, frame, first, decisions, costs, events or ()))
    record("бэктест удержания", check_backtest("удержание", buy_hold, frame, first, [True] * len(decisions), costs, events or ()))

    fact_problems = []
    if facts.get("dividends", False) != (events is not None):
        fact_problems.append("режим дивидендов не соответствует расчёту")
    if facts["strategy"] != strategy["metrics"]:
        fact_problems.append("метрики стратегии в отчёте не те, что посчитаны")
    if facts["buy_hold"] != buy_hold["metrics"]:
        fact_problems.append("метрики удержания в отчёте не те, что посчитаны")
    if not _close(facts["difference_pp"], strategy["metrics"]["return_pct"] - buy_hold["metrics"]["return_pct"]):
        fact_problems.append("разница с удержанием посчитана неверно")
    if "exit_counts" in facts:
        counted, got = list(expected_reasons.values()), facts["exit_counts"]
        if (got["stop"], got["take_profit"]) != (counted.count("стоп"), counted.count("тейк-профит")):
            fact_problems.append("число выходов по стопу и тейк-профиту в отчёте не совпало с пересчётом")
        if sum(got.values()) != len(strategy["trades"]) or got["open"] > 1:
            fact_problems.append("причины выхода в отчёте не сходятся с числом сделок")
        if rule["strategy"] == "buy_hold" and got["signal"]:
            fact_problems.append("у правила «купить и держать» нет выходов по сигналу")
    record("факты отчёта", fact_problems)

    status = "passed" if all(c["ok"] for c in checks) else "failed"
    result = {"status": status, "checks": checks, "warnings": warnings}
    log.log(logging.INFO if status == "passed" else logging.ERROR, "verify %s %s: %s%s", rule["ticker"],
            rule["strategy"], status, "".join(f" | {c['name']}: {c['detail']}" for c in checks if not c["ok"]))
    return result
