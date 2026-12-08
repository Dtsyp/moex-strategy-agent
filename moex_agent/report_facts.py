"""Детерминированные факты отчёта: слабые места, крупные движения, сводка."""

from __future__ import annotations

from copy import deepcopy


DISCLAIMER = "Исторический результат. Не является инвестиционной рекомендацией."
NEWS_STATUS_CP2 = "search_disabled"


def _session_points(equity):
    return [point for point in equity if point["date"] != "initial"]


def _max_drawdown_window(leg):
    if not leg.get("peak_date") or not leg.get("trough_date") or leg.get("max_drawdown_pct", 0) <= 0:
        return None
    return {
        "kind": "max_drawdown",
        "start": leg["peak_date"],
        "end": leg["trough_date"],
        "recovery_date": leg.get("recovery_date"),
        "drawdown_pct": round(float(leg["max_drawdown_pct"]), 3),
    }


def _lag_series(strategy_equity, buy_hold_equity):
    strategy = _session_points(strategy_equity)
    buy_hold = _session_points(buy_hold_equity)
    if len(strategy) != len(buy_hold) or not strategy:
        raise ValueError("Кривые капитала должны совпадать по длине и датам.")
    start_s = strategy_equity[0]["equity"]
    start_b = buy_hold_equity[0]["equity"]
    if start_s <= 0 or start_b <= 0:
        raise ValueError("Начальный капитал должен быть положительным.")
    rows = []
    for left, right in zip(strategy, buy_hold):
        if left["date"] != right["date"]:
            raise ValueError("Даты кривых капитала расходятся.")
        strategy_ret = 100.0 * (left["equity"] / start_s - 1.0)
        buy_hold_ret = 100.0 * (right["equity"] / start_b - 1.0)
        rows.append({
            "date": left["date"],
            "strategy_return_pct": strategy_ret,
            "buy_hold_return_pct": buy_hold_ret,
            "lag_pp": buy_hold_ret - strategy_ret,
            "strategy_equity": left["equity"],
            "buy_hold_equity": right["equity"],
        })
    return rows


def _worst_lag_window(rows, min_sessions=3):
    if len(rows) < min_sessions:
        return None
    best = None
    for left in range(len(rows)):
        low = rows[left]["lag_pp"]
        for right in range(left + min_sessions - 1, len(rows)):
            high = rows[right]["lag_pp"]
            growth = high - low
            candidate = {
                "kind": "lag_vs_buy_hold",
                "start": rows[left]["date"],
                "end": rows[right]["date"],
                "sessions": right - left + 1,
                "lag_growth_pp": round(growth, 3),
                "lag_at_end_pp": round(high, 3),
            }
            if best is None or candidate["lag_growth_pp"] > best["lag_growth_pp"]:
                best = candidate
    if best is None or best["lag_growth_pp"] <= 0:
        return None
    return best


def _large_moves(bars, threshold_pct=3.0, limit=5):
    """Крупные дневные движения цены по закрытию. Новости пока не подставляются."""
    cleaned = []
    previous = None
    for bar in bars:
        close = float(bar["close"])
        day = bar["date"]
        if previous is not None and previous > 0:
            move = 100.0 * (close / previous - 1.0)
            if abs(move) >= threshold_pct:
                cleaned.append({
                    "date": day,
                    "move_pct": round(move, 3),
                    "close": close,
                    "news": [],
                })
        previous = close
    cleaned.sort(key=lambda item: abs(item["move_pct"]), reverse=True)
    return cleaned[:limit]


def build_report_facts(report, bars=None, *, move_threshold_pct=3.0):
    """Собрать факты, на которых строится текст объяснения и UI."""
    strategy = report["strategy"]
    buy_hold = report["buy_hold"]
    rows = _lag_series(strategy["equity"], buy_hold["equity"])
    weak = []
    drawdown = _max_drawdown_window(strategy)
    if drawdown is not None:
        weak.append(drawdown)
    lag = _worst_lag_window(rows)
    if lag is not None:
        weak.append(lag)
    lag_final = round(rows[-1]["lag_pp"], 3) if rows else 0.0
    large_moves = _large_moves(bars or [], threshold_pct=move_threshold_pct) if bars else []
    verification = deepcopy(report["verification"])
    rule = deepcopy(report["rule"])
    return {
        "version": "report-facts-v1",
        "rule": rule,
        "parse_mode": report.get("parse_mode"),
        "run_id": report.get("run_id"),
        "verification_status": verification.get("status"),
        "verification": verification,
        "summary": {
            "strategy_return_pct": round(float(strategy["return_pct"]), 3),
            "buy_hold_return_pct": round(float(buy_hold["return_pct"]), 3),
            "lag_vs_buy_hold_pp": lag_final,
            "strategy_max_drawdown_pct": round(float(strategy["max_drawdown_pct"]), 3),
            "buy_hold_max_drawdown_pct": round(float(buy_hold["max_drawdown_pct"]), 3),
            "closed_trades": int(strategy["closed_trades"]),
            "fills": len(strategy["fills"]),
            "sessions": len(rows),
        },
        "weak_spots": weak,
        "large_moves": large_moves,
        "news": {
            "status": NEWS_STATUS_CP2,
            "items": [],
            "note": "Поиск новостей в этой версии отключён. Крупные движения показаны без привязки к публикациям.",
        },
        "disclaimer": DISCLAIMER,
        "limits": list(report.get("limits") or []),
    }
