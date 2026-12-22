"""Факты отчёта: где стратегия теряла, где отставала от удержания, крупные движения цены."""

from statistics import stdev

from .strategies import count, number

MOVE_MIN_PCT = 3.0
MOVE_SIGMAS = 2.5
MOVES_LIMIT = 6
WHIPSAW_SESSIONS = 10


def lag_window(strategy, buy_hold, initial):
    """Отрезок, на котором отставание стратегии от удержания выросло сильнее всего."""
    lag = [(b["equity"] - s["equity"]) / initial * 100 for s, b in zip(strategy, buy_hold)]
    best, low_index = None, 0
    for i in range(1, len(lag)):
        if lag[i - 1] < lag[low_index]:
            low_index = i - 1
        growth = lag[i] - lag[low_index]
        if growth > 0 and (best is None or growth > best["growth_pp"]):
            best = {"kind": "lag", "start": strategy[low_index]["date"], "end": strategy[i]["date"],
                    "sessions": i - low_index, "growth_pp": growth,
                    "strategy_pct": (strategy[i]["equity"] / strategy[low_index]["equity"] - 1) * 100,
                    "buy_hold_pct": (buy_hold[i]["equity"] / buy_hold[low_index]["equity"] - 1) * 100}
    return best


def whipsaw(trades, equity):
    """Короткие убыточные сделки: правило покупает и почти сразу продаёт с убытком."""
    session = {point["date"]: i for i, point in enumerate(equity)}
    short = [t for t in trades if t["exit_date"] and t["return_pct"] < 0
             and session[t["exit_date"]] - session[t["entry_date"]] <= WHIPSAW_SESSIONS]
    if len(short) < 3:
        return None
    return {"kind": "whipsaw", "count": len(short), "closed": sum(1 for t in trades if t["exit_date"]),
            "loss_pct": sum(t["return_pct"] for t in short), "sessions": WHIPSAW_SESSIONS}


def large_moves(bars, equity):
    """Самые сильные дневные движения цены закрытия и что в эти дни было со стратегией."""
    start = len(bars) - len(equity)
    changes = [(bars[i]["close"] / bars[i - 1]["close"] - 1) * 100 for i in range(start, len(bars))]
    threshold = max(MOVE_MIN_PCT, MOVE_SIGMAS * stdev(changes)) if len(changes) > 1 else MOVE_MIN_PCT
    moves = []
    for k, change in enumerate(changes):
        if abs(change) < threshold:
            continue
        before = equity[k - 1]["equity"] if k else None
        moves.append({"date": equity[k]["date"], "move_pct": change, "close": bars[start + k]["close"],
                      "in_market": equity[k]["in_market"],
                      "strategy_pct": (equity[k]["equity"] / before - 1) * 100 if before else None})
    moves.sort(key=lambda move: abs(move["move_pct"]), reverse=True)
    return moves[:MOVES_LIMIT], threshold


def build(rule, strategy, buy_hold, bars):
    """strategy и buy_hold - результаты engine.backtest с метриками в ключе metrics."""
    s, b = strategy["metrics"], buy_hold["metrics"]
    weak = []
    if s["max_drawdown_pct"] > 0:
        weak.append({"kind": "drawdown", "start": s["peak_date"], "end": s["trough_date"],
                     "recovery": s["recovery_date"], "depth_pct": s["max_drawdown_pct"]})
    if lag := lag_window(strategy["equity"], buy_hold["equity"], strategy["initial"]):
        weak.append(lag)
    if chop := whipsaw(strategy["trades"], strategy["equity"]):
        weak.append(chop)
    moves, threshold = large_moves(bars, strategy["equity"])
    extra = {}
    exits = rule.get("exits") or {}
    if exits:
        reasons = [t.get("reason") for t in strategy["trades"]]
        extra["exit_counts"] = {"stop": reasons.count("стоп"), "take_profit": reasons.count("тейк-профит"),
                                "signal": reasons.count("сигнал правила"), "open": reasons.count("открыта")}
        if "stop_price" in exits:
            above = sum(t["entry_price"] <= exits["stop_price"] for t in strategy["trades"])
            if above:
                total = len(strategy["trades"])
                extra["rule_warnings"] = [
                    f"Стоп по цене {number(exits['stop_price'])} руб. не ниже цены покупки в {above} из "
                    f"{count(total, 'сделки', 'сделок', 'сделок')}: такие сделки закрываются по стопу почти сразу. "
                    "Проверьте уровень стопа."]
    return {
        **extra,
        "rule": rule,
        "first_session": strategy["equity"][0]["date"],
        "last_session": strategy["equity"][-1]["date"],
        "sessions": len(strategy["equity"]),
        "strategy": s,
        "buy_hold": b,
        "difference_pp": s["return_pct"] - b["return_pct"],
        "weak_spots": weak,
        "moves": moves,
        "move_threshold_pct": threshold,
    }
