"""Объяснение результата словами: шаблон по фактам или LLM с проверкой текста."""

import json
import logging
import re
from pathlib import Path

from . import llm
from .parser import MONTHS, month_index
from .strategies import describe

log = logging.getLogger(__name__)

PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "explain.txt"
DISCLAIMER = "Это расчёт на истории, а не инвестиционная рекомендация."
SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}},
          "required": ["text"], "additionalProperties": False}
CAUSAL = re.compile(r"из-за|поэтому|вызва\w*|привел\w*|привёл\w*|причин\w*|благодаря|повлия\w*|"
                    r"в результате|на фоне|спровоцир\w*", re.IGNORECASE)
ADVICE = re.compile(r"рекоменд\w*|советую|стоит (?:купить|продать|вложить)|покупайте|продавайте|"
                    r"гарантир\w*|будет расти|будет падать", re.IGNORECASE)
BETTER = re.compile(r"обогна\w*|опереди\w*|выигра\w*|стратеги\w* (?:лучше|выгоднее)", re.IGNORECASE)
WORSE = re.compile(r"отста\w*|уступ\w*|проигра\w*|стратеги\w* хуже", re.IGNORECASE)
ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
SPELLED_DATE = re.compile(r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")\w*(?:\s+(\d{4}))?", re.IGNORECASE)
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def num(value, sign=False):
    return (f"{value:+.1f}" if sign else f"{value:.1f}").replace(".", ",")


def pct(value, sign=False):
    return num(value, sign) + "%"


def facts_for_model(facts):
    """Факты с округлёнными числами: модель переписывает их, а не пересчитывает."""
    s, b = facts["strategy"], facts["buy_hold"]
    one = lambda value: None if value is None else round(value, 1)
    return {
        "rule": describe(facts["rule"]),
        "period": [facts["first_session"], facts["last_session"]], "sessions": facts["sessions"],
        "strategy": {"return_pct": one(s["return_pct"]), "max_drawdown_pct": one(s["max_drawdown_pct"]),
                     "time_in_market_pct": one(s["exposure_pct"]), "trades": s["trades"],
                     "win_rate_pct": one(s["win_rate_pct"])},
        "buy_hold": {"return_pct": one(b["return_pct"]), "max_drawdown_pct": one(b["max_drawdown_pct"])},
        "comparison": comparison(facts["difference_pp"]),
        **({"exits_by_stop_and_take_profit": facts["exit_counts"]} if "exit_counts" in facts else {}),
        "weak_spots": [{key: one(value) if isinstance(value, float) else value for key, value in spot.items()}
                       for spot in facts["weak_spots"]],
        "large_moves": [{"date": move["date"], "move_pct": one(move["move_pct"]), "in_market": move["in_market"],
                         "headlines_nearby": [item["title"] for item in move.get("news") or []]}
                        for move in facts["moves"]],
    }


def comparison(difference):
    if difference > 0:
        return f"стратегия лучше удержания на {num(difference)} п.п."
    if difference < 0:
        return f"стратегия хуже удержания на {num(-difference)} п.п."
    return "стратегия и удержание дали одинаковый результат"


def check(text, model_input, difference):
    """Список нарушений: числа и даты не из фактов, перепутано сравнение, причинность, советы."""
    problems = [] if DISCLAIMER in text else ["нет оговорки про историю"]
    text = text.replace(DISCLAIMER, " ")
    source = json.dumps(model_input, ensure_ascii=False)
    allowed_dates = set(ISO_DATE.findall(source))
    numbers = lambda value: [float(token.replace(",", ".")) for token in NUMBER.findall(ISO_DATE.sub(" ", value))]
    allowed = set(numbers(source)) | {float(day[:4]) for day in allowed_dates}
    problems += [f"дата не из фактов: {day}" for day in ISO_DATE.findall(text) if day not in allowed_dates]
    for match in SPELLED_DATE.finditer(text):
        day, month, year = int(match.group(1)), month_index(match.group(2)), match.group(3)
        if not any(int(d[8:]) == day and int(d[5:7]) == month and (not year or d[:4] == year)
                   for d in allowed_dates):
            problems.append(f"дата не из фактов: {match.group()}")
    text = SPELLED_DATE.sub(" ", text)
    gap = num(abs(difference))
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if gap in sentence.replace(".", ","):
            if difference < 0 and BETTER.search(sentence) or difference > 0 and WORSE.search(sentence):
                problems.append("перепутано, кто лучше: стратегия или удержание")
    for token, value in zip(NUMBER.findall(ISO_DATE.sub(" ", text)), numbers(text)):
        if not any(abs(value - item) <= 0.051 for item in allowed):
            problems.append(f"число не из фактов: {token}")
    if match := CAUSAL.search(text):
        problems.append(f"причинная формулировка: «{match.group()}»")
    if match := ADVICE.search(text):
        problems.append(f"совет или обещание: «{match.group()}»")
    return problems


