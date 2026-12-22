import pytest

from moex_agent.data import read_cache
from moex_agent.strategies import (STRATEGIES, days, describe, ema, indicators, rsi, signal_details, signals,
                                   sma, validate_rule, warmup)


def rule(kind, **params):
    return validate_rule({"ticker": "SBER", "start": "2024-01-01", "end": "2024-06-30",
                          "strategy": kind, "params": params})


def bars(closes, highs=None, lows=None):
    return [{"date": f"d{i:03d}", "open": c, "close": c,
             "high": (highs or closes)[i], "low": (lows or closes)[i]} for i, c in enumerate(closes)]


def test_moving_averages():
    assert sma([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]
    assert ema([1, 2, 3, 4], 3) == [None, None, 2.0, 3.0]


def test_rsi_extremes():
    assert rsi([1, 2, 3, 4, 5], 3)[-1] == 100.0
    assert rsi([5, 4, 3, 2, 1], 3)[-1] == 0.0


def test_defaults_and_validation():
    assert rule("price_ma")["params"] == {"window": 20, "ma": "sma"}
    assert rule("rsi")["params"] == {"period": 14, "buy_below": 30, "sell_above": 70}
    with pytest.raises(ValueError, match="короче"):
        rule("ma_cross", fast=50, slow=20)
    with pytest.raises(ValueError, match="RSI"):
        rule("rsi", buy_below=70, sell_above=30)
    with pytest.raises(ValueError, match="не поддерживается"):
        validate_rule({"ticker": "AAPL", "start": "2024-01-01", "end": "2024-06-30", "strategy": "rsi"})
    with pytest.raises(ValueError, match="раньше"):
        validate_rule({"ticker": "SBER", "start": "2024-06-01", "end": "2024-01-01", "strategy": "rsi"})


def test_price_above_average_signals():
    r = rule("price_ma", window=2)
    # SMA(2): -, 1.5, 2.5, 2.5, 2.0; решения после закрытий 1..3
    assert signals(r, bars([1, 2, 3, 2, 2]), 2) == [True, True, False]


def test_cross_signals():
    r = rule("ma_cross", fast=2, slow=5)
    closes = [5, 4, 3, 2, 1, 2, 3, 4, 3, 1, 2]
    fast, slow = indicators(r, bars(closes)).values()
    expected = [fast[i] > slow[i] for i in range(4, 10)]
    assert signals(r, bars(closes), 5) == expected
    assert True in expected and False in expected


def test_rsi_is_stateful():
    r = rule("rsi", period=2, buy_below=30, sell_above=70)
    closes = [10, 9, 8, 7, 8, 9, 10, 9]
    values = rsi(closes, 2)
    decisions = signals(r, bars(closes), 3)
    assert values[2] < 30 and decisions[0] is True
    # Держим, пока RSI не поднимется выше 70.
    first_exit = next(i for i in range(2, 7) if values[i] > 70)
    assert decisions[first_exit - 2] is False
    assert all(decisions[: first_exit - 2])


def test_breakout_enters_on_new_high_and_exits_on_low():
    r = rule("breakout", entry=5, exit=2)
    closes = [5, 5, 5, 5, 5, 5, 6, 7, 6, 4, 5]
    assert signals(r, bars(closes), 6) == [False, True, True, True, False]


def test_warmup_is_enough_for_every_strategy():
    closes = [100 + (i % 7) - (i % 3) for i in range(400)]
    for r in (rule("price_ma", window=50, ma="ema"), rule("ma_cross", fast=20, slow=200),
              rule("rsi"), rule("breakout", entry=55, exit=20)):
        first = warmup(r)
        assert len(signals(r, bars(closes), first)) == 400 - first


def test_description_is_human_readable():
    assert describe(rule("price_ma", window=50)) == (
        "Покупать Сбербанк (SBER), когда цена закрытия поднимается выше 50-дневной простой средней, "
        "и продавать при равенстве или снижении ниже неё.")
    assert "экспоненциальная" in describe(rule("ma_cross", ma="ema"))
    assert "максимума за 21 день" in describe(rule("breakout", entry=21))
    assert "Иначе" not in " ".join(describe(rule(kind)) for kind in STRATEGIES)


def test_plural_forms():
    assert [days(n) for n in (1, 2, 5, 11, 21, 22, 112, 744)] == [
        "1 день", "2 дня", "5 дней", "11 дней", "21 день", "22 дня", "112 дней", "744 дня"]


def with_exits(kind="buy_hold", **exits):
    return validate_rule({"ticker": "SBER", "start": "2024-01-01", "end": "2024-06-30",
                          "strategy": kind, "params": {}, "exits": exits})


def test_take_profit_sells_next_open_and_does_not_rebuy():
    decisions, reasons = signal_details(with_exits(take_profit_pct=10), bars([100, 100, 105, 111, 120, 130]), 1)
    assert decisions == [True, True, True, False, False]
    assert reasons == {"d004": "тейк-профит"}


def test_stop_needs_consecutive_closes_and_ignores_intraday_spikes():
    closes = [100, 100, 96, 99, 96, 95, 90]
    two, reasons = signal_details(with_exits(stop_loss_pct=3, confirm=2), bars(closes), 1)
    assert two == [True, True, True, True, True, False] and reasons == {"d006": "стоп"}
    one, _ = signal_details(with_exits(stop_loss_pct=3), bars(closes), 1)
    assert one == [True, True, False, False, False, False]
    spiky = bars([100] * 6, lows=[100, 100, 50, 50, 100, 100])
    assert signal_details(with_exits(stop_price=90), spiky, 1) == ([True] * 5, {})


def test_exit_validation_and_description():
    rule_ = with_exits(take_profit_pct=2, stop_price=200, confirm=2)
    assert rule_["exits"] == {"take_profit_pct": 2.0, "stop_price": 200.0, "confirm": 2}
    assert describe(rule_).endswith(
        "держать. Тейк-профит: продать, если цена закрытия вырастет на 2% от цены покупки. "
        "Стоп: продать, если цена закрытия опустится до 200 руб. или ниже и продержится там 2 закрытия подряд.")
    assert describe(with_exits()).endswith("держать до конца периода.")
    assert with_exits(take_profit_pct=5, confirm=3)["exits"] == {"take_profit_pct": 5.0}
    with pytest.raises(ValueError, match="Стоп, %"):
        with_exits(stop_loss_pct=0)


@pytest.mark.parametrize("kind, params", [("price_ma", {"window": 50}), ("ma_cross", {"fast": 10, "slow": 30, "ma": "ema"}),
                                          ("rsi", {}), ("breakout", {"entry": 20, "exit": 10})])
def test_decisions_do_not_look_ahead(kind, params):
    history = read_cache("SBER")[:600]
    first = 300
    original = signals(rule(kind, **params), history, first)
    shock = 0.3 if kind == "rsi" else 3
    shocked = [dict(bar, close=bar["close"] * shock, high=bar["high"] * shock, low=bar["low"] * shock)
               if i >= 450 else bar for i, bar in enumerate(history)]
    changed = signals(rule(kind, **params), shocked, first)
    # Решение после закрытия дня i зависит только от свечей 0..i.
    assert changed[:450 - first + 1] == original[:450 - first + 1]
    assert changed != original
