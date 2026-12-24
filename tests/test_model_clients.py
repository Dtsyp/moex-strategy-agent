"""Client contracts are exercised offline, including configured model paths."""
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from moex_agent import api, cli, explain, llm, news

TEXT = "Сбер, цена выше SMA 20 в 2024"
MODEL = "qwen-local-alias"
RESPONSE = "vendor/qwen"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("MOEX_LLM_MODEL", MODEL)
    calls = []

    def reply(system, user, schema, purpose, **kwargs):
        calls.append(purpose)
        fields = ({"focus": "comparison"} if purpose == "explain" else
                  {"ticker": "SBER", "strategy": "price_ma", "params": {"window": 20, "ma": "sma"},
                   "start": "2024-01-01", "end": "2024-12-31", "unsupported": None})
        return llm.ModelAnswer(fields, RESPONSE)

    monkeypatch.setattr(llm, "chat_json", reply)
    return calls


def test_api_keeps_defaults_and_only_returns_public_fields(configured, monkeypatch):
    client = TestClient(api.app)
    assert client.get("/health").json()["model"] == MODEL
    initial = client.post("/v1/parse", json={"history": [TEXT]}).json()
    assert initial["mode"] == "rules" and "model" not in initial
    body = {"confirmed": True, "rule": initial["rule"]}
    assert client.post("/v1/backtest", json=body).json()["explanation"]["source"] == "template"
    assert not configured
    draft = client.post("/v1/parse", json={"history": [TEXT], "mode": "hybrid"}).json()
    assert draft["model"] == MODEL and draft["response_model"] == RESPONSE
    body["use_llm"] = True
    out = client.post("/v1/backtest", json=body).json()["explanation"]
    assert out["focus"] == "comparison" and out["source"] == "llm" and not out["fallback"]
    assert out["model"] == MODEL and out["response_model"] == RESPONSE
    assert "problems" not in out
    monkeypatch.setattr(explain, "explain", lambda *a, **kw: {
        "text": "Проверено", "source": "template", "fallback": True, "retried": True,
        "rejected": "PRIVATE", "problems": ["PRIVATE"]})
    fallback = client.post("/v1/backtest", json=body).json()["explanation"]
    assert fallback == {"text": "Проверено", "source": "template", "fallback": True, "retried": True}


def test_cli_and_streamlit_labels_distinguish_failure_and_guard():
    assert "без вызова" in cli.parse_label({"mode": "rules", "status": "unsupported"})
    fallback = cli.parse_label({"mode": "rules", "llm_error": "PRIVATE"})
    assert "резервный" in fallback and "PRIVATE" not in fallback
    assert "резервный" in cli.explanation_label({"source": "template", "fallback": True})
    assert "LLM" in cli.explanation_label({"source": "llm"})
    assert "Шаблон" in cli.explanation_label({"source": "template"})


def test_configured_streamlit_uses_hybrid_and_clears_previous_report(configured, monkeypatch):
    monkeypatch.setattr(news, "attach", lambda ticker, moves: [{**move, "news": []} for move in moves])
    app = AppTest.from_file("app.py", default_timeout=60).run()
    assert app.radio(key="parse_mode").value == "hybrid"
    app.toggle(key="llm_explain").set_value(True).run()
    app.text_area(key="request").input(TEXT)
    next(b for b in app.button if b.label == "Разобрать").click().run()
    assert not app.exception
    assert any(MODEL in c.value and RESPONSE in c.value for c in app.caption)
    next(b for b in app.button if b.label == "Запустить проверку").click().run()
    assert not app.exception
    assert any("выбрала тему" in c.value and RESPONSE in c.value for c in app.caption)
    assert configured == ["parse_strategy", "explain"]
    app.radio(key="parse_mode").set_value("rules").run()
    assert not app.metric and not app.session_state.result and not app.session_state.parsed


def test_cli_reports_only_completed_calls_and_opt_in(configured, capsys):
    assert cli.main([TEXT, "--yes", "--no-news", "--explain-llm"]) == 0
    out = capsys.readouterr().out
    assert "выбрала тему" in out and RESPONSE in out and MODEL in out
    assert configured == ["parse_strategy", "explain"]
    assert cli.main([TEXT, "--yes", "--no-news", "--mode", "rules"]) == 0
    out = capsys.readouterr().out
    assert "без вызова" in out and "Шаблон" in out and RESPONSE not in out and MODEL not in out
    assert configured == ["parse_strategy", "explain"]
