from datetime import date
from unittest.mock import patch

import pytest

from moex_agent import llm, parser


TODAY = date(2026, 3, 1)
BASE = {"ticker": "SBER", "strategy": "price_ma", "params": {"window": 20},
        "start": None, "end": None, "unsupported": None}


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost:1234/v1")


@pytest.mark.parametrize("extra", [
    "только в среду", "по понедельникам", "продать спустя пять сессий",
    "выйти через две торговые недели", "продаю на пятый день",
    "подтягивать стоп 3%", "вход когда EMA 20 выше цены", "продаю если цена выше SMA 20",
])
def test_guard_across_turns(extra):
    with patch.object(llm, "chat_json") as model:
        result = parser.parse(["Сбер выше SMA 20", extra], "hybrid", TODAY)
    assert result["status"] != "ready" and result["mode"] == "rules"
    assert "model" not in result and not model.called


@pytest.mark.parametrize("phrase", [
    "вход когда SMA 20 ниже цены, выход когда SMA 20 выше цены",
    "выход когда цена ниже SMA 20, вход когда цена выше SMA 20",
    "SMA 20 выше SMA 50, стоп 5% после двух закрытий подряд",
    "выше средней на двадцать дней",
])
def test_supported_controls(phrase):
    with patch.object(llm, "chat_json") as model:
        result = parser.parse(["Сбер " + phrase], "rules", TODAY)
    assert result["status"] == "ready" and not model.called


@pytest.mark.parametrize("phrase, strategy, params", [
    ("короткая средняя из 12 закрытий обгоняет длинную из 43 закрытий",
     "ma_cross", {"fast": 12, "slow": 43}),
    ("уровни 26 и 69 для индекса относительной силы, период 8",
     "rsi", {"period": 8, "buy_below": 26, "sell_above": 69}),
])
def test_model_supplies_missing_roles(phrase, strategy, params):
    history = ["Сбер " + phrase]
    assert parser.parse(history, "rules", TODAY)["status"] == "clarify"
    answer = llm.ModelAnswer(dict(BASE, strategy=strategy, params=params), "actual-provider-id")
    with patch.object(llm, "chat_json", return_value=answer) as model:
        result = parser.parse(history, "hybrid", TODAY)
    assert model.call_count == 1 and result["response_model"] == "actual-provider-id"
    assert result["model"] == llm.model_name() and result["mode"] == "hybrid"
    assert params.items() <= result["rule"]["params"].items()


@pytest.mark.parametrize("change", [
    {"ticker": "PRIVATE_PROSE"}, {"strategy": "ma_cross"},
    {"params": {"window": 5}}, {"start": "2025-06-01"}, {"end": "PRIVATE_PROSE"},
])
def test_persistent_conflicts_are_never_filled(change):
    with patch.object(llm, "chat_json", return_value={**BASE, **change}) as model:
        result = parser.parse(["Сбер SMA 20 стоп 5% за 2025"], "hybrid", TODAY)
    assert model.call_count == 2 and result["retried"] and result["missing"] == ["check"]
    assert "PRIVATE_PROSE" not in str(result) + str(model.call_args)


def test_retry_failure_never_silently_switches_to_rules():
    answers = [dict(BASE, ticker="GAZP"), llm.LLMError("PRIVATE")]
    with patch.object(llm, "chat_json", side_effect=answers):
        result = parser.parse(["Сбер SMA 20"], "hybrid", TODAY)
    assert result["missing"] == ["check"] and result["llm_error"]
    assert result["mode"] == "hybrid" and "PRIVATE" not in str(result)


def test_missing_compatible_fields_and_retry():
    with patch.object(llm, "chat_json", side_effect=[dict(BASE, ticker="GAZP"), BASE]):
        result = parser.parse(["Сбер SMA 20 за 2024 со стопом 5%, без дивидендов"], "hybrid", TODAY)
    assert result["rule"]["start"] == "2024-01-01" and result["rule"]["exits"]["stop_loss_pct"] == 5
    assert result["retried"] and result["include_dividends"] is False
    assert "response_model" not in result


def test_invalid_date_corrected_in_later_turn():
    with patch.object(llm, "chat_json", return_value=BASE):
        result = parser.parse(["Сбер SMA 20 за 31.02.2024", "2025"], "hybrid", TODAY)
    assert result["rule"]["start"] == "2025-01-01"


@pytest.mark.parametrize("extra", [
    "только по пт", "только на растущем рынке", "стоп 5% от максимума",
    "выход при снижении на 5% от максимума после покупки",
    "и на обновлении максимума за 30 дней",
])
def test_additional_conditions_cannot_change_strategy(extra):
    with patch.object(llm, "chat_json", return_value=BASE) as model:
        result = parser.parse(["Сбер, вход выше SMA 20 в 2025, " + extra], "hybrid", TODAY)
    assert result["status"] == "unsupported" and not model.called


def test_corrected_ambiguous_date_in_model_mode():
    with patch.object(llm, "chat_json", return_value=dict(BASE, params={"window": 18})):
        result = parser.parse(["Сбер, SMA 18 за 2023 или 2024", "2024 год"], "hybrid", TODAY)
    assert result["rule"]["start"] == "2024-01-01"


