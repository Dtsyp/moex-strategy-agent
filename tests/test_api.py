import pytest
from fastapi.testclient import TestClient

from moex_agent import api, data, news, workflow

client = TestClient(api.app)


def test_browser_dialog_to_verified_report():
    history = ["Покупать на пробое максимума за 32 дня, выход на минимуме за 7 дней в 2025 году"]
    draft = client.post("/v1/parse", json={"history": history}).json()
    assert draft["missing"] == ["ticker"]
    parsed = client.post("/v1/parse", json={"history": history + ["Газпром"], "run_id": draft["run_id"]}).json()
    assert parsed["rule"]["params"] == {"entry": 32, "exit": 7}
    body = {"rule": parsed["rule"], "run_id": draft["run_id"]}
    assert client.post("/v1/backtest", json=body).status_code == 422
    result = client.post("/v1/backtest", json={**body, "confirmed": True}).json()
    assert result["verification"]["status"] == "passed" and result["run_id"] == draft["run_id"]
    assert result["explanation"]["text"] and not result["dividends"]
    assert result["facts"]["sessions"] == len(result["strategy"]["equity"])


@pytest.mark.parametrize("key,value", [("cash", -1), ("fee", 2), ("slippage", -.05), ("confirmed", False)])
def test_invalid_calculation(key, value):
    rule = client.post("/v1/parse", json={"history": ["МТС RSI 2024"]}).json()["rule"]
    assert client.post("/v1/backtest", json={"confirmed": True, "rule": rule, key: value}).status_code == 422


def test_failed_check_hides_numbers(monkeypatch):
    rule = client.post("/v1/parse", json={"history": ["МТС RSI 2024"]}).json()["rule"]
    monkeypatch.setattr(workflow, "verify", lambda *a: {"status": "failed"})
    r = client.post("/v1/backtest", json={"confirmed": True, "rule": rule})
    assert r.status_code == 409 and "facts" not in r.json()


def test_offline_quotes_and_cors(monkeypatch):
    monkeypatch.setattr(data, "update_cache", lambda *a: pytest.fail("unexpected refresh"))
    monkeypatch.setattr(api, "_checked", {"SBER": float("inf")})
    r = client.get("/v1/quotes/SBER", headers={"Origin": "https://dtsyp.github.io"})
    assert r.headers["access-control-allow-origin"] == "https://dtsyp.github.io" and r.json()[-1]["close"] > 0
    assert client.get("/v1/quotes/UNKNOWN").status_code == 404


def test_news_sources(monkeypatch):
    fake = {"date": "2024-09-02", "source": "Источник", "link": "https://example.org"}
    monkeypatch.setattr(news, "headlines", lambda *a: [fake, {**fake, "date": "2024-09-06"}, {**fake, "source": ""}])
    assert client.get("/v1/news/SBER/2024-09-01", params={"run_id": "a"*32}).json() == [fake]


def test_api_dividends_opt_in():
    draft = client.post("/v1/parse", json={"history": ["Сбер, купить и держать с дивидендами в 2024 году"]}).json()
    assert draft["include_dividends"]
    body = dict(rule=draft["rule"], confirmed=True)
    plain = client.post("/v1/backtest", json=body).json()
    total = client.post("/v1/backtest", json={**body, "include_dividends": True}).json()
    assert total["dividends"] and not plain["dividends"]
    for key in ("strategy", "buy_hold"):
        assert total[key]["fills"] == plain[key]["fills"]
        extra = total[key]["metrics"]["final_equity"] - plain[key]["metrics"]["final_equity"]
        assert extra == pytest.approx(total[key]["fills"][0]["qty"] * 33.3)
    assert total["verification"]["status"] == "passed"
    assert "дивиденды" in total["explanation"]["text"]