def template(facts):
    s, b = facts["strategy"], facts["buy_hold"]
    diff = facts["difference_pp"]
    relation = (f"лучше удержания на {num(diff)} п.п." if diff > 0 else
                f"хуже удержания на {num(-diff)} п.п." if diff < 0 else "сработала так же, как удержание.")
    lines = [
        f"С {facts['first_session']} по {facts['last_session']} ({facts['sessions']} торговых дней) стратегия "
        f"дала {pct(s['return_pct'], True)}, простое удержание акции - {pct(b['return_pct'], True)}. "
        f"Стратегия {relation}",
        f"Худшая просадка стратегии {pct(s['max_drawdown_pct'])}, у удержания {pct(b['max_drawdown_pct'])}. "
        f"В акции стратегия была {pct(s['exposure_pct'])} времени, сделок {s['trades']}"
        + (f", прибыльных {pct(s['win_rate_pct'])}." if s["win_rate_pct"] is not None else "."),
    ]
    if "exit_counts" in facts:
        counts = facts["exit_counts"]
        lines.append(f"По стопу закрыто сделок: {counts['stop']}, по тейк-профиту: {counts['take_profit']}. "
                     "Остальные закрыты по сигналу правила или ещё открыты.")
    for spot in facts["weak_spots"]:
        if spot["kind"] == "drawdown":
            recovery = f"восстановился к {spot['recovery']}" if spot["recovery"] else "до конца периода не восстановился"
            lines.append(f"Самая глубокая просадка: с {spot['start']} по {spot['end']} капитал упал на "
                         f"{pct(spot['depth_pct'])} и {recovery}.")
        elif spot["kind"] == "lag":
            lines.append(f"Сильнее всего стратегия отставала с {spot['start']} по {spot['end']}: акция дала "
                         f"{pct(spot['buy_hold_pct'], True)}, стратегия {pct(spot['strategy_pct'], True)}.")
        else:
            lines.append(f"Пила: {spot['count']} из {spot['closed']} сделок закрылись с убытком быстрее чем за "
                         f"{spot['sessions']} торговых дней. Правило часто входит и сразу выходит.")
    if facts["moves"]:
        parts = [f"{move['date']} ({pct(move['move_pct'], True)}, стратегия "
                 f"{'была в акции' if move['in_market'] else 'была вне рынка'})" for move in facts["moves"][:3]]
        lines.append("Самые сильные дневные движения: " + "; ".join(parts) + ". Заголовки новостей рядом с "
                     "этими датами показаны как контекст: совпадение по времени не доказывает связь.")
    lines.append(DISCLAIMER)
    return "\n\n".join(lines)


def explain(facts, use_llm=False):
    """{"text", "source": template|llm, "problems"}: при нарушениях в ответе модели - шаблон.

    Шаблон проходит ту же проверку: если он нарушил её, text = None, и вывод не показывается.
    """
    model_input = facts_for_model(facts)
    fallback = template(facts)
    broken = check(fallback, model_input, facts["difference_pp"])
    if broken:
        log.error("шаблонный вывод не прошёл проверку: %s", broken)
        return {"text": None, "source": "template", "problems": broken}
    if not use_llm or not llm.configured():
        return {"text": fallback, "source": "template", "problems": []}
    system = PROMPT.read_text(encoding="utf-8").replace("{disclaimer}", DISCLAIMER)
    retried, first_problems = False, []
    for attempt in range(2):
        payload = model_input if attempt == 0 else {"факты": model_input, "ошибки_прошлой_попытки": first_problems}
        try:
            answer = llm.chat_json(system, json.dumps(payload, ensure_ascii=False), SCHEMA, "explain", max_tokens=600)
            text = answer["text"].strip()
        except (llm.LLMError, KeyError, AttributeError) as exc:
            return {"text": fallback, "source": "template", "problems": [str(exc)], "retried": retried}
        problems = check(text, model_input, facts["difference_pp"])
        if not problems:
            return {"text": text, "source": "llm", "problems": [], "retried": retried, "retry_problems": first_problems}
        if attempt == 0:
            retried, first_problems = True, problems
            log.warning("пересказ модели не прошёл проверку, повторяю: %s", problems)
    return {"text": fallback, "source": "template", "problems": problems, "rejected": text,
            "retried": retried, "retry_problems": first_problems}
