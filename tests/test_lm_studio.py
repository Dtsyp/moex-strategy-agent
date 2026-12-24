"""Loopback OpenAI contract test. No real model or remote API is used."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from moex_agent import evaluation, lm_studio


def test_local_check_uses_discovered_id_and_persists_rendered_reports(tmp_path, monkeypatch):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def reply(self, data):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self):
            assert self.path == "/v1/models"
            self.reply({"data": [{"id": "qwen-local"}]})

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert body["model"] == "qwen-local"
            task = body["response_format"]["json_schema"]["name"]
            requests.append(task)
            answer = {"focus": "comparison"} if task == "explain" else {
                "strategy": "price_ma", "params": {"ma": "sma", "window": 20}, "ticker": "SBER",
                "start": "2025-01-01", "end": "2025-12-31", "unsupported": None,
            }
            self.reply({"model": "test-provider", "choices": [{"message": {"content": json.dumps(answer)}}]})

    monkeypatch.setattr(evaluation, "RESULTS", tmp_path)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    for key in ("MOEX_LLM_API_KEY", "MOEX_LLM_MODEL", "MOEX_LLM_BASE_URL", "MOEX_LLM_MAX_TOKENS"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    with HTTPServer(("127.0.0.1", 0), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            monkeypatch.setattr(sys, "argv", ["lm_studio", "--port", str(server.server_port)])
            lm_studio.main()
        finally:
            server.shutdown()
            worker.join()
    assert requests == ["parse_strategy"] + ["explain"] * 12
    saved = json.loads((tmp_path / "lm-studio.json").read_text(encoding="utf-8"))
    assert saved["summary"]["probe"]["matched"]
    assert saved["summary"]["probe"]["result"]["response_model"] == "test-provider"
    assert all(row["source"] == "llm" and row["text"] for row in saved["cases"])
