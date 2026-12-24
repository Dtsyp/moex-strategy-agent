"""Вызов OpenAI-совместимой модели (Ollama, llama.cpp, vLLM, облачные API) с журналом вызовов."""

import json
import logging
import math
import os
import re
import time
from collections import deque
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from hashlib import sha256
from threading import Lock
from http.client import HTTPException
from urllib import request
from urllib.error import HTTPError

from .logs import journal

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class ModelRefusal(LLMError):
    """Явный отказ нельзя подменять резервным разбором."""


class InvalidResponse(LLMError):
    """Получен ответ без пригодного структурированного результата."""


class BudgetExceeded(LLMError):
    """Не отправляем запрос, если у веб-сервиса исчерпан лимит."""


_web_budget = ContextVar("web_budget", default=None)


class WebBudget:
    """Общий лимит попыток для одного процесса API. Не доверяем заголовкам клиента."""

    def __init__(self, windows=((60, 10), (10800, 90), (86400, 200)), parallel=2, clock=time.monotonic):
        self._windows = [(duration, maximum, deque()) for duration, maximum in windows]
        self._parallel = parallel
        self._clock = clock
        self._active = 0
        self._lock = Lock()

    @contextmanager
    def bind(self):
        token = _web_budget.set(self)
        try:
            yield
        finally:
            _web_budget.reset(token)

    @contextmanager
    def slot(self):
        with self._lock:
            now = self._clock()
            if self._active >= self._parallel:
                raise BudgetExceeded
            for duration, maximum, calls in self._windows:
                while calls and calls[0] <= now - duration:
                    calls.popleft()
                if len(calls) >= maximum:
                    raise BudgetExceeded
            for _, _, calls in self._windows:
                calls.append(now)
            self._active += 1
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1


MAX_RESPONSE_BYTES = 256 * 1024


class ModelAnswer(dict):
    """Метаданные транспорта не смешиваются с полями, предложенными моделью."""

    def __init__(self, fields, response_model):
        super().__init__(fields)
        self.response_model = response_model


NEURALDEEP_URL = "https://api.neuraldeep.ru/v1"
NEURALDEEP_MODEL = "qwen4-35b-a3b-noreason"


def endpoint():
    """Явный адрес сохраняет выбор LM Studio и других OpenAI-совместимых серверов."""
    explicit = os.environ.get("MOEX_LLM_BASE_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    return NEURALDEEP_URL if os.environ.get("NEURALDEEP_API_KEY", "").strip() else ""


def configured():
    return bool(endpoint())


def model_name():
    default = NEURALDEEP_MODEL if endpoint() == NEURALDEEP_URL else "qwen2.5:3b"
    return os.environ.get("MOEX_LLM_MODEL", "").strip() or default


def _auth_key(base):
    # Не передавать выделенный ключ ни на localhost, ни другому провайдеру.
    if base == NEURALDEEP_URL:
        dedicated = os.environ.get("NEURALDEEP_API_KEY", "").strip()
        if dedicated:
            return dedicated
    return os.environ.get("MOEX_LLM_API_KEY", "").strip()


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


def _decode(response, schema):
    try:
        data = response.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise ValueError("oversize")
        envelope = json.loads(data)
        choice = envelope["choices"][0]
        if choice.get("finish_reason") == "content_filter" or choice["message"].get("refusal"):
            raise ModelRefusal("Модель отказалась обрабатывать запрос.")
        if choice.get("finish_reason") not in (None, "stop"):
            raise ValueError("incomplete")
        content = choice["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("empty content")
        result = json.loads(content)
        _validate(result, schema)
        actual = envelope.get("model")
        if not isinstance(actual, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,159}", actual):
            actual = None
        return ModelAnswer(result, actual)
    except (AttributeError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        raise InvalidResponse("Ответ модели не соответствует ожидаемому формату.") from None


def chat_json(system, user, schema, purpose, max_tokens=400, attempt=1):
    """Отправить запрос и вернуть разобранный JSON-ответ. Любая ошибка - LLMError."""
    base = endpoint()
    if not base:
        raise LLMError("Модель не подключена: задайте NEURALDEEP_API_KEY или MOEX_LLM_BASE_URL.")
    headers = {"Content-Type": "application/json"}
    payload = {
        "model": model_name(), "temperature": 0, "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": purpose, "schema": schema}},
    }
    entry = {"purpose": purpose, "model": model_name(), "attempt": attempt,
             "prompt_sha256": sha256(system.encode()).hexdigest(), "status": "error"}
    started = time.monotonic()
    try:
        timeout = float(os.environ.get("MOEX_LLM_TIMEOUT", "60"))
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout")
        # В LM Studio лимит может включать токены рассуждений.
        if limit := os.environ.get("MOEX_LLM_MAX_TOKENS"):
            payload["max_tokens"] = max(max_tokens, min(int(limit), 16384))
        req = request.Request(base + "/chat/completions", data=json.dumps(payload).encode(),
                              headers=headers, method="POST")
        if key := _auth_key(base):
            req.add_unredirected_header("Authorization", "Bearer " + key)
        budget = _web_budget.get() if base == NEURALDEEP_URL else None
        with budget.slot() if budget else nullcontext():
            with request.urlopen(req, timeout=timeout) as response:
                result = _decode(response, schema)
        if key and key in (result.response_model or ""):
            result.response_model = None
        entry.update(status="ok", response_model=result.response_model)
        return result
    except (InvalidResponse, ModelRefusal, BudgetExceeded) as exc:
        entry["error"] = type(exc).__name__
        raise
    except (HTTPException, OSError, ValueError, OverflowError, TypeError) as exc:
        if isinstance(exc, HTTPError):
            entry["http_status"] = exc.code
            if exc.code == 429:
                entry["error"] = type(exc).__name__
                raise BudgetExceeded from None
        entry["error"] = type(exc).__name__
        log.warning("LLM %s: %s", purpose, entry["error"])
        raise LLMError("Не удалось получить ответ модели. Проверьте подключение и настройки сервера.") from None
    finally:
        entry["latency_ms"] = round(1000 * (time.monotonic() - started))
        journal(**entry)
