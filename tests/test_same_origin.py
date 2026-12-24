"""The API also serves the UI when browsers cannot reach it from Pages."""
import re

from fastapi.testclient import TestClient

from moex_agent.api import app


def test_public_app_on_api_host():
    client = TestClient(app)
    home = client.get("/")
    assert home.status_code == 200 and home.url.path == "/app/"
    assert 'id="root"' in home.text
    for asset in re.findall(r'(?:src|href)="(\./[^"]+)"', home.text):
        assert client.get(home.url.join(asset)).status_code == 200
    assert "SBER" in client.get("/app/market.json").json()["stocks"]
    assert "date,open" in client.get("/app/data/SBER.csv").text[:80]
    assert client.get("/health").json()["status"] == "ok"
    assert "no-store" in client.get("/health?web=1").headers["cache-control"]
    assert client.get("/docs").status_code == 200
    for path in ("app/.env", "app/src/main.tsx", "app/%2e%2e/README.md",
                 "app/moex_agent/api.py", "app/logs/app.log", "v1/not-found"):
        assert client.get("/" + path).status_code == 404
