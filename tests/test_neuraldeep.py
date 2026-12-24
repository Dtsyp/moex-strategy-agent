"""NeuralDeep contract tests. All calls use in-memory HTTP replies."""
import io
import json
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from moex_agent import llm
from moex_agent.api import app
from moex_agent.parser import parse

MODEL = "qwen4-35b-a3b-noreason"
KEY = "test-private-marker"
URL = "https://api.neuraldeep.ru/v1"
TEXT = "Сбер, держать пока цена выше SMA 20 за 2025 год"
ANSWER = {"ticker": "SBER", "strategy": "price_ma", "params": {"window": 20, "ma": "sma"},
          "start": "2025-01-01", "end": "2025-12-31", "unsupported": None}


@pytest.fixture(autouse=True)
def configure(monkeypatch):
    monkeypatch.setenv("NEURALDEEP_API_KEY", KEY)


def response(data, model=MODEL):
    return io.BytesIO(json.dumps({"model": model, "choices": [
        {"message": {"content": json.dumps(data)}, "finish_reason": "stop"}]}).encode())


def test_backend_model_and_hybrid():
    c = TestClient(app)
    assert c.get("/health").json()["model"] == MODEL
    with patch.object(llm.request, "urlopen", return_value=response(ANSWER)) as send:
        result = c.post("/v1/parse", json={"history": [TEXT], "mode": "hybrid"}).json()
    assert result["mode"] == "hybrid" and result["status"] == "ready"
    assert result["response_model"] == result["model"] == MODEL
    assert KEY not in str(result)
    req = send.call_args.args[0]
    assert req.full_url == URL + "/chat/completions"
    assert req.get_header("Authorization") == "Bearer " + KEY
    assert "Authorization" not in req.headers
    assert json.loads(req.data)["model"] == MODEL and KEY.encode() not in req.data


@pytest.mark.parametrize("address", ["http://127.0.0.1:1234/v1", "https://api.neuraldeep.ru.example/v1",
                                      "http://api.neuraldeep.ru/v1"])
def test_never_sends_dedicated_key_to_other_endpoint(monkeypatch, address):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", address)
    monkeypatch.setenv("MOEX_LLM_MODEL", "local")
    with patch.object(llm.request, "urlopen", return_value=response(ANSWER)) as send:
        assert parse([TEXT], "hybrid")["model"] == "local"
    req = send.call_args.args[0]
    assert req.full_url == address + "/chat/completions"
    assert not req.has_header("Authorization")


def test_neuraldeep_offline_and_rules(monkeypatch):
    with patch.object(llm.request, "urlopen") as send:
        assert parse([TEXT], "rules")["mode"] == "rules"
        monkeypatch.setenv("NEURALDEEP_API_KEY", "   ")
        assert not llm.configured()
        assert parse([TEXT], "hybrid")["mode"] == "rules"
        send.assert_not_called()


def test_neuraldeep_failure_and_secret_redaction():
    with patch.object(llm.request, "urlopen", side_effect=HTTPError(URL, 429, KEY, None, None)):
        out = parse([TEXT], "hybrid")
    assert out["mode"] == "rules" and out["llm_error"] and KEY not in str(out)
    with patch.object(llm.request, "urlopen", return_value=response(ANSWER, KEY)), patch.object(llm, "journal") as log:
        out = parse([TEXT], "hybrid")
    assert KEY not in str(out) and KEY not in str(log.call_args_list)
