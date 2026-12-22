"""Вызов OpenAI-совместимой модели (Ollama, llama.cpp, vLLM, облачные API) с журналом вызовов."""

import json
import logging
import os
import time
from hashlib import sha256
from urllib import error, request

from .logs import journal

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


def configured():
    return bool(os.environ.get("MOEX_LLM_BASE_URL", "").strip())


def model_name():
    return os.environ.get("MOEX_LLM_MODEL", "qwen2.5:3b")


def _validate(value, schema):
    """Проверить используемое подмножество JSON Schema, даже если сервер его игнорирует."""
    types = {"object": dict, "integer": int, "string": str, "null": type(None)}
    expected = schema["type"]
    names = expected if isinstance(expected, list) else [expected]
    if type(value) not in [types[t] for t in names] or ("enum" in schema and value not in schema["enum"]):
        raise ValueError("Неверный тип или значение поля ответа")
    if isinstance(value, dict):
        properties = schema["properties"]
        if set(schema.get("required", [])) - value.keys() or value.keys() - properties.keys():
            raise ValueError("Неверный набор полей ответа")
        for key, field in value.items():
            _validate(field, properties[key])


def chat_json(system, user, schema, purpose, max_tokens=400, attempt=1):
    """Отправить запрос и вернуть разобранный JSON-ответ. Любая ошибка - LLMError."""
    base = os.environ.get("MOEX_LLM_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise LLMError("Модель не подключена: задайте MOEX_LLM_BASE_URL.")
    headers = {"Content-Type": "application/json"}
    if key := os.environ.get("MOEX_LLM_API_KEY"):
        headers["Authorization"] = "Bearer " + key
    payload = {
        "model": model_name(), "temperature": 0, "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": purpose, "schema": schema}},
    }
    entry = {"purpose": purpose, "model": model_name(), "attempt": attempt,
             "prompt_sha256": sha256(system.encode()).hexdigest(), "status": "error"}
    started = time.monotonic()
    try:
        req = request.Request(base + "/chat/completions", data=json.dumps(payload).encode(),
                              headers=headers, method="POST")
        with request.urlopen(req, timeout=float(os.environ.get("MOEX_LLM_TIMEOUT", "60"))) as response:
            raw = json.load(response)["choices"][0]["message"]["content"]
        result = json.loads(raw)
        _validate(result, schema)
        entry["status"] = "ok"
        return result
    except (error.URLError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        entry["status"] = "error"
        entry["error"] = type(exc).__name__
        log.warning("LLM %s: %s", purpose, entry["error"])
        raise LLMError(f"Модель не ответила: {entry['error']}") from exc
    finally:
        entry["latency_ms"] = round(1000 * (time.monotonic() - started))
        journal(**entry)