@pytest.mark.parametrize("history", [
    ["Сбер выше SMA 20", "и RSI ниже 30"],
    ["Сбер выше SMA 20", "добавь SMA 40"],
    ["Сбер покупка выше EMA 20 и выход ниже EMA 50"],
    ["Сбер, стоп 5% от средней, SMA 20"],
])
def test_distinct_conditions_do_not_become_a_cross(history):
    assert parser.parse(history, "rules", TODAY)["status"] != "ready"


@pytest.mark.parametrize("phrase, strategy", [
    ("цена пересекает SMA 20 снизу вверх", "price_ma"),
    ("цена выше SMA 20, выхожу когда цена ниже SMA 20", "price_ma"),
    ("купить и держать за год", "buy_hold"),
])
def test_direction_and_date_controls(phrase, strategy):
    assert parser.parse(["Сбер " + phrase], "rules", TODAY)["rule"]["strategy"] == strategy


@pytest.mark.parametrize("condition", [
    "вхожу когда SMA 20 выше рыночной цены за 2025",
    "вхожу при SMA 20 > close", "вход при EMA(15) > Price",
    "покупаю если EMA 15 выше текущей рыночной цены",
])
def test_reversed_price_variants(condition):
    with patch.object(llm, "chat_json", return_value=BASE) as model:
        result = parser.parse(["Сбер, " + condition], "hybrid", TODAY)
    assert result["status"] == "unsupported" and not model.called


@pytest.mark.parametrize("condition", [
    "цена выше SMA 20, продаю ниже SMA 20 за 2025",
    "продаю ниже SMA 20, покупаю выше SMA 20 за 2025",
    "ниже SMA 20 продаю, выше SMA 20 покупаю",
    "продаю при SMA 20 > close, вхожу при SMA 20 < close",
])
def test_action_attaches_to_its_own_clause(condition):
    result = parser.parse(["Сбер, " + condition], "rules", TODAY)
    assert result["rule"]["strategy"] == "price_ma"


@pytest.mark.parametrize("mode", ["rules", "llm", "hybrid"])
@pytest.mark.parametrize("condition", [
    "покупаю когда SMA 20 выше, чем цена", "покупаю когда SMA 20 выше чем цена",
    "вход когда SMA 20 выше, чем рыночная цена",
    "вход когда 50-дневная средняя пересекает 20-дневную снизу вверх",
    "вход если SMA 50 пересекает снизу вверх SMA 20",
    "покупаю когда SMA 20 пересекает цену снизу вверх",
    "покупаю когда цена пересекает сверху вниз SMA 20",
    "купи выше SMA 20 и SMA 50", "купи выше SMA 20 и 50",
])
def test_cross_guards_precede_window_sorting(mode, condition):
    with patch.object(llm, "chat_json", return_value=BASE) as model:
        result = parser.parse([f"Сбер, {condition}, за 2025"], mode, TODAY)
    assert result["status"] in {"unsupported", "clarify"} and "rule" not in result
    assert not model.called and result["mode"] == "rules"


@pytest.mark.parametrize("mode", ["rules", "llm", "hybrid"])
@pytest.mark.parametrize("condition, strategy", [
    ("цена выше, чем SMA 20", "price_ma"),
    ("SMA 20 ниже чем цена", "price_ma"),
    ("цена пересекает SMA 20 снизу вверх", "price_ma"),
    ("SMA 20 пересекает цену сверху вниз", "price_ma"),
    ("SMA 20 выше SMA 50", "ma_cross"),
    ("SMA 20 пересекает снизу вверх SMA 50", "ma_cross"),
    ("20-дневная средняя пересекает 50-дневную снизу вверх", "ma_cross"),
    ("50-дневная средняя пересекает 20-дневную сверху вниз", "ma_cross"),
])
def test_supported_comparisons_and_crosses(mode, condition, strategy):
    params = {"fast": 20, "slow": 50} if strategy == "ma_cross" else {"window": 20}
    answer = dict(BASE, strategy=strategy, params=params, start="2025-01-01", end="2025-12-31")
    with patch.object(llm, "chat_json", return_value=answer) as model:
        result = parser.parse([f"Сбер, покупаю когда {condition}, за 2025"], mode, TODAY)
    assert result["rule"]["strategy"] == strategy and result["rule"]["params"] == {**params, "ma": "sma"}
    assert result["mode"] == mode and model.call_count == int(mode != "rules")


@pytest.mark.parametrize("mode", ["rules", "llm", "hybrid"])
@pytest.mark.parametrize("condition", [
    "SMA 20 и SMA 50 ниже цены",
    "SMA 20 ниже цены и SMA 50 ниже цены",
    "SMA 20 < close, SMA 50 < close",
    "EMA 20 и 50 ниже, чем рыночная цена",
    "цена закрытия выше SMA 20 и цена закрытия выше SMA 50",
    "close > SMA 20 и close > SMA 50",
])
def test_price_on_either_side_is_not_a_two_average_cross(mode, condition):
    answer = dict(BASE, strategy="ma_cross", params={"fast": 20, "slow": 50},
                  start="2025-01-01", end="2025-12-31")
    with patch.object(llm, "chat_json", return_value=answer) as model:
        result = parser.parse([f"Сбер, покупаю когда {condition}, за 2025"], mode, TODAY)
    assert result["status"] == "clarify" and result["missing"] == ["strategy"]
    assert "rule" not in result and not model.called
