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
