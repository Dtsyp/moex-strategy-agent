"""Вызов OpenAI-совместимой модели (Ollama, llama.cpp, vLLM, облачные API) с журналом вызовов."""

import json
import logging
import os
import time
from datetime import datetime
from urllib import error, request

from .logs import LOGS

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


def configured():
    return bool(os.environ.get("MOEX_LLM_BASE_URL", "").strip())


def model_name():
    return os.environ.get("MOEX_LLM_MODEL", "qwen2.5:3b")


def _journal(entry):
    LOGS.mkdir(exist_ok=True)
    with (LOGS / "llm.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def chat_json(system, user, schema, purpose, max_tokens=400):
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
    entry = {"time": datetime.now().isoformat(timespec="seconds"), "purpose": purpose,
             "model": model_name(), "input": user}
    started = time.monotonic()
    try:
        req = request.Request(base + "/chat/completions", data=json.dumps(payload).encode(),
                              headers=headers, method="POST")
        with request.urlopen(req, timeout=float(os.environ.get("MOEX_LLM_TIMEOUT", "60"))) as response:
            raw = json.load(response)["choices"][0]["message"]["content"]
        entry["output"] = raw
        result = json.loads(raw)
        entry["status"] = "ok"
        return result
    except (error.URLError, OSError, ValueError, KeyError, IndexError) as exc:
        entry["status"] = "error"
        entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
        log.warning("LLM %s: %s", purpose, entry["error"])
        raise LLMError(f"Модель не ответила: {entry['error']}") from exc
    finally:
        entry["latency_ms"] = round(1000 * (time.monotonic() - started))
        _journal(entry)
