import copy
import random

import pytest

from moex_agent import engine, strategies, verify, workflow
from moex_agent.engine import Costs

RULES = [
    {"ticker": "SBER", "start": "2021-01-01", "end": "2024-12-31", "strategy": "price_ma",
     "params": {"window": 50, "ma": "sma"}},
    {"ticker": "LKOH", "start": "2021-01-01", "end": "2024-12-31", "strategy": "ma_cross",
     "params": {"fast": 10, "slow": 40, "ma": "ema"}},
    {"ticker": "GAZP", "start": "2021-01-01", "end": "2024-12-31", "strategy": "rsi",
     "params": {"period": 14, "buy_below": 30, "sell_above": 70}},
    {"ticker": "GMKN", "start": "2021-01-01", "end": "2024-12-31", "strategy": "breakout",
     "params": {"entry": 20, "exit": 10}},
    {"ticker": "LKOH", "start": "2021-01-01", "end": "2024-12-31", "strategy": "buy_hold", "params": {},
     "exits": {"take_profit_pct": 15, "stop_loss_pct": 8, "confirm": 2}},
    {"ticker": "SBER", "start": "2021-01-01", "end": "2024-12-31", "strategy": "price_ma",
     "params": {"window": 20, "ma": "sma"}, "exits": {"take_profit_pct": 5, "stop_loss_pct": 2}},
    {"ticker": "GAZP", "start": "2021-01-01", "end": "2024-12-31", "strategy": "rsi",
     "params": {"period": 14, "buy_below": 35, "sell_above": 65}, "exits": {"stop_price": 150, "confirm": 3}},
]


def run(rule, **kwargs):
    return workflow.run(rule, with_news=False, refresh=False, **kwargs)


def failed(result):
    return {c["name"] for c in result["verification"]["checks"] if not c["ok"]}


def recheck(result, **changes):
    """Повторить проверку на испорченных копиях результата."""
    bars, first = changes.pop("bars", None), changes.pop("first", None)
    args = {"strategy": result["strategy"], "buy_hold": result["buy_hold"], "facts": result["facts"],
            "costs": result["costs"], **changes}
    full = bars or workflow.load_bars(result["rule"]["ticker"], result["rule"]["start"], result["rule"]["end"],
                                      strategies.warmup(result["rule"]), False)[0]
    first = first if first is not None else len(full) - len(result["bars"])
    decisions = [p["in_market"] for p in result["strategy"]["equity"]]
    checks = verify.verify(result["rule"], full, first, decisions, args["strategy"], args["buy_hold"],
                           args["facts"], args["costs"])
    return {c["name"] for c in checks["checks"] if not c["ok"]}


@pytest.mark.parametrize("rule", RULES, ids=[r["strategy"] + ("+exits" if r.get("exits") else "") for r in RULES])
def test_correct_runs_pass(rule):
    result = run(rule)
    assert result["verification"]["status"] == "passed", result["verification"]


def random_rule(rnd):
    kind = rnd.choice(["price_ma", "ma_cross", "rsi", "breakout", "buy_hold"])
    fast = rnd.randint(2, 60)
    params = {"price_ma": {"window": rnd.randint(2, 150), "ma": rnd.choice(["sma", "ema"])},
              "ma_cross": {"fast": fast, "slow": rnd.randint(fast + 1, 200), "ma": rnd.choice(["sma", "ema"])},
              "rsi": {"period": rnd.randint(2, 30), "buy_below": rnd.randint(10, 45), "sell_above": rnd.randint(55, 90)},
              "breakout": {"entry": rnd.randint(5, 100), "exit": rnd.randint(2, 60)}, "buy_hold": {}}[kind]
    exits = {key: value for key, value, chance in (
        ("take_profit_pct", round(rnd.uniform(1, 40), 1), 0.5), ("stop_loss_pct", round(rnd.uniform(1, 20), 1), 0.5),
        ("confirm", rnd.randint(1, 4), 0.5)) if rnd.random() < chance}
    year = rnd.randint(2020, 2024)
    return {"ticker": rnd.choice(["SBER", "GAZP", "LKOH", "GMKN", "MGNT", "VTBR", "ROSN", "NVTK"]),
            "start": f"{year}-03-01", "end": f"{year + 2}-06-30", "strategy": kind, "params": params, "exits": exits}


def test_random_rules_pass_verification():
    """Случайные правила, выходы и издержки: основной расчёт и независимый пересчёт должны совпасть всегда."""
    rnd = random.Random(2026)
    for _ in range(60):
        rule = random_rule(rnd)
        costs = Costs(fee=rnd.choice([0, 0.0005, 0.003]), slippage=rnd.choice([0, 0.001, 0.01]))
        result = run(rule, costs=costs)
        assert result["verification"]["status"] == "passed", (rule, result["verification"])


