"""Объяснение отчёта: шаблон или LLM, всегда с проверкой на галлюцинации."""

from __future__ import annotations

import json
import os
import re
from hashlib import sha256
from pathlib import Path
from urllib import error, request

from .report_facts import DISCLAIMER

ROOT = Path(__file__).resolve().parents[1]
PROMPT_PATH = ROOT / "prompts" / "explain.txt"
DEFAULT_MODEL = "Qwen2.5-1.5B-Instruct-Q4_K_M"

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_CAUSAL = re.compile(
    r"\b(из-за|поэтому|вызвал[аио]?|привёл[аио]?|причина|благодаря)\b",
    re.IGNORECASE,
)
_ADVICE = re.compile(
    r"\b(покупай|продавай|рекомендую|рекомендуем|рекомендуется|стоит вложить|"
    r"гарантирует|гарантируют|гарантированный доход)\b",
    re.IGNORECASE,
)
_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string", "minLength": 40}},
    "required": ["text"],
    "additionalProperties": False,
}


def _fmt(value):
    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _add_number(values, raw):
    value = float(raw)
    rounded = round(value, 3)
    values.add(value)
    values.add(rounded)
    # В тексте для опережения пишем модуль отставания: «на 13,556 п.п».
    values.add(abs(value))
    values.add(abs(rounded))


def _allowed_numbers(facts):
    values = {
        facts["rule"]["window"],
        facts["summary"]["closed_trades"],
        facts["summary"]["fills"],
        facts["summary"]["sessions"],
    }
    for key in (
        "strategy_return_pct",
        "buy_hold_return_pct",
        "lag_vs_buy_hold_pp",
        "strategy_max_drawdown_pct",
        "buy_hold_max_drawdown_pct",
    ):
        _add_number(values, facts["summary"][key])
    for spot in facts["weak_spots"]:
        for key in ("drawdown_pct", "lag_growth_pp", "lag_at_end_pp", "sessions"):
            if key in spot and spot[key] is not None:
                _add_number(values, spot[key])
    for move in facts["large_moves"]:
        _add_number(values, move["move_pct"])
    return values


def _allowed_dates(facts):
    dates = {facts["rule"]["from"], facts["rule"]["to"]}
    for spot in facts["weak_spots"]:
        for key in ("start", "end", "recovery_date"):
            if spot.get(key):
                dates.add(spot[key])
    for move in facts["large_moves"]:
        dates.add(move["date"])
    return dates


def _normalize_number(token):
    return float(token.replace(",", "."))


def prompt_text():
    return PROMPT_PATH.read_text(encoding="utf-8")


def prompt_hash():
    return sha256(prompt_text().encode("utf-8")).hexdigest()


def facts_for_model(facts):
    """Компактный JSON для модели: без лишних рядов и без сырых кривых."""
    return {
        "rule": facts["rule"],
        "verification_status": facts["verification_status"],
        "summary": facts["summary"],
        "weak_spots": facts["weak_spots"],
        "large_moves": [
            {"date": item["date"], "move_pct": item["move_pct"]}
            for item in facts["large_moves"]
        ],
        "news_note": facts["news"]["note"],
        "disclaimer": facts["disclaimer"],
    }


def validate_explanation(text, facts):
    """Проверить текст на чужие числа, даты, причинность и советы."""
    problems = []
    if not isinstance(text, str) or len(text.strip()) < 40:
        return {"ok": False, "problems": ["empty_or_short"]}
    if DISCLAIMER not in text and facts["disclaimer"] not in text:
        problems.append("missing_disclaimer")
    if _CAUSAL.search(text):
        problems.append("causal_language")
    if _ADVICE.search(text):
        problems.append("investment_advice")
    symbol = facts["rule"]["symbol"]
    others = {"SBER", "GAZP"} - {symbol}
    for other in others:
        if re.search(rf"\b{other}\b", text):
            problems.append(f"wrong_symbol:{other}")
    allowed_dates = _allowed_dates(facts)
    for day in _ISO_DATE.findall(text):
        if day not in allowed_dates:
            problems.append(f"unknown_date:{day}")
    scrubbed = _ISO_DATE.sub(" ", text)
    allowed = _allowed_numbers(facts)
    for token in _NUMBER.findall(scrubbed):
        if re.fullmatch(r"\d{4}", token) or re.fullmatch(r"\d{1,2}", token):
            continue
        value = _normalize_number(token)
        if not any(abs(value - item) <= 0.0015 for item in allowed):
            problems.append(f"unknown_number:{token}")
    return {"ok": not problems, "problems": problems}


