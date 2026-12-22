import pytest

from moex_agent.engine import Costs, backtest
from moex_agent.metrics import drawdown, summarize


def bars(opens, closes):
    return [{"date": f"2024-01-{i + 1:02d}", "open": o, "high": max(o, c), "low": min(o, c), "close": c}
            for i, (o, c) in enumerate(zip(opens, closes))]


FREE = Costs(cash=100.0, fee=0.0, slippage=0.0)


def test_trade_executes_on_next_open():
    series = bars([10, 11, 13, 9], [11, 12, 9, 10])
    # Решение после закрытия первой свечи (прогрев) действует со второй сессии.
    result = backtest(series, 1, [True, False, False], FREE)
    assert [f["side"] for f in result["fills"]] == ["buy", "sell"]
    assert result["fills"][0] == {"date": "2024-01-02", "side": "buy", "price": 11, "qty": 100 / 11, "fee": 0.0}
    assert result["fills"][1]["date"] == "2024-01-03"
    assert [round(p["equity"], 6) for p in result["equity"]] == [round(100 / 11 * 12, 6), round(100 / 11 * 13, 6),
                                                               round(100 / 11 * 13, 6)]
    assert result["trades"][0]["return_pct"] == pytest.approx(100 * (13 / 11 - 1))


def test_costs_reduce_result():
    series = bars([100, 100, 100], [100, 100, 100])
    result = backtest(series, 0, [True, True, False], Costs(cash=1000.0, fee=0.001, slippage=0.01))
    buy_price, sell_price = 101.0, 99.0
    qty = 1000 / (buy_price * 1.001)
    assert result["fills"][0]["qty"] == pytest.approx(qty)
    assert result["equity"][-1]["equity"] == pytest.approx(qty * sell_price * 0.999)


def test_open_trade_is_marked_to_market():
    result = backtest(bars([10, 10], [10, 15]), 0, [True, True], FREE)
    assert result["trades"] == [{"entry_date": "2024-01-01", "entry_price": 10, "cost": 100.0,
                                 "exit_date": None, "exit_price": None, "return_pct": pytest.approx(50.0)}]


def test_decisions_must_match_period():
    with pytest.raises(ValueError):
        backtest(bars([1, 1], [1, 1]), 0, [True], FREE)


def test_drawdown_dates_and_recovery():
    equity = [{"date": d, "equity": v} for d, v in
              [("a", 110), ("b", 120), ("c", 90), ("d", 100), ("e", 125)]]
    result = drawdown(equity, 100)
    assert result == {"max_drawdown_pct": pytest.approx(25.0), "peak_date": "b",
                      "trough_date": "c", "recovery_date": "e"}


def test_summary_metrics():
    series = bars([10] * 6, [10, 11, 12, 11, 13, 14])
    result = backtest(series, 0, [True, True, True, False, True, True], FREE)
    stats = summarize(result)
    assert stats["trades"] == 2
    assert stats["win_rate_pct"] == 0.0  # сделка 10 -> 10 по открытию, вторая ещё открыта
    assert stats["exposure_pct"] == pytest.approx(100 * 5 / 6)
    assert stats["cagr_pct"] is None  # период короче полугода не экстраполируем
    assert stats["max_drawdown_pct"] > 0
