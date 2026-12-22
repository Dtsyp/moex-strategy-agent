import copy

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


@pytest.mark.parametrize("rule", RULES, ids=[r["strategy"] for r in RULES])
def test_correct_runs_pass(rule):
    result = run(rule)
    assert result["verification"]["status"] == "passed", result["verification"]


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

    monkeypatch.setattr(workflow, "signals", peeking)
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
        return [not hold for hold in original(rule, bars, first)]

    monkeypatch.setattr(workflow, "signals", inverted)
    assert "сигналы" in failed(run(RULES[0]))


def test_broken_candles_are_caught():
    result = run(RULES[0])
    bars = workflow.load_bars("SBER", "2021-01-01", "2024-12-31", 50, False)[0]
    broken = copy.deepcopy(bars)
    broken[200]["high"] = broken[200]["close"] * 0.9
    assert "данные Мосбиржи" in recheck(result, bars=broken)
