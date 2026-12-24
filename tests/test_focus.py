import json
from unittest.mock import patch

import pytest

from moex_agent import evaluation, explain, llm, workflow


@pytest.fixture(scope="module")
def facts():
    rule = json.loads(evaluation.EXPLAIN_CASES.read_text(encoding="utf-8").splitlines()[0])
    return workflow.run(rule, with_news=False, refresh=False)["facts"]


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("MOEX_LLM_MODEL", "configured")


def test_focus_reorders_verified_facts_without_external_text(facts):
    move = {"date": facts["first_session"], "move_pct": -5, "in_market": False, "news": [{"title": "PRIVATE"}]}
    data = {**facts, "moves": [move]}
    answer = llm.ModelAnswer({"focus": "drawdown"}, "actual")
    with patch.object(llm, "chat_json", return_value=answer) as call:
        result = explain.explain(data, True)
    assert result["source"] == "llm" and not result["fallback"]
    assert result["model"] == "configured" and result["response_model"] == "actual"
    assert result["text"].startswith(explain.FOCUS["drawdown"])
    assert result["text"].endswith(explain.DISCLAIMER)
    assert "PRIVATE" not in str(result) + str(call.call_args)
    payload = json.loads(call.call_args.args[1])
    assert call.call_args.args[2]["properties"]["focus"]["enum"] == payload["available_focus"]
    assert "dividends" not in payload["available_focus"]
    for value in (facts["first_session"], facts["last_session"], "Дивиденды не учитывались", "-5,0%"):
        assert value in result["text"]


@pytest.mark.parametrize("bad", [{"focus": "dividends"}, {"focus": []}, {"focus": "lag", "text": "PRIVATE"},
                                 llm.InvalidResponse("PRIVATE")])
def test_retry_recovers_without_leaking_invalid_plan(facts, bad):
    with patch.object(llm, "chat_json", side_effect=[bad, {"focus": "comparison"}]) as call:
        result = explain.explain(facts, True)
    assert result["source"] == "llm" and result["retried"] and result["retry_problems"]
    assert not result["problems"] and call.call_count == 2
    assert "response_model" not in result and "PRIVATE" not in str(result) + str(call.call_args)


def test_transport_error_and_no_connection(facts, monkeypatch):
    with patch.object(llm, "chat_json", side_effect=llm.LLMError("PRIVATE")) as call:
        timeout = explain.explain(facts, True)
        monkeypatch.delenv("MOEX_LLM_BASE_URL")
        offline = explain.explain(facts, True)
        default = explain.explain(facts)
    assert call.call_count == 1 and not default["fallback"]
    for result in (timeout, offline):
        assert result["fallback"] and not result["retried"] and not result.get("model")
        assert result["text"] == default["text"] and "PRIVATE" not in str(result)


def test_reject_swaps_and_incorrect_template(facts):
    data = {**facts, "strategy": {**facts["strategy"], "return_pct": -8},
            "buy_hold": {**facts["buy_hold"], "return_pct": 9}, "difference_pp": -17}
    text = explain.template(data)
    assert "-8,0%" in text and "+9,0%" in text and "хуже удержания на 17,0" in text
    for replacement in ("+8,0%", "+9,0%"):
        bad = text.replace("-8,0%", replacement)
        assert explain.check(bad, explain.facts_for_model(data), -17)
        with patch.object(explain, "template", return_value=bad), patch.object(llm, "chat_json") as model:
            assert explain.explain(data, True)["text"] is None
            model.assert_not_called()
    tied = {**data, "buy_hold": data["strategy"], "difference_pp": 0, "dividends": True}
    assert "одинаковый результат" in explain.template(tied)
    assert "без налогов и реинвестирования" in explain.template(tied)


def test_evaluation_separates_rejected_data_and_fallback(facts, tmp_path, monkeypatch):
    cases = tmp_path / "rules.jsonl"
    cases.write_text((json.dumps(facts["rule"]) + "\n") * 2, encoding="utf-8")
    monkeypatch.setattr(evaluation, "EXPLAIN_CASES", cases)
    with patch.object(llm, "chat_json", side_effect=[{"focus": "comparison"}, {"text": "PRIVATE"},
                                                   llm.LLMError("PRIVATE")]):
        summary, rows = evaluation.evaluate_explanations()
    assert summary["passed"] == {"n": 1, "N": 2, "pct": 50}
    assert summary["fallbacks"] == summary["retried"] == 1
    assert summary["models"] == {"configured": 1} and summary["response_models"] == {}
    assert rows[1]["text"] == explain.template(facts) and "PRIVATE" not in str(rows)
    assert summary["prompt_template_sha256"] and summary["gold_sha256"]


def test_mode_label_alone_does_not_count_as_model_result(monkeypatch):
    gold = {"id": "test", "category": "test", "history": ["text"], "split": "test", "status": "unsupported"}
    monkeypatch.setattr(evaluation, "load", lambda split: [gold])
    with patch.object(evaluation, "parse", return_value={"status": "unsupported", "mode": "llm"}):
        summary, _ = evaluation.evaluate("llm", "test")
    assert summary["completed_in_mode"]["N"] == 0 and summary["model"] is None
    assert summary["exact"]["n"] == 1
    with pytest.raises(ValueError, match="MOEX_LLM_BASE_URL"):
        monkeypatch.delenv("MOEX_LLM_BASE_URL")
        evaluation.evaluate_explanations()
