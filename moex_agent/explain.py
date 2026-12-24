"""Модель выбирает акцент отчёта. Все предложения строятся из проверенных фактов."""

import json
import re
from pathlib import Path

from . import logs, llm
from .parser import MONTHS, month_index
from .strategies import STOP_KEYS, count, describe, plural, sessions

PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "explain.txt"
DISCLAIMER = "Это расчёт на истории, а не инвестиционная рекомендация."
FOCUS = {
    "comparison": "Итоговая доходность по сравнению с удержанием",
    "drawdown": "Глубина просадки и восстановление капитала",
    "lag": "Когда удержание сильнее всего улучшило результат относительно стратегии",
    "whipsaw": "Короткие сделки с убытком",
    "exposure": "Время в позиции и число сделок",
    "dividends": "Дивидендный доход по двум вариантам",
}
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
    """Передаём краткие факты без заголовков, ссылок и текста из внешних источников."""
    s, b = facts["strategy"], facts["buy_hold"]
    one = lambda value: None if value is None else round(value, 1)
    available = ["comparison"]
    available.extend(spot["kind"] for spot in facts["weak_spots"] if spot["kind"] in {"drawdown", "lag", "whipsaw"})
    if s["exposure_pct"] < 100:
        available.append("exposure")
    if facts.get("dividends"):
        available.append("dividends")
    return {
        "available_focus": available,
        "rule": describe(facts["rule"]),
        "period": [facts["first_session"], facts["last_session"]], "sessions": facts["sessions"],
        "strategy": {"return_pct": one(s["return_pct"]), "max_drawdown_pct": one(s["max_drawdown_pct"]),
                     "time_in_market_pct": one(s["exposure_pct"]), "trades": s["trades"],
                     "win_rate_pct": one(s["win_rate_pct"])},
        "buy_hold": {"return_pct": one(b["return_pct"]), "max_drawdown_pct": one(b["max_drawdown_pct"])},
        "comparison": comparison(facts["difference_pp"]),
        "difference_pp": one(facts["difference_pp"]),
        "drawdown_difference_pp": one(s["max_drawdown_pct"] - b["max_drawdown_pct"]),
        "out_of_market_pct": one(100 - s["exposure_pct"]),
        "dividends": facts.get("dividends", False),
        **({"gross_dividends_rub_without_reinvestment": {
            "strategy": one(s["dividend_income"]), "buy_hold": one(b["dividend_income"])
        }} if facts.get("dividends") else {}),
        **({"trades_by_exit_reason": facts["exit_counts"], "exit_summary": exit_line(facts["rule"], facts["exit_counts"])}
           if "exit_counts" in facts else {}),
        "weak_spots": [{key: one(value) if isinstance(value, float) else value for key, value in spot.items()}
                       for spot in facts["weak_spots"]],
        "large_moves": [{"date": move["date"], "move_pct": one(move["move_pct"]), "in_market": move["in_market"]}
                        for move in facts["moves"]],
    }


def comparison(difference):
    if 0 < abs(difference) < 0.05:
        direction = "выше" if difference > 0 else "ниже"
        return f"доходность стратегии {direction} доходности удержания менее чем на 0,1 п.п."
    if difference > 0:
        return f"стратегия лучше удержания на {num(difference)} п.п."
    if difference < 0:
        return f"стратегия хуже удержания на {num(-difference)} п.п."
    return "стратегия и удержание дали одинаковый результат"


def check(text, model_input, difference):
    """Список нарушений: числа и даты не из фактов, перепутано сравнение, причинность, советы."""
    # Для полных отчётов проверяем точное соответствие полей, знаков и дат.
    # Старые проверки отдельных предложений оставлены для диагностики.
    date_note = SPELLED_DATE.search(text) and "%" not in text and not NUMBER.search(SPELLED_DATE.sub("", text))
    if "available_focus" in model_input and not date_note:
        if any(text == _render(model_input, focus) for focus in [None, *model_input["available_focus"]]):
            return []
        problems = ["текст не совпадает с фактами отчёта"]
    else:
        problems = []
    problems += [] if DISCLAIMER in text else ["нет оговорки про историю"]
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
    gap = re.compile(r"(?<![\d,])" + re.escape(num(abs(difference))) + r"(?![\d])")
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if gap.search(re.sub(r"(?<=\d)\.(?=\d)", ",", sentence)):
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


def exit_line(rule, counts):
    exits = rule.get("exits") or {}
    parts = []
    if any(key in exits for key in STOP_KEYS):
        parts.append(f"по стопу - {counts['stop']}")
    if "take_profit_pct" in exits:
        parts.append(f"по тейк-профиту - {counts['take_profit']}")
    if rule["strategy"] != "buy_hold":
        parts.append(f"по сигналу правила - {counts['signal']}")
    if counts["open"]:
        parts.append("ещё открыта на конец периода - 1")
    return "Как закрылись сделки: " + ", ".join(parts) + "."


