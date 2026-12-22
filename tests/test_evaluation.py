from moex_agent.evaluation import evaluate, score_case

RULE = {"ticker": "SBER", "start": "2024-01-01", "end": "2024-12-31", "strategy": "price_ma",
        "params": {"window": 20, "ma": "sma"}}


def test_wrong_ready_rule_is_dangerous():
    gold = {"status": "ready", "rule": RULE}
    wrong = {"status": "ready", "rule": {**RULE, "params": {"window": 50, "ma": "sma"}}}
    score = score_case(gold, wrong)
    assert score["dangerous"] and not score["correct"] and score["ticker"] and not score["params"]
    assert not score_case(gold, {"status": "clarify", "missing": ["ticker"]})["dangerous"]


def test_clarify_needs_the_right_question():
    gold = {"status": "clarify", "missing": ["ticker"]}
    assert score_case(gold, {"status": "clarify", "missing": ["ticker"]})["correct"]
    assert not score_case(gold, {"status": "clarify", "missing": ["strategy"]})["correct"]


def test_rules_parser_quality_does_not_regress():
    summary, _ = evaluate("rules", "all")
    assert summary["cases"] >= 100
    assert summary["exact_match_pct"] >= 95
    assert summary["dangerous_pct"] <= 2


def test_eval_does_not_silently_substitute_rules(monkeypatch):
    import pytest
    monkeypatch.delenv("MOEX_LLM_BASE_URL", raising=False)
    for mode in ("hybrid", "llm"):
        with pytest.raises(ValueError, match="MOEX_LLM_BASE_URL"):
            evaluate(mode, "challenge")


def test_fallback_is_excluded_from_completed_model_cases(monkeypatch):
    from moex_agent import evaluation, llm
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost")
    monkeypatch.setattr(evaluation, "load", lambda split: [{
        "id": "fixed", "category": "price_ma", "history": ["Сбер SMA 20 за 2024"],
        "split": split, "status": "ready", "rule": RULE,
    }])

    def timeout(*args, **kwargs):
        raise llm.LLMError("timeout")

    monkeypatch.setattr(llm, "chat_json", timeout)
    summary, _ = evaluate("hybrid", "test")
    assert summary["effective_modes"] == {"rules": 1}
    assert summary["llm_failures"] == 1 and summary["exact"]["n"] == 1
    assert summary["completed_in_mode"] == {"n": 0, "N": 0, "pct": None}


def test_challenge_regression():
    summary, rows = evaluate("rules", "challenge")
    assert summary["exact"]["N"] == 50
    assert [r["id"] for r in rows if not r["correct"]] == []
