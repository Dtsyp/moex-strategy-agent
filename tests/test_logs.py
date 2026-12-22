import io
import json
from unittest.mock import patch

import pytest

from moex_agent import explain, llm, logs, parser, workflow


def response(content):
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())


@pytest.mark.parametrize("bad", ["not-json", "[]", "null", '{"params": []}', '{"strategy": 3}'])
def test_invalid_llm_response_never_reaches_rule(bad, monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost")
    with patch.object(llm.request, "urlopen", return_value=response(bad)):
        result = parser.parse(["Газпром, RSI за 2024"], "llm")
        assert result["status"] == "error"


def test_trace_includes_failure_fallback_and_report_without_raw_user_text(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost")
    monkeypatch.setenv("MOEX_LLM_API_KEY", "private-key-marker")
    logs.setup()
    with logs.trace() as run_id, patch.object(llm.request, "urlopen", side_effect=TimeoutError("private-error")):
        parsed = parser.parse(["секретная-фраза Газпром RSI 2024"], "hybrid")
        assert parsed["mode"] == "rules" and parsed["llm_error"]
        run = workflow.run(parsed["rule"], refresh=False, with_news=False)
        assert explain.explain(run["facts"], use_llm=True)["source"] == "template"
    lines = [line for line in (logs.LOGS / "app.log").read_text(encoding="utf8").splitlines() if run_id in line]
    calls = [line for line in (logs.LOGS / "llm.jsonl").read_text(encoding="utf8").splitlines() if run_id in line]
    for secret in ("секретная-фраза", "private-key-marker", "private-error"):
        assert secret not in "".join(lines + calls)
    assert all(any(f'"stage": "{stage}"' in line for line in lines) for stage in ("parse", "backtest", "explain"))
    assert any('"source": "template"' in line for line in lines)
    assert [json.loads(line)["purpose"] for line in calls] == ["parse_strategy", "explain"]
    for line in calls:
        event = json.loads(line)
        assert event["error"] == "TimeoutError" and event["attempt"] == 1
        assert event["model"] and len(event["prompt_sha256"]) == 64 and event["latency_ms"] >= 0
