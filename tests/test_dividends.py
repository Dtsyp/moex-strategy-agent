import pytest

from moex_agent import data, dividends, engine, explain, workflow
from moex_agent.strategies import STRATEGIES
from moex_agent.parser import parse
from moex_agent.universe import STOCKS


def rule(ticker="SBER", start="2024-06-01", end="2024-08-01"):
    return dict(ticker=ticker, start=start, end=end, strategy="buy_hold", params={})


def run(spec, **kwargs):
    return workflow.run(spec, refresh=False, with_news=False, include_dividends=True, **kwargs)


def test_ex_date_sale_earns_income_but_purchase_does_not_and_next_buy_uses_principal():
    bars = [dict(date=str(i), open=p, close=p) for i, p in enumerate([100, 90, 90, 90])]
    event = dict(last_buy="0", ex_date="1", record_date="2", rub_per_share=10)
    costs = engine.Costs(1000, 0, 0)
    sold = engine.backtest(bars, 0, [True, False, True, True], costs, [event])
    assert [p["equity"] for p in sold["equity"]] == [1000] * 4
    assert sold["dividend_income"] == 100
    assert sold["fills"][-1]["qty"] == 10
    assert [t["return_pct"] for t in sold["trades"]] == [0, 0]
    bought = engine.backtest(bars, 0, [False, True, True, True], costs, [event])
    assert bought["dividend_income"] == 0
    assert sold["accruals"][0]["qty"] == 10


@pytest.mark.parametrize("ticker", sorted(STOCKS))
def test_entire_cache_for_every_stock(ticker):
    rows = data.read_cache(ticker)
    rows = [bar for bar in rows if bar["date"] <= dividends.COVERAGE_END]
    spec = rule(ticker, rows[1]["date"], rows[-1]["date"])
    full = run(spec)
    assert full["verification"]["status"] == "passed"
    assert full["strategy"]["metrics"] == full["buy_hold"]["metrics"]
    schedule = dividends.read_calendar(dividends.CALENDAR)[ticker]
    assert len(full["strategy"]["accruals"]) == len(schedule)
    qty = full["strategy"]["fills"][0]["qty"]
    expected = qty * sum(event["rub_per_share"] for event in schedule)
    assert full["strategy"]["dividend_income"] == pytest.approx(expected)
    assert full["strategy"]["metrics"]["final_equity"] == pytest.approx(qty * rows[-1]["close"] + expected)


def test_reference_dates_and_amounts():
    cal = dividends.read_calendar(dividends.CALENDAR)
    assert sum(map(len, cal.values())) == 294
    values = {(t, e["record_date"]): e["rub_per_share"] for t in cal for e in cal[t]}
    assert ("GAZP", "2022-07-20") not in values
    assert values["LKOH", "2022-12-21"] == 537 + 256
    assert values["GMKN", "2023-12-26"] == pytest.approx(915.33 / 100)
    assert values["VTBR", "2018-06-04"] == pytest.approx(.00345349138975912 * 5000)
    assert values["TRNFP", "2023-07-20"] == pytest.approx(16665.2 / 100)
    assert values["PLZL", "2024-12-13"] == pytest.approx(1301.75 / 10)
    assert values["RUAL", "2022-10-20"] == pytest.approx(.02 * 61.7033)
    assert cal["SBER"][-1]["ex_date"] == "2026-07-18"
    assert cal["SBER"][-1]["record_date"] == "2026-07-20"


def test_warmup_does_not_give_entitlement_or_future_income():
    assert run(rule(start="2024-07-11", end="2024-09-01"))["strategy"]["dividend_income"] == 0
    assert run(rule(end="2024-07-10"))["strategy"]["accruals"] == []
    held = run(rule(end="2024-07-11"))["strategy"]
    assert held["dividend_income"] == pytest.approx(held["fills"][0]["qty"] * 33.3)


def test_verifier_detects_broken_accrual(monkeypatch):
    original = workflow.backtest

    def corrupt(*args, **kwargs):
        result = original(*args, **kwargs)
        result["accruals"][0]["amount"] += 1
        return result

    monkeypatch.setattr(workflow, "backtest", corrupt)
    assert run(rule())["verification"]["status"] == "failed"


def test_coverage_and_integrity(tmp_path):
    with pytest.raises(data.DataError):
        dividends.for_period("SBER", [{"date": "2026-12-23"}], 0)
    with pytest.raises(data.DataError):
        dividends.for_period("SBER", [{"date": "2024-07-09"}, {"date": "2024-07-11"}], 1)
    path = tmp_path / "dividends.csv"
    original = dividends.CALENDAR.read_text()
    path.write_text(original + original.splitlines()[-1])
    with pytest.raises(data.DataError):
        dividends.read_calendar(path)


def test_parse_accounting_separately_from_signals():
    text = "Купить и держать Сбер в 2024 году "
    assert parse([text + "с учётом дивидендов"], "rules")["include_dividends"]
    assert not parse([text + "без дивидендов"], "rules")["include_dividends"]
    assert parse([text + "с реинвестированием дивидендов"], "rules")["status"] == "unsupported"
    assert parse([text + "купить перед дивидендами"], "rules")["status"] == "unsupported"
    assert parse([text + "с дивидендами и без дивидендов"], "rules")["status"] == "clarify"


@pytest.mark.parametrize("ticker,day", [
    ("SNGS", "2025-12-02"), ("SIBN", "2025-10-08"), ("CHMF", "2022-11-28"), ("RUAL", "2025-05-18")
])
def test_equal_price_and_sma_does_not_buy_on_rounding_noise(ticker, day):
    spec = {**rule(ticker, "2019-01-01", "2026-12-22"), "strategy": "price_ma"}
    result = run(spec)
    assert result["verification"]["status"] == "passed"
    i = next(i for i, row in enumerate(result["bars"]) if row["date"] == day)
    assert result["bars"][i]["close"] == result["indicators"]["SMA(20)"][i]
    assert not result["strategy"]["equity"][i + 1]["in_market"]


def test_dividend_report_lag_window_return_can_equal_overall_gap():

    # На этом отрезке доходность отдельного окна и итоговая разница округляются до 34,0.
    spec = {**rule("VTBR", "2019-01-01", "2026-12-22"), "strategy": "breakout"}
    result = run(spec)
    assert explain.explain(result["facts"])["text"]


@pytest.mark.parametrize("ticker", sorted(STOCKS))
@pytest.mark.parametrize("kind", sorted(STRATEGIES))
def test_dividends_only_change_equity_and_returns(ticker, kind):
    start = "2025-01-01" if ticker == "YDEX" else "2019-01-01"
    spec = {**rule(ticker, start, dividends.COVERAGE_END), "strategy": kind}
    plain = workflow.run(spec, with_news=False, refresh=False)
    total = run(spec)
    for result in (plain, total):
        assert result["verification"]["status"] == "passed", result["verification"]
    for key in ("strategy", "buy_hold"):
        assert plain[key]["fills"] == total[key]["fills"]
        extra = total[key]["metrics"]["dividend_income"]
        assert total[key]["metrics"]["final_equity"] == pytest.approx(plain[key]["metrics"]["final_equity"] + extra)
    assert explain.explain(total["facts"])["text"]
