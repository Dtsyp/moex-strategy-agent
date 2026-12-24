"""Budget is shared by public endpoints, including corrective model calls."""
import io
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from moex_agent import api, llm

TEXT = "Сбер, цена выше SMA 20 за 2025 год"
RULE = dict(ticker="SBER", start="2025-01-01", end="2025-12-31",
            strategy="price_ma", params=dict(window=20, ma="sma"))


def reply(**fields):
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(fields)}}]}).encode())


def test_one_budget_for_all_attempts_and_routes(monkeypatch):
    monkeypatch.setenv("NEURALDEEP_API_KEY", "fake-key-for-tests")
    monkeypatch.setattr(api, "_budget", llm.WebBudget(windows=((60, 2),), parallel=1))
    c = TestClient(api.app)
    assert c.get("/health").json()["provider"] == "NeuralDeep"

    def draft(mode):
        return c.post("/v1/parse", json={"history": [TEXT], "mode": mode}).json()

    with patch.object(llm.request, "urlopen", side_effect=[
        reply(**{**RULE, "ticker": "GAZP"}, unsupported=None), reply(**RULE, unsupported=None)
    ]) as send:
        assert draft("rules")["mode"] == "rules" and not send.called
        first = draft("hybrid")
        assert first["retried"] and first["rule"] == RULE and send.call_count == 2
        fallback = draft("hybrid")
        assert fallback["limited"] and fallback["mode"] == "rules" and fallback["rule"] == RULE
        strict = draft("llm")
        assert strict["limited"] and strict["status"] == "error" and "rule" not in strict
        result = c.post("/v1/backtest", json={"rule": RULE, "confirmed": True, "use_llm": True}).json()
        assert result["verification"]["status"] == "passed"
        focus = result["explanation"]
        assert focus["limited"] and focus["fallback"] and focus["source"] == "template"
        assert send.call_count == 2

    # Outside HTTP requests an evaluation process does not consume the public budget.
    with patch.object(llm.request, "urlopen", return_value=reply(**RULE, unsupported=None)):
        assert api.parse([TEXT], "hybrid")["mode"] == "hybrid"


def test_limits_are_atomic_and_expire():
    now = [0]
    budget = llm.WebBudget(windows=((60, 2), (300, 3)), parallel=1, clock=lambda: now[0])
    with budget.slot():
        with pytest.raises(llm.BudgetExceeded), budget.slot():
            pytest.fail("concurrent slot")
    with pytest.raises(TimeoutError), budget.slot():
        raise TimeoutError
    with pytest.raises(llm.BudgetExceeded), budget.slot():
        pytest.fail("minute")
    now[0] = 60
    with budget.slot():
        pass
    now[0] = 120
    with pytest.raises(llm.BudgetExceeded), budget.slot():
        pytest.fail("long window")
    now[0] = 300
    with budget.slot():
        pass
