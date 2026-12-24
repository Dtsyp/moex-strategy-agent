"""Regressions for the public demo and the configured LM Studio workflow."""
from unittest.mock import patch

import pytest

from moex_agent import explain, llm, parser, workflow


@pytest.mark.parametrize("mode", ["rules", "llm", "hybrid"])
@pytest.mark.parametrize("text", [
    "Сбер 2025, покупаю, когда SMA 20 выше цены, и выхожу, когда цена выше SMA 20",
    "Сбер, покупка только по пятницам выше SMA 20 за 2025 год",
    "Сбер купи выше SMA 20 в 2025, но закрой через 5 дней",
    "Сбер, если цена выше SMA 20, входим. Продать через месяц. 2025",
])
def test_unsupported_condition_cannot_be_dropped(mode, text, monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost:1234/v1")
    answer = {"ticker": "SBER", "strategy": "price_ma", "params": {"window": 20},
              "start": "2025-01-01", "end": "2025-12-31", "unsupported": None}
    with patch.object(llm, "chat_json", return_value=answer):
        result = parser.parse([text], mode)
    assert result["status"] in {"unsupported", "clarify"}
    assert "rule" not in result


def test_model_refusal_is_not_ready_or_arbitrary_text(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost:1234/v1")
    with patch.object(llm, "chat_json", return_value={
        "ticker": None, "strategy": None, "params": {}, "start": None,
        "end": None, "unsupported": "PRIVATE_MODEL_PROSE",
    }):
        result = parser.parse(["Сбер, цена выше SMA 20 в 2025"], "hybrid")
    assert result["status"] in {"unsupported", "clarify"}
    assert "PRIVATE_MODEL_PROSE" not in str(result)


def test_untrusted_analytical_plan_never_reaches_user(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost:1234/v1")
    rule = parser.parse(["Сбер, цена выше SMA 20 в 2025"], "rules")["rule"]
    facts = workflow.run(rule, with_news=False, refresh=False)["facts"]
    with patch.object(llm, "chat_json", return_value={"focus": "unknown", "text": "Рост из-за новостей 999%"}) as model:
        result = explain.explain(facts, use_llm=True)
    assert result["source"] == "template" and result["fallback"]
    assert result["text"] == explain.template(facts) and model.call_count == 2
    assert "999%" not in result["text"]


def test_clarification_without_candidate_does_not_count_as_a_blocked_rule():
    from moex_agent.evaluation import score_case

    gold = {"status": "clarify", "missing": ["check"]}
    reply = {"status": "clarify", "missing": ["check"]}
    score = score_case(gold, reply)
    assert score["correct"] and not score["check_caught"] and not score["check_false_alarm"]
    rejected = score_case(gold, {**reply, "unverified_rule": {"ticker": "SBER"}})
    assert rejected["check_caught"] and not rejected["check_false_alarm"]
