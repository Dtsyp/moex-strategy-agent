import io
import json
from unittest.mock import patch

import pytest

from moex_agent import llm

SCHEMA = {"type": "object", "properties": {"focus": {"type": "string", "enum": ["lag"]}},
          "required": ["focus"], "additionalProperties": False}


@pytest.fixture(autouse=True)
def local_config(monkeypatch):
    monkeypatch.setenv("MOEX_LLM_BASE_URL", "http://127.0.0.1:1234/v1/")
    monkeypatch.setenv("MOEX_LLM_MODEL", "configured-alias")
    monkeypatch.setenv("MOEX_LLM_MAX_TOKENS", "4096")
    monkeypatch.setenv("MOEX_LLM_TIMEOUT", "60")


def invoke(data):
    with patch.object(llm.request, "urlopen", return_value=io.BytesIO(data)) as send:
        result = llm.chat_json("system", "user", SCHEMA, "explain")
    req = send.call_args.args[0]
    assert req.full_url == "http://127.0.0.1:1234/v1/chat/completions"
    payload = json.loads(req.data)
    assert payload["response_format"]["json_schema"]["schema"] == SCHEMA
    assert payload["model"] == "configured-alias" and payload["max_tokens"] == 4096
    return result


@pytest.mark.parametrize(("metadata", "expected"), [
    ({}, None), ({"model": "qwen/qwen-27b:4"}, "qwen/qwen-27b:4"), ({"model": "<img src=x>"}, None)
])
def test_model_alias_kept_separate_from_content(metadata, expected):
    result = invoke(json.dumps({**metadata, "choices": [{"finish_reason": "stop",
                                 "message": {"content": '{"focus":"lag"}'}}]}).encode())
    assert result == {"focus": "lag"} and result.response_model == expected


@pytest.mark.parametrize("data", [
    b" " * (llm.MAX_RESPONSE_BYTES + 1) + b'{"choices":[{"message":{"content":"{}"}}]}',
    b'{"choices":[null]}',
    b'{"choices":[{"message":{"content":"null"}}]}',
    b'{"choices":[{"message":{"content":"[1]"}}]}',
    json.dumps({"choices": [{"finish_reason": "length", "message": {"content": '{"focus":"lag"}'}}]}).encode(),
    json.dumps({"choices": [{"message": {"content": '{"focus":"lag","text":"unsafe"}'}}]}).encode(),
])
def test_malformed_output_is_distinct_from_transport_error(data):
    with pytest.raises(llm.InvalidResponse):
        invoke(data)


def test_response_read_bound():
    response = io.BytesIO(b" " * (llm.MAX_RESPONSE_BYTES * 2))
    with pytest.raises(llm.InvalidResponse):
        llm._decode(response, SCHEMA)
    assert response.tell() == llm.MAX_RESPONSE_BYTES + 1


def test_local_discovery_selects_only_unambiguous_qwen(monkeypatch):
    from moex_agent import lm_studio
    monkeypatch.setenv("MOEX_LLM_API_KEY", "test-key")
    data = {"data": [{"id": "qwen-27b"}, {"id": "qwen-embedding"}, {"id": "another"}]}
    with patch.object(llm.request, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())) as get:
        assert lm_studio.configure(1234, None) == "qwen-27b"
    assert get.call_args.args[0].full_url == "http://127.0.0.1:1234/v1/models"
    assert llm.model_name() == "qwen-27b"
    for models in ([], ["qwen1", "qwen2"]):
        with pytest.raises(ValueError):
            lm_studio.choose_model(models, None)
    with pytest.raises(ValueError):
        lm_studio.choose_model(["qwen1"], "absent")
    assert lm_studio.choose_model(["alias"], "alias") == "alias"


@pytest.mark.parametrize("mode", ["hybrid", "llm"])
@pytest.mark.parametrize("choice", [
    {"finish_reason": "stop", "message": {"refusal": "PRIVATE", "content": None}},
    {"finish_reason": "content_filter", "message": {"content": None}},
    {"finish_reason": "content_filter"},
    {"message": {"refusal": "PRIVATE", "content": '{"focus":"lag"}'}},
])
def test_explicit_provider_refusal_never_falls_back_to_ready(choice, mode):
    from moex_agent.parser import parse
    raw = json.dumps({"choices": [choice]}).encode()
    with patch.object(llm.request, "urlopen", return_value=io.BytesIO(raw)) as send:
        result = parse(["Сбер, цена выше SMA 20 за 2025"], mode)
    assert send.call_count == 1
    assert result["status"] == "clarify" and result["missing"] == ["check"]
    assert "rule" not in result and result.get("llm_error")
    assert "PRIVATE" not in str(result)