def _template_body(facts):
    rule = facts["rule"]
    summary = facts["summary"]
    paragraphs = []
    lag = summary["lag_vs_buy_hold_pp"]
    if lag > 0:
        relation = f"отстала от удержания на {_fmt(lag)} п.п"
    elif lag < 0:
        relation = f"опередила удержание на {_fmt(abs(lag))} п.п"
    else:
        relation = "совпала с удержанием по итоговой доходности"
    paragraphs.append(
        f"Правило: держать {rule['symbol']}, пока закрытие строго выше SMA({rule['window']}), "
        f"иначе деньги. Период {rule['from']} - {rule['to']}. "
        f"Стратегия дала {_fmt(summary['strategy_return_pct'])}%, "
        f"удержание той же акции - {_fmt(summary['buy_hold_return_pct'])}%. "
        f"На {summary['sessions']} сессиях стратегия {relation}."
    )
    paragraphs.append(
        f"Закрытых сделок: {summary['closed_trades']}, исполнений: {summary['fills']}. "
        f"Максимальная просадка стратегии: {_fmt(summary['strategy_max_drawdown_pct'])}%, "
        f"удержания: {_fmt(summary['buy_hold_max_drawdown_pct'])}%."
    )
    for spot in facts["weak_spots"]:
        if spot["kind"] == "max_drawdown":
            recovery = spot.get("recovery_date") or "до конца периода не восстановлена"
            paragraphs.append(
                f"Слабое место по просадке: с {spot['start']} по {spot['end']} "
                f"капитал стратегии снижался на {_fmt(spot['drawdown_pct'])}%. "
                f"Восстановление: {recovery}."
            )
        elif spot["kind"] == "lag_vs_buy_hold":
            paragraphs.append(
                f"Слабое место против удержания: с {spot['start']} по {spot['end']} "
                f"отставание выросло на {_fmt(spot['lag_growth_pp'])} п.п. "
                f"К концу этого окна отставание составляло {_fmt(spot['lag_at_end_pp'])} п.п."
            )
    if facts["large_moves"]:
        bits = [
            f"{item['date']} ({_fmt(item['move_pct'])}%)"
            for item in facts["large_moves"][:3]
        ]
        paragraphs.append(
            "Крупные движения цены по закрытию: " + "; ".join(bits) + ". "
            + facts["news"]["note"]
        )
    else:
        paragraphs.append(facts["news"]["note"])
    if facts["verification_status"] != "passed":
        paragraphs.insert(
            0,
            "Независимая сверка не пройдена. Цифры ниже нельзя считать подтверждёнными "
            "до устранения расхождения."
        )
    else:
        paragraphs.append("Независимая сверка двух расчётов пройдена.")
    paragraphs.append(facts["disclaimer"])
    return "\n\n".join(paragraphs)


def render_template_explanation(facts):
    text = _template_body(facts)
    check = validate_explanation(text, facts)
    return {
        "mode": "template_facts",
        "text": text,
        "validation": check,
        "facts_version": facts["version"],
        "prompt_hash": prompt_hash(),
        "fallback": False,
    }


def _parse_model_payload(raw):
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
        raise ValueError("Модель должна вернуть JSON с полем text")
    return payload["text"].strip()


def _remote_explain(facts, model):
    base = os.environ.get("MOEX_LLM_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise RuntimeError("Задайте MOEX_LLM_BASE_URL для OpenAI-совместимого API")
    headers = {"Content-Type": "application/json"}
    if secret := os.environ.get("MOEX_LLM_API_KEY"):
        headers["Authorization"] = "Bearer " + secret
    user = json.dumps({"report_facts": facts_for_model(facts)}, ensure_ascii=False)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt_text()},
            {"role": "user", "content": user},
        ],
        "temperature": 0,
        "max_tokens": 450,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "strategy_explain", "schema": _SCHEMA},
        },
    }
    req = request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    with request.urlopen(req, timeout=float(os.environ.get("MOEX_LLM_TIMEOUT", "30"))) as res:
        envelope = json.load(res)
    raw = envelope["choices"][0]["message"]["content"]
    return raw, envelope.get("model", model)


def render_llm_explanation(facts, *, raw_text=None, model=None):
    """
    Построить объяснение через LLM или сырой ответ.
    При любой ошибке или провале validate_explanation возвращает шаблон.
    """
    template = render_template_explanation(facts)
    model = model or os.environ.get("MOEX_LLM_MODEL", DEFAULT_MODEL)
    attempt = {"model": model, "prompt_hash": prompt_hash(), "rejected": False}
    try:
        if raw_text is None:
            raw_text, reported = _remote_explain(facts, model)
            attempt["reported_model"] = reported
        attempt["raw"] = raw_text
        text = _parse_model_payload(raw_text)
        check = validate_explanation(text, facts)
        attempt["validation"] = check
        if not check["ok"]:
            attempt["rejected"] = True
            return {
                **template,
                "mode": "template_facts_fallback",
                "fallback": True,
                "fallback_reason": "validation_failed",
                "llm_attempt": attempt,
            }
        return {
            "mode": "llm_facts",
            "text": text,
            "validation": check,
            "facts_version": facts["version"],
            "prompt_hash": prompt_hash(),
            "fallback": False,
            "llm_attempt": attempt,
        }
    except (error.URLError, error.HTTPError, OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError) as exc:
        attempt["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        attempt["rejected"] = True
        return {
            **template,
            "mode": "template_facts_fallback",
            "fallback": True,
            "fallback_reason": "provider_or_schema",
            "llm_attempt": attempt,
        }


def render_explanation(facts, mode=None):
    """
    mode:
      template - только шаблон (по умолчанию);
      live - попытка LLM с откатом на шаблон;
      auto - live, если задан MOEX_LLM_BASE_URL, иначе template.
    """
    selected = (mode or os.environ.get("MOEX_EXPLAIN_MODE", "template")).strip().lower()
    if selected == "auto":
        selected = "live" if os.environ.get("MOEX_LLM_BASE_URL") else "template"
    if selected == "live":
        return render_llm_explanation(facts)
    if selected != "template":
        result = render_template_explanation(facts)
        result["mode"] = "template_facts"
        result["fallback_reason"] = f"unknown_mode:{selected}"
        return result
    return render_template_explanation(facts)