def _render(data, focus=None):
    """Перенести выбранный разбор в начало, сохраняя все обязательные разделы."""
    s, b = data["strategy"], data["buy_hold"]
    first, last = data["period"]
    comparison_line = data["comparison"].capitalize()
    sections = {
        "comparison": (
            f"С {first} по {last} ({sessions(data['sessions'])}) стратегия дала {pct(s['return_pct'], True)}, "
            f"удержание акции дало {pct(b['return_pct'], True)}. {comparison_line}"
            + ("" if comparison_line.endswith(".") else ".")
        ),
        "risk": (f"Максимальная просадка стратегии {pct(s['max_drawdown_pct'])}, "
                 f"у удержания {pct(b['max_drawdown_pct'])}."),
        "exposure": (
            f"Позиция была открыта в {pct(s['time_in_market_pct'])} торговых сессий. Сделок {s['trades']}."
            + (f" Среди закрытых сделок прибыльных {pct(s['win_rate_pct'])}." if s["win_rate_pct"] is not None else "")
        ),
        "dividends": "Дивиденды не учитывались.",
    }
    if data["dividends"]:
        income = data["gross_dividends_rub_without_reinvestment"]
        sections["dividends"] = (
            f"В результат включены дивиденды без налогов и реинвестирования. "
            f"По стратегии начислено {num(income['strategy'])} ₽, при удержании {num(income['buy_hold'])} ₽."
        )
    if "exit_summary" in data:
        sections["exits"] = data["exit_summary"]
    for spot in data["weak_spots"]:
        kind = spot["kind"]
        if kind == "drawdown":
            recovery = f"восстановился к {spot['recovery']}" if spot["recovery"] else "до конца периода не восстановился"
            sections[kind] = (f"С {spot['start']} по {spot['end']} капитал стратегии упал на "
                              f"{pct(spot['depth_pct'])} и {recovery}. Это была самая глубокая просадка.")
        elif kind == "lag":
            sections[kind] = (
                f"С {spot['start']} по {spot['end']} разница капиталов сильнее всего изменилась в пользу удержания "
                f"({num(spot['growth_pp'])} п.п. от начального капитала). "
                f"За этот период удержание дало {pct(spot['buy_hold_pct'], True)}, "
                f"стратегия {pct(spot['strategy_pct'], True)}."
            )
        elif kind == "whipsaw":
            closed = count(spot["closed"], "сделки", "сделок", "сделок")
            verb = plural(spot["count"], "закрылась", "закрылись", "закрылись")
            sections[kind] = (f"{spot['count']} из {closed} {verb} с убытком "
                              f"не более чем за {sessions(spot['sessions'])}.")
    if data["large_moves"]:
        parts = [f"{move['date']} ({pct(move['move_pct'], True)}, "
                 f"{'позиция открыта' if move['in_market'] else 'позиции нет'})"
                 for move in data["large_moves"][:3]]
        sections["moves"] = "Крупнейшие дневные изменения цены и позиция на закрытии — " + ", ".join(parts) + "."
    lead = []
    if focus:
        emphasis = sections.pop(focus)
        if focus in {"comparison", "drawdown"}:
            risk = data["drawdown_difference_pp"]
            if risk:
                emphasis += (f" Просадка стратегии оказалась на {num(abs(risk))} п.п. "
                             f"{'глубже' if risk > 0 else 'меньше'}, чем при удержании.")
        elif focus == "exposure":
            emphasis += f" В {pct(data['out_of_market_pct'])} сессий на закрытии позиции не было."
        elif focus == "whipsaw":
            spot = next(spot for spot in data["weak_spots"] if spot["kind"] == focus)
            emphasis += f" Это {pct(100 * spot['count'] / spot['closed'])} всех закрытых сделок."
        lead.append(FOCUS[focus] + ". " + emphasis)
    return "\n\n".join([*lead, *sections.values(), DISCLAIMER])


def template(facts):
    return _render(facts_for_model(facts))


@logs.stage("explain")
def explain(facts, use_llm=False):
    """source=llm означает принятый выбор акцента. Текст формирует только сервер."""
    data = facts_for_model(facts)
    fallback = template(facts)
    result = {"source": "template", "text": fallback, "fallback": bool(use_llm),
              "retried": False, "problems": [], "retry_problems": []}
    if fallback != _render(data) or check(fallback, data, facts["difference_pp"]):
        return {**result, "text": None, "fallback": False, "problems": ["Ошибка проверки шаблона"]}
    if not use_llm:
        return result
    if not llm.configured():
        return {**result, "problems": ["Модель не настроена"]}

    schema = {"type": "object", "properties": {"focus": {"type": "string", "enum": data["available_focus"]}},
              "required": ["focus"], "additionalProperties": False}
    system = PROMPT.read_text(encoding="utf-8")
    for attempt in (1, 2):
        payload = data if attempt == 1 else {**data, "errors": result["retry_problems"]}
        try:
            answer = llm.chat_json(system, json.dumps(payload, ensure_ascii=False), schema, "explain",
                                   max_tokens=64, attempt=attempt)
            if not isinstance(answer, dict) or set(answer) != {"focus"} or answer["focus"] not in data["available_focus"]:
                raise llm.InvalidResponse("focus")
        except llm.InvalidResponse:
            problems = ["Недопустимый выбор акцента"]
            if attempt == 1:
                result.update(retried=True, retry_problems=problems)
                continue
            return {**result, "problems": problems}
        except llm.BudgetExceeded:
            return {**result, "limited": True, "problems": ["Достигнут лимит модели"]}
        except llm.LLMError:
            return {**result, "problems": ["Ошибка обращения к модели"]}
        focus = answer["focus"]
        text = _render(data, focus)
        if check(text, data, facts["difference_pp"]):
            return {**result, "problems": ["Ошибка проверки пояснения"]}
        result.update(text=text, source="llm", model=llm.model_name(), focus=focus, fallback=False)
        if response_model := getattr(answer, "response_model", None):
            result["response_model"] = response_model
        return result
