import json
from pathlib import Path

from fastapi.testclient import TestClient

from moex_agent.api import app


def test_market_includes_current_public_server_metadata(monkeypatch):
    monkeypatch.setenv("NEURALDEEP_API_KEY", "fake-secret-for-test")
    monkeypatch.delenv("MOEX_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("MOEX_LLM_MODEL", raising=False)
    c = TestClient(app)
    market = c.get("/app/market.json")
    assert market.status_code == 200 and "SBER" in market.json()["stocks"]
    assert "no-store" in market.headers["cache-control"]
    info = market.json()["runtime"]
    assert info == c.get("/health").json() == c.get("/v1/runtime").json()
    assert set(info) == {"status", "model", "today", "provider", "version"}
    assert info["provider"] == "NeuralDeep" and info["status"] == "ok"
    assert "fake-secret-for-test" not in market.text
    monkeypatch.delenv("NEURALDEEP_API_KEY")
    assert c.get("/app/market.json").json()["runtime"]["model"] is None
    assert "runtime" not in json.loads(
        (Path(__file__).parents[1] / "frontend/site/market.json").read_text())
