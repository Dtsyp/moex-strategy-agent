"""Russian text to a bounded rule. No market data, code execution or orders here."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib import error, request
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "Qwen2.5-1.5B-Instruct-Q4_K_M"
FIELDS = ("symbol", "period", "kind", "window", "on_equal", "condition")
REASONS = (*FIELDS, "crossing", "short", "indicator", "multiple_symbols")
QUESTIONS = {
    "symbol": "Какую бумагу проверяем?",
    "period": "Какой полный период нужно проверить?",
    "kind": "Имеется в виду простая скользящая средняя (SMA)?",
    "window": "За сколько торговых сессий считать среднюю?",
    "on_equal": "При равенстве тоже выходим в деньги?",
    "condition": "Как меняется позиция при закрытии выше, ниже и точно на средней?",
}
RULE_KEYS = {"symbol", "from", "to", "kind", "window", "on_equal"}


def digest(value):
    material = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(material.encode()).hexdigest()


def scope():
    data = json.loads((ROOT / "configs/scope.json").read_text(encoding="utf8"))
    return {key: data[key] for key in ("symbols", "from", "to", "windows")}


def schema(area):
    """Grammar supplied to local inference; the Python validator is authoritative."""
    def obj(properties):
        return {"type": "object", "properties": properties, "required": list(properties),
                "additionalProperties": False}

    rule = obj({"symbol": {"enum": area["symbols"]}, "from": {"const": area["from"]},
                "to": {"const": area["to"]}, "kind": {"const": "close_above_sma"},
                "window": {"enum": area["windows"]}, "on_equal": {"const": "cash"}})
    return {"oneOf": [
        obj({"status": {"const": "ready"}, "rule": rule}),
        obj({"status": {"const": "clarify"},
             "missing": {"type": "array", "items": {"enum": list(FIELDS)}, "minItems": 1},
             "question": {"type": "string"}}),
        obj({"status": {"const": "unsupported"}, "reason": {"enum": list(REASONS)}}),
    ]}


def validate(reply, area):
    if not isinstance(reply, dict):
        raise ValueError("Ожидается JSON-объект")
    status = reply.get("status")
    if status == "ready" and set(reply) == {"status", "rule"}:
        r = reply["rule"]
        if (isinstance(r, dict) and set(r) == RULE_KEYS and
                r["symbol"] in area["symbols"] and r["from"] == area["from"] and
                r["to"] == area["to"] and type(r["window"]) is int and
                r["window"] in area["windows"] and r["on_equal"] == "cash" and
                r["kind"] == "close_above_sma"):
            return reply
    if status == "clarify" and set(reply) == {"status", "missing", "question"}:
        m = reply["missing"]
        if (type(m) is list and m and all(type(x) is str and x in FIELDS for x in m)
                and len(set(m)) == len(m) and isinstance(reply["question"], str)
                and reply["question"].strip()):
            return reply
    if status == "unsupported" and set(reply) == {"status", "reason"} and reply["reason"] in REASONS:
        return reply
    raise ValueError("Ответ нарушает схему или выходит за подтверждённую область")


def _clarify(missing):
    return {"status": "clarify", "missing": missing,
            "question": " ".join(QUESTIONS[key] for key in missing)}


def _rule(symbol, window, area):
    return {"status": "ready", "rule": {"symbol": symbol, "from": area["from"],
            "to": area["to"], "kind": "close_above_sma", "window": window, "on_equal": "cash"}}


def _template(history, area):
    """Explicit grammar baseline. Unknown phrasing abstains instead of inventing a field."""
    text = " ".join(" ".join(history).lower().replace("ё", "е").split()).strip()
    for token, why in [(r"пересеч|пересек", "crossing"), (r"шорт|коротк\w* позици", "short"),
                       (r"\brsi\b|\bema\b|экспоненциальн", "indicator"),
                       (r"\blkoh\b|лукойл", "symbol")]:
        if re.search(token, text):
            return {"status": "unsupported", "reason": why}
    symbol_names = {"сбер": "SBER", "сбербанк": "SBER", "sber": "SBER",
                    "газпром": "GAZP", "gazp": "GAZP"}
    # Both multi-turn examples are in this grammar; extra qualifiers invalidate it.
    grammar = (r"за февраль и март 2024 (?:держи|держать|держу) "
               r"(?:(сбербанк|сбер|sber|газпром|gazp)[, ]+)?пока "
               r"(?:цена закрытия|закрытие) (?:строго )?выше "
               r"(?:простой скользящей средней|sma)(?:\s*\(?(\d+)\)?)?"
               r"(?:\s+за (\d+) (?:торговых )?(?:сессий|дней))?"
               r"(,? иначе (?:деньги|в деньги|выхожу в деньги))?[.!]?"
               r"(?: окно средней [—-] (\d+) торговы[хе] сесси[ий]+[.!]?)?")
    match = re.fullmatch(grammar, text)
    if not match:
        return {"status": "abstain", "reason": "Ввод вне грамматики шаблона"}
    symbol, n1, n2, cash, n3 = match.groups()
    windows = {int(n) for n in (n1, n2, n3) if n}
    if len(windows) > 1:
        return _clarify(["window"])
    window = next(iter(windows), None)
    symbol = symbol_names.get(symbol)
    if symbol and symbol not in area["symbols"]:
        return {"status": "unsupported", "reason": "symbol"}
    if window is not None and window not in area["windows"]:
        return {"status": "unsupported", "reason": "window"}
    if (area["from"], area["to"]) != ("2024-02-01", "2024-03-31"):
        return {"status": "unsupported", "reason": "period"}
    missing = [key for key, value in [("symbol", symbol), ("window", window), ("on_equal", cash)]
               if value is None]
    return _clarify(missing) if missing else _rule(symbol, window, area)


def _guard_ready(history, proposal, area):
    """Require textual evidence for an executable proposal; never promote a refusal to ready."""
    if proposal["status"] != "ready":
        return proposal
    rule = proposal["rule"]
    text = " ".join(history).casefold().replace("ё", "е")
    for pattern, code in [
        (r"пересеч|пересек|перес[её]к", "crossing"),
        (r"шорт|коротк\w* позици", "short"),
        (r"\brsi\b|\bema\b|экспоненциальн|взвешенн", "indicator"),
        (r"при равенств[^.!?]{0,40}(?:ничего не дел|сохран|остав|прежн)", "on_equal"),
        (r"лукойл|яндекс|(?:\blkoh\b|\bydex\b)", "symbol"),
        (r"внутридн|внутри дня|часов(?:ые|ой|ых)|минутн|недельн", "condition"),
        (r"(?:купи|покупа\w*|входи|держи)[^,.;!?]{0,65}ниже|(?:продай|продава\w*|выхожу)[^,.;!?]{0,55}выше", "condition"),
        (r"стоп[- ]?лосс|тейк[- ]?профит|кредитн\w* плеч|добав\w* позици", "condition"),
    ]:
        if re.search(pattern, text):
            return {"status": "unsupported", "reason": code}

    aliases = {"SBER": r"\bsber\b|сбер", "GAZP": r"\bgazp\b|газпром"}
    tickers = {s for s, pattern in aliases.items() if re.search(pattern, text)}
    # Unknown upper-case Latin tickers cannot be silently changed to a known stock.
    explicit_names = set(re.findall(r"\b[A-Z]{3,7}\b", " ".join(history)))
    if explicit_names - set(area["symbols"]) - {"SMA", "TQBR", "RUB"}:
        return {"status": "unsupported", "reason": "symbol"}
    if len(tickers) > 1:
        return {"status": "unsupported", "reason": "multiple_symbols"}
    missing = []
    if tickers != {rule["symbol"]}:
        missing.append("symbol")
    dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text)
    years = set(re.findall(r"\b20\d{2}\b", text))
    named_period = (("феврал" in text and "март" in text) and
                    (area["from"], area["to"]) == ("2024-02-01", "2024-03-31"))
    extra_month = re.search(r"\b(?:январ|апрел|ма[йяе]\b|июн|июл|август|сентябр|октябр|ноябр|декабр)", text)
    if years - {area["from"][:4], area["to"][:4]} or extra_month:
        return {"status": "unsupported", "reason": "period"}
    if dates and set(dates) - {area["from"], area["to"]}:
        return {"status": "unsupported", "reason": "period"}
    month_days = re.findall(r"\b(\d{1,2})[ -]+(феврал|март)", text)
    if any((month == "феврал" and int(day) != 1) or
           (month == "март" and int(day) != 31) for day, month in month_days):
        return {"status": "unsupported", "reason": "period"}
    if not years or not ((set(dates) == {area["from"], area["to"]}) or named_period):
        missing.append("period")
    if not re.search(r"\bsma\b|прост\w*[^.!?]{0,30}средн|средн\w*[^.!?]{0,25}прост", text):
        missing.append("kind")
    undated = re.sub(r"\d{4}-\d{2}-\d{2}|\b20\d{2}\b|\b\d{1,2}[ -]+(?:феврал|март)\w*", " ", text)
    numeric = {int(v) for v in re.findall(r"(?<!\d)\d{1,3}(?!\d)", undated)}
    for n, pattern in [(2, r"\b(?:два|две|двух|двумя)"), (5, r"\bпят(?:ь|и|ью)"),
                       (10, r"\bдесят(?:ь|и|ью)")]:
        if re.search(pattern, undated):
            numeric.add(n)
    if numeric - set(area["windows"]):
        return {"status": "unsupported", "reason": "window"}
    if numeric != {rule["window"]}:
        missing.append("window")
    cash = r"деньг|денеж|вне (?:рынка|позиции)|выход|выхо[дж]|прода|без (?:акци|позици)|кеш|закрыва"
    otherwise = rf"(?:иначе|остальн\w* случа|прочих случа|при равенств|равн[аоы]? средн)[^.!?]{{0,65}}(?:{cash})"
    if not re.search(otherwise, text):
        missing.append("on_equal")
    if not all(re.search(pattern, text) for pattern in
               (r"закры|close", r"выше|превыш|больше", r"держ|куп|покуп|лонг|в позици|в акци|вхож|покупа|владе|остаюсь")):
        missing.append("condition")
    return _clarify(missing) if missing else proposal


def _prompt(area):
    base = (ROOT / "prompts/parse.txt").read_text(encoding="utf8")
    return base + "\nCurrent scope (authoritative): " + json.dumps(area, ensure_ascii=False, sort_keys=True)


def record_path(history, model, prompt_hash, schema_hash):
    key = digest([history, model, prompt_hash, schema_hash])
    return ROOT / "examples/recordings" / (key + ".json")


def _remote(history, model, prompt, grammar):
    base = os.environ.get("MOEX_LLM_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise RuntimeError("Задайте MOEX_LLM_BASE_URL для OpenAI-совместимого API")
    headers = {"Content-Type": "application/json"}
    if secret := os.environ.get("MOEX_LLM_API_KEY"):
        headers["Authorization"] = "Bearer " + secret
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps({"user_turns": history}, ensure_ascii=False)}]
    payload = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 230,
               "response_format": {"type": "json_schema", "json_schema": {
                   "name": "strategy_parse", "schema": grammar}}}
    req = request.Request(base + "/chat/completions", data=json.dumps(payload).encode(),
                          headers=headers, method="POST")
    with request.urlopen(req, timeout=float(os.environ.get("MOEX_LLM_TIMEOUT", "30"))) as res:
        envelope = json.load(res)
    return envelope["choices"][0]["message"]["content"], envelope.get("model", model)


def parse(history, mode="template"):
    started = time.monotonic()
    area = scope()
    prompt = _prompt(area)
    grammar = schema(area)
    model = os.environ.get("MOEX_LLM_MODEL", DEFAULT_MODEL) if mode != "template" else "template-v1"
    meta = {"mode": mode, "model": model, "prompt_hash": hashlib.sha256(prompt.encode()).hexdigest(),
            "schema_hash": digest(grammar), "run_id": uuid4().hex, "attempts": 0, "attempts_log": [],
            "raw": None}

    def finish(result):
        return {**result, **meta, "latency_ms": round((time.monotonic() - started) * 1000)}

    if (not isinstance(history, list) or not history or len(history) > 12
            or any(type(x) is not str or not x.strip() for x in history)
            or sum(map(len, history)) > 16000):
        return finish({"status": "error", "error": "Ожидается от 1 до 12 непустых реплик до 16 000 символов суммарно"})
    if mode == "template":
        result = _template(history, area)
        if result["status"] != "abstain":
            validate(result, area)
        return finish(result)
    if mode == "replay":
        path = record_path(history, model, meta["prompt_hash"], meta["schema_hash"])
        try:
            saved = json.loads(path.read_text(encoding="utf8"))
            if (saved["history"] != history or saved["model"] != model or saved["mode"] != "live"
                    or saved["prompt_hash"] != meta["prompt_hash"] or saved["schema_hash"] != meta["schema_hash"]):
                raise ValueError("Запись не соответствует тексту или версии")
            meta["raw"] = saved["raw"]
            provider = validate(json.loads(meta["raw"]), area)
            result = _guard_ready(history, provider, area)
            meta["validated_provider"] = provider
            meta["guard_applied"] = result != provider
            meta["source_run_id"] = saved["run_id"]
            return finish(result)
        except (OSError, KeyError, TypeError, ValueError):
            return finish({"status": "error", "error": "Для точной истории, модели и версии нет подходящей записи"})
    if mode != "live":
        return finish({"status": "error", "error": "Неизвестный режим разбора"})
    if not os.environ.get("MOEX_LLM_BASE_URL"):
        return finish({"status": "error", "error": "MOEX_LLM_BASE_URL не задан", "error_type": "not_configured"})
    for i in range(2):
        meta["attempts"] += 1
        entry = {"attempt": i + 1}
        meta["attempts_log"].append(entry)
        try:
            meta["raw"] = None
            raw, reported = _remote(history, model, prompt, grammar)
            meta["raw"] = entry["raw"] = raw
            entry["reported_model"] = reported
            provider = validate(json.loads(raw), area)
            result = _guard_ready(history, provider, area)
            meta["validated_provider"] = provider
            meta["guard_applied"] = result != provider
            return finish(result)
        except error.HTTPError as exc:
            entry["error"] = f"HTTP {exc.code}"
            if exc.code not in (408, 429, 500, 502, 503, 504):
                break
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            entry["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return finish({"status": "error", "error": meta["attempts_log"][-1]["error"], "error_type": "provider_or_schema"})