def test_stop_above_entry_price_is_flagged():
    result = run({"ticker": "SBER", "start": "2023-01-01", "end": "2024-12-31", "strategy": "buy_hold",
                  "params": {}, "exits": {"stop_price": 250}})
    assert result["verification"]["status"] == "passed"
    assert result["strategy"]["trades"][0]["reason"] == "стоп"
    assert "не ниже цены покупки" in result["facts"]["rule_warnings"][0]


def test_corrupted_equity_is_caught():
    result = run(RULES[0])
    strategy = copy.deepcopy(result["strategy"])
    strategy["equity"][100]["equity"] *= 1.01
    assert "бэктест стратегии" in recheck(result, strategy=strategy)


def test_wrong_fee_is_caught():
    result = run(RULES[0])
    assert "бэктест стратегии" in recheck(result, costs=Costs(fee=0.001))


def test_flipped_report_difference_is_caught():
    result = run(RULES[2])
    facts = {**result["facts"], "difference_pp": -result["facts"]["difference_pp"]}
    assert "факты отчёта" in recheck(result, facts=facts)


def test_execution_on_signal_day_is_caught(monkeypatch):
    """Сделка по цене того же дня, в который принято решение, - заглядывание на одну сессию."""
    original = engine.backtest

    def same_day(bars, first, decisions, costs=Costs()):
        return original(bars, first - 1, decisions + [decisions[-1]], costs)

    monkeypatch.setattr(workflow, "backtest", same_day)
    assert {"бэктест стратегии", "бэктест удержания"} & failed(run(RULES[0]))


def test_lookahead_in_signals_is_caught(monkeypatch):
    original = strategies.signals

    def peeking(rule, bars, first):
        decisions = original(rule, bars, first)
        return decisions[1:] + [decisions[-1]]

    monkeypatch.setattr(workflow, "signal_details", lambda rule, bars, first: (peeking(rule, bars, first), {}))
    monkeypatch.setattr(verify, "signals", peeking)
    assert "без заглядывания в будущее" in failed(run(RULES[3]))


def test_indicator_bug_is_caught(monkeypatch):
    original = strategies.sma

    def biased(values, n):
        return [None if v is None else v * 1.001 for v in original(values, n)]

    monkeypatch.setattr(strategies, "sma", biased)
    assert "индикаторы" in failed(run(RULES[0]))


def test_signal_logic_bug_is_caught(monkeypatch):
    original = strategies.signals

    def inverted(rule, bars, first):
        return [not hold for hold in original(rule, bars, first)], {}

    monkeypatch.setattr(workflow, "signal_details", inverted)
    assert "сигналы и выходы" in failed(run(RULES[0]))


def test_stop_without_confirmation_is_caught(monkeypatch):
    """Ошибка «стоп по первому закрытию вместо трёх подряд» - решения и причины выходов разойдутся."""
    original = strategies.signal_details

    def hasty(rule, bars, first):
        return original({**rule, "exits": {**rule["exits"], "confirm": 1}}, bars, first)

    rule = RULES[6]
    full = workflow.load_bars(rule["ticker"], rule["start"], rule["end"], strategies.warmup(rule), False)[0]
    first = len(full) - len(run(rule)["bars"])
    assert hasty(strategies.validate_rule(rule), full, first) != original(strategies.validate_rule(rule), full, first)
    monkeypatch.setattr(workflow, "signal_details", hasty)
    assert "сигналы и выходы" in failed(run(rule))


def test_wrong_exit_reason_is_caught():
    result = run(RULES[4])
    strategy = copy.deepcopy(result["strategy"])
    trade = next(t for t in strategy["trades"] if t["reason"] in ("тейк-профит", "стоп"))
    trade["reason"] = "стоп" if trade["reason"] == "тейк-профит" else "тейк-профит"
    assert "сигналы и выходы" in recheck(result, strategy=strategy)


def test_broken_candles_are_caught():
    result = run(RULES[0])
    bars = workflow.load_bars("SBER", "2021-01-01", "2024-12-31", 50, False)[0]
    broken = copy.deepcopy(bars)
    broken[200]["high"] = broken[200]["close"] * 0.9
    assert "данные Мосбиржи" in recheck(result, bars=broken)


@pytest.mark.parametrize("key", ["sharpe", "cagr_pct", "volatility_pct", "win_rate_pct",
                                 "best_trade_pct", "worst_trade_pct"])
def test_corrupted_metric_fails_independent_check(key):
    result = run(RULES[0])
    strategy = copy.deepcopy(result["strategy"])
    strategy["metrics"][key] += 1
    assert "бэктест стратегии" in recheck(result, strategy=strategy)
