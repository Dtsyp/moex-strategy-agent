from datetime import date
from unittest.mock import patch

import pytest

from moex_agent import parser
from moex_agent.parser import extract_period, normalize, parse

TODAY = date(2026, 12, 22)


@pytest.mark.parametrize("text, expected", [
    ("с 2021 по 2023 год", ("2021-01-01", "2023-12-31")),
    ("за 2024 год", ("2024-01-01", "2024-12-31")),
    ("с 1 марта 2023 по 31 мая 2024", ("2023-03-01", "2024-05-31")),
    ("с 01.02.2024 по 31.03.2024", ("2024-02-01", "2024-03-31")),
    ("с марта по июнь 2023", ("2023-03-01", "2023-06-30")),
    ("с 2022 года", ("2022-01-01", None)),
    ("за последние 2 года", ("2024-12-22", "2026-12-22")),
    ("за полгода", ("2026-06-22", "2026-12-22")),
    ("без периода", (None, None)),
])
def test_period(text, expected):
    start, end, _ = extract_period(normalize(text), TODAY)
    assert (start and start.isoformat(), end and end.isoformat()) == expected


def test_numerals_become_numbers():
    assert normalize("пятидесятидневная средняя за двадцать дней") == "50-дневная средняя за 20 дней"


def test_defaults_are_reported():
    result = parse(["Сбербанк, RSI"], "rules", TODAY)
    assert result["status"] == "ready"
    assert result["rule"]["start"] == "2023-12-22"
    assert result["assumed"] == ["dates", "period", "buy_below", "sell_above"]


def test_clarification_dialog():
    first = parse(["пока цена выше 20-дневной средней"], "rules", TODAY)
    assert first["status"] == "clarify" and first["missing"] == ["ticker"]
    second = parse(["пока цена выше 20-дневной средней", "Лукойл"], "rules", TODAY)
    assert second["rule"]["ticker"] == "LKOH"


def test_invalid_params_ask_again():
    result = parse(["Лукойл, быстрая средняя 100, медленная 30"], "rules", TODAY)
    assert result["status"] == "clarify" and "короче" in result["question"]


def fake_model(answer):
    return patch.object(parser.llm, "chat_json", return_value=answer)


def model_answer(**fields):
    return {"ticker": None, "strategy": None, "start": None, "end": None, "params": {},
            "unsupported": None, **fields}


def test_llm_values_without_support_in_text_are_dropped():
    answer = model_answer(ticker="GAZP", strategy="price_ma", start="2020-01-01", end="2020-12-31",
                          params={"window": 77, "ma": "ema"})
    with fake_model(answer):
        result = parse(["держи по средней 50 дней"], "llm", TODAY)
    assert result["status"] == "clarify" and result["missing"] == ["ticker"]
    assert set(result["rejected"]) == {"ticker=GAZP", "window=77", "ma=ema", "start=2020-01-01", "end=2020-12-31"}


