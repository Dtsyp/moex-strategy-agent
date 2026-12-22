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


def test_model_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://127.0.0.1:9")
    with patch.object(parser.llm, "chat_json", side_effect=parser.llm.LLMError("нет сети")):
        result = parse(["Сбер, SMA 20, 2024"], "hybrid", TODAY)
    assert result["status"] == "ready" and result["mode"] == "rules" and "нет сети" in result["llm_error"]
