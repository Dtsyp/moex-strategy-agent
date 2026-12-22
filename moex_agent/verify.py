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
        return close.rolling(n).mean()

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
    return [frame["high"].rolling(p["entry"]).max().shift(1), frame["low"].rolling(p["exit"]).min().shift(1)]


def reference_decisions(rule, frame, lines, first):
    """Решения из уже сверенных индикаторов. Для RSI и пробоя состояние восстанавливается
    через ffill: вход и выход в один день невозможны, потому что уровни входа выше уровней выхода."""
    p, close = rule["params"], frame["close"]
    window = slice(first - 1, len(frame) - 1)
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


def reference_backtest(frame, first, decisions, costs):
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
    money, trades = float(costs.cash), []
    for k, s in enumerate(starts):
        e = ends[k] if k < len(ends) else len(period)
        equity[s:e] = money * close[s:e] / buy[s]
        if e < len(period):
            exit_money = money * sell[e] / buy[s]
            trades.append(100 * (exit_money / money - 1))
            money = exit_money
            equity[e:] = money
        else:
            trades.append(100 * (equity[-1] / money - 1))
    return {"equity": equity, "starts": starts, "ends": ends, "trades": trades}


def reference_metrics(equity, in_market, initial):
    values = np.r_[initial, equity]
    peaks = np.maximum.accumulate(values)
    return {"return_pct": 100 * (values[-1] / initial - 1),
            "max_drawdown_pct": 100 * float(np.max(1 - values / peaks)),
            "exposure_pct": 100 * float(np.mean(in_market)),
            "final_equity": float(values[-1])}


def check_backtest(name, result, frame, first, decisions, costs):
    problems = []
    ref = reference_backtest(frame, first, decisions, costs)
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
    for key, value in reference_metrics(ref["equity"], decisions, result["initial"]).items():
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


def verify(rule, bars, first, decisions, strategy, buy_hold, facts, costs):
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

    engine_frame_lines = [pd.Series(line, dtype=float) for line in engine_lines]
    record("сигналы", [] if reference_decisions(rule, frame, engine_frame_lines, first) == decisions
           else ["решения не совпали с независимым пересчётом по тем же индикаторам"])
    record("без заглядывания в будущее", check_lookahead(rule, bars, first, decisions))
    record("бэктест стратегии", check_backtest("стратегия", strategy, frame, first, decisions, costs))
    record("бэктест удержания", check_backtest("удержание", buy_hold, frame, first, [True] * len(decisions), costs))

    fact_problems = []
    if facts["strategy"] != strategy["metrics"]:
        fact_problems.append("метрики стратегии в отчёте не те, что посчитаны")
    if facts["buy_hold"] != buy_hold["metrics"]:
        fact_problems.append("метрики удержания в отчёте не те, что посчитаны")
    if not _close(facts["difference_pp"], strategy["metrics"]["return_pct"] - buy_hold["metrics"]["return_pct"]):
        fact_problems.append("разница с удержанием посчитана неверно")
    record("факты отчёта", fact_problems)

    status = "passed" if all(c["ok"] for c in checks) else "failed"
    result = {"status": status, "checks": checks, "warnings": warnings}
    log.log(logging.INFO if status == "passed" else logging.ERROR, "verify %s %s: %s%s", rule["ticker"],
            rule["strategy"], status, "".join(f" | {c['name']}: {c['detail']}" for c in checks if not c["ok"]))
    return result