def test_model_strategy_needs_a_word_in_text(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://127.0.0.1:9")
    with fake_model(model_answer(ticker="GAZP", strategy="rsi", params={"sell_above": 70})):
        result = parse(["Газпром, купить и посмотреть что будет"], "hybrid", TODAY)
    assert result["status"] == "clarify" and result["missing"] == ["strategy"]
    assert "strategy=rsi" in result["rejected"]


def test_hybrid_fills_gaps_but_ignores_model_refusals(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://127.0.0.1:9")
    with fake_model(model_answer(ticker="SBER", strategy="price_ma", params={"window": 30})):
        result = parse(["Сбер, держать выше тридцатидневной"], "hybrid", TODAY)
    assert result["status"] == "ready" and result["rule"]["params"]["window"] == 30
    with fake_model(model_answer(unsupported="непонятно")):
        result = parse(["Магнит за 2023 год"], "hybrid", TODAY)
    assert result["status"] == "clarify" and result["missing"] == ["strategy"]


@pytest.mark.parametrize("text, answer, problem", [
    ("ВТБ выше sma(15) держать за последний год",
     model_answer(ticker="VTBR", strategy="price_ma", start="2021-01-01", end="2022-12-31",
                  params={"window": 15, "ma": "sma"}), "начало периода"),
    ("Роснефть: покупка на пробое, выход на минимуме за 15 дней",
     model_answer(ticker="ROSN", strategy="breakout", params={"entry": 15, "exit": 10}), "окно выхода"),
    ("Аэрофлот, покупать когда RSI выше 60",
     model_answer(ticker="AFLT", strategy="rsi", params={"sell_above": 60}), "не поддерживается"),
    ("Сбер и Газпром по средней 20",
     model_answer(ticker="SBER", strategy="price_ma", params={"window": 20}), "одна акция"),
])
def test_model_mistakes_are_caught_by_the_check(text, answer, problem):
    with fake_model(answer):
        result = parse([text], "llm", TODAY)
    assert result["status"] == "clarify" and result["missing"] == ["check"]
    assert problem in result["question"]


def test_model_retry_recovers_after_failed_check():
    bad = model_answer(ticker="VTBR", strategy="price_ma", start="2021-01-01", end="2022-12-31",
                       params={"window": 15, "ma": "sma"})
    good = model_answer(ticker="VTBR", strategy="price_ma", start="2025-12-22", end="2026-12-22",
                        params={"window": 15, "ma": "sma"})
    with patch.object(parser.llm, "chat_json", side_effect=[bad, good]) as mocked:
        result = parse(["ВТБ выше sma(15) держать за последний год"], "llm", TODAY)
    assert mocked.call_count == 2
    assert result["status"] == "ready" and result["retried"] is True and result["retry_problems"]


def test_check_accepts_gold_rules():
    from moex_agent.evaluation import load
    for case in load("all"):
        if case["status"] == "ready":
            assumed = parse(case["history"], "rules", TODAY).get("assumed", [])
            assert parser.verify_rule(case["history"], case["rule"], assumed, TODAY) == [], case["id"]


@pytest.mark.parametrize("text, strategy, exits", [
    ("Лукойл купить на открытии и держать, продать при изменении цены на +2 процента", "buy_hold",
     {"take_profit_pct": 2.0}),
    ("Сбер купить и держать, продай по стопу в 200 рублей", "buy_hold", {"stop_price": 200.0, "confirm": 1}),
    ("Газпром купи и держи, стоп -3% по 2 закрытиям подряд", "buy_hold", {"stop_loss_pct": 3.0, "confirm": 2}),
    ("Сбер, цена выше SMA 50, стоп-лосс 5%", "price_ma", {"stop_loss_pct": 5.0, "confirm": 1}),
    ("RSI ниже 30 покупать, выше 70 продавать, Лукойл, тейк-профит 1,5%", "rsi", {"take_profit_pct": 1.5}),
])
def test_exit_phrases(text, strategy, exits):
    result = parse([text], "rules", TODAY)
    assert result["status"] == "ready", result
    assert result["rule"]["strategy"] == strategy and result["rule"]["exits"] == exits


def test_exit_numbers_do_not_leak_into_strategy_params():
    result = parse(["Сбер, цена выше SMA 50, стоп 3%, тейк 20%, 2024"], "rules", TODAY)
    assert result["rule"]["params"]["window"] == 50
    assert result["rule"]["exits"] == {"take_profit_pct": 20.0, "stop_loss_pct": 3.0, "confirm": 1}
    result = parse(["Газпром RSI ниже 30 покупать, выше 70 продавать, стоп по цене 150 руб"], "rules", TODAY)
    assert result["rule"]["params"]["buy_below"] == 30 and result["rule"]["exits"]["stop_price"] == 150.0


def test_stop_in_follow_up_keeps_the_named_strategy():
    result = parse(["Магнит, цена выше EMA 30, 2024", "добавь стоп 3%"], "rules", TODAY)
    assert result["rule"]["strategy"] == "price_ma" and result["rule"]["exits"]["stop_loss_pct"] == 3.0
    assert "strategy" not in result["assumed"]
    only_stop = parse(["ВТБ, стоп 4%"], "rules", TODAY)
    assert only_stop["rule"]["strategy"] == "buy_hold" and "strategy" in only_stop["assumed"]


def test_tomorrow_gets_an_explicit_note():
    result = parse(["Лукойл покупать завтра на открытии"], "rules", TODAY)
    assert result["status"] == "ready" and result["rule"]["strategy"] == "buy_hold"
    assert "на истории" in result["notes"][0]


def test_future_end_is_cut_with_a_note():
    result = parse(["Сбер купить и держать с 2026 по 2030 год"], "rules", TODAY)
    assert result["status"] == "ready" and result["rule"]["end"] == "2026-12-22"
    assert "2030-12-31 ещё не наступил" in result["notes"][0]
    assert "notes" not in parse(["Сбер купить и держать с 2022 по 2026"], "rules", TODAY)


@pytest.mark.parametrize("text", ["Сбер купить и держать 2027 год", "Лукойл купить и держать с 2030 по 2032"])
def test_future_period_asks_for_past_dates(text):
    result = parse([text], "rules", TODAY)
    assert result["status"] == "clarify" and result["missing"] == ["dates"]
    assert "не прогнозирует" in result["question"]
    fixed = parse([text, "с 2022 по 2025"], "rules", TODAY)
    assert fixed["status"] == "ready" and fixed["rule"]["start"] == "2022-01-01"


def test_check_catches_model_that_uses_stop_number_as_window():
    with fake_model(model_answer(ticker="SBER", strategy="price_ma", params={"window": 3})):
        result = parse(["Сбер, держать выше средней, стоп 3%"], "llm", TODAY)
    assert result["status"] == "clarify" and result["missing"] == ["check"]


def test_model_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://127.0.0.1:9")
    with patch.object(parser.llm, "chat_json", side_effect=parser.llm.LLMError("нет сети")):
        result = parse(["Сбер, SMA 20, 2024"], "hybrid", TODAY)
    assert result["status"] == "ready" and result["mode"] == "rules" and "нет сети" in result["llm_error"]


@pytest.mark.parametrize("first, field, answer, expected", [
    ("Сбер, SMA 18 за 2023 или 2024", "dates", "2024 год", {"start": "2024-01-01"}),
    ("Сбер, SMA 18 за 31.02.2024–01.08.2024", "dates", "2025 год", {"end": "2025-12-31"}),
    ("Татнефть по EMA 40 или SMA 18 за 2023", "strategy", "EMA 40", {"params": {"ma": "ema", "window": 40}}),
    ("Лукойл, купить и держать со стопом", "exits", "стоп 6%", {"exits": {"stop_loss_pct": 6, "confirm": 1}}),
])
def test_clarification_replaces_only_ambiguous_field(first, field, answer, expected):
    assert parse([first], "rules", TODAY)["missing"] == [field]
    result = parse([first, answer], "rules", TODAY)
    assert result["status"] == "ready", result
    assert all(result["rule"][k] == v for k, v in expected.items())


@pytest.mark.parametrize("text", [
    "Сбер покупаю если цена < SMA 30",
    "Магнит, купить на EMA 50 > EMA 20",
    "GAZP, покупать если цена не ниже SMA 25",
    "Сбер, держать на половину капитала при RSI < 22",
])
def test_guard_cannot_be_overridden_by_model(text, monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost")
    with fake_model(model_answer(ticker="SBER", strategy="price_ma", params={"window": 30})):
        assert parse([text], "hybrid", TODAY)["status"] == "unsupported"


def test_spelled_window_and_previous_calendar_year():
    result = parse(["Магнит выше ЕМА за сорок три дня за прошлый год"], "rules", TODAY)
    assert result["rule"]["params"] == {"ma": "ema", "window": 43}
    assert (result["rule"]["start"], result["rule"]["end"]) == ("2025-01-01", "2025-12-31")
