"""Проверка прогона с провайдером без обращений к внешним сервисам."""
import io
import json
from unittest.mock import patch

import pytest

from moex_agent import evaluation, llm, neuraldeep


def test_requires_key_and_cloud_endpoint(monkeypatch):
    with patch.object(llm.request, "urlopen") as send:
        with pytest.raises(SystemExit, match="NEURALDEEP_API_KEY"):
            neuraldeep.main()
        monkeypatch.setenv("NEURALDEEP_API_KEY", "example-key")
        monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://localhost:1234/v1")
        with pytest.raises(SystemExit, match="MOEX_LLM_BASE_URL"):
            neuraldeep.main()
        send.assert_not_called()


def test_cloud_workflow(monkeypatch, tmp_path):
    monkeypatch.setattr(evaluation, "RESULTS", tmp_path)
    monkeypatch.setenv("NEURALDEEP_API_KEY", "example-key")
    monkeypatch.setenv("MOEX_LLM_MODEL", "chosen-model")
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "https://api.neuraldeep.ru/v1/")
    calls = []

    def reply(req, timeout):
        assert req.full_url == "https://api.neuraldeep.ru/v1/chat/completions"
        assert req.get_header("Authorization") == "Bearer example-key"
        payload = json.loads(req.data)
        assert payload["model"] == "chosen-model"
        task = payload["response_format"]["json_schema"]["name"]
        calls.append(task)
        answer = {"focus": "comparison"} if task == "explain" else {
            "strategy": "price_ma", "params": {"ma": "sma", "window": 20}, "ticker": "SBER",
            "start": "2025-01-01", "end": "2025-12-31", "unsupported": None,
        }
        return io.BytesIO(json.dumps({"model": "actual-model", "choices": [
            {"message": {"content": json.dumps(answer)}}]}).encode())

    with patch.object(llm.request, "urlopen", side_effect=reply):
        neuraldeep.main()
    assert calls == ["parse_strategy"] + ["explain"] * 12
    result = (tmp_path / "neuraldeep.json").read_text(encoding="utf-8")
    assert "example-key" not in result
    summary = json.loads(result)["summary"]
    assert summary["provider"] == "neuraldeep" and summary["probe"]["matched"]
    assert summary["response_models"] == {"actual-model": 12}
    assert summary["fallbacks"] == 0
    assert not (tmp_path / "lm-studio.json").exists()
