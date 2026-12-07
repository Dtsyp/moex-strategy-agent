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


SYMBOL_ALIASES = {"SBER": r"\bsber\b|\bсбер(?:банк)?[а-я]*\b",
                  "GAZP": r"\bgazp\b|\bгазпром[а-я]*\b"}
MONTHS = ("январ", "феврал", "март", "апрел", "ма[йяе]", "июн", "июл", "август",
          "сентябр", "октябр", "ноябр", "декабр")
MONTH = r"\b(?:" + "|".join(MONTHS) + r")\w*\b"
DATE_TOKEN = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}([./-])\d{1,2}\1\d{4})\b|"
    r"\b\d{1,2}\s+" + MONTH + r"(?:\s+20\d{2})?"
)


def _period(text, area):
    """Validate range, preserving date order/roles. Strip dates before indicator extraction."""
    from datetime import date

    start, end = (date.fromisoformat(area[k]) for k in ("from", "to"))
    year_tokens = set(re.findall(r"\b20\d{2}\b", text))
    if year_tokens - {str(start.year), str(end.year)}:
        return "unsupported", text
    endpoints = []
    for m in DATE_TOKEN.finditer(text):
        token = m.group()
        numbers = [int(x) for x in re.findall(r"\d+", token)]
        try:
            if re.search(r"[а-я]", token):
                month = next(n for n, stem in enumerate(MONTHS, 1) if re.search(stem, token))
                dt = date(numbers[1] if len(numbers) == 2 else start.year, month, numbers[0])
            elif len(token.split("-")[0]) == 4 and "-" in token:
                dt = date(*numbers)
            else:
                day, month, year = numbers
                dt = date(year, month, day)
        except ValueError:
            return "unsupported", text
        before = text[max(0, m.start() - 32):m.start()]
        is_start = re.search(r"\b(?:с|от|начал\w*|старт\w*)\s*[:=—-]?\s*$", before)
        is_end = re.search(r"\b(?:по|до|конец|конца|окончани\w*)\s*[:=—-]?\s*$", before)
        if dt not in (start, end) or (is_start and dt != start) or (is_end and dt != end):
            return "unsupported", text
        endpoints.append((dt, bool(is_start or is_end)))
    months = [n for n, stem in enumerate(MONTHS, 1) if re.search(r"\b" + stem, text)]
    if any(n < start.month or n > end.month for n in months):
        return "unsupported", text
    clean = re.sub(r"\b20\d{2}\b", " ", DATE_TOKEN.sub(" ", text))
    if not year_tokens:
        return "missing", clean
    if endpoints:
        if {dt for dt, _ in endpoints} == {start, end}:
            if endpoints[0][0] == end and not any(label for _, label in endpoints):
                return "unsupported", clean
            return "ok", clean
        # An isolated precise endpoint and two month names do not specify a full date range.
        return "missing", clean
    # Named whole months represent the v1 interval only.
    full_months = ((start.isoformat(), end.isoformat()) == ("2024-02-01", "2024-03-31")
                   and months == [2, 3])
    if (len(months) == 1 and re.search(r"\b(?:за|только в)\s+" + MONTH, text)) or re.search(
            r"\b(?:с|от)\s+марта?\b|\b(?:до|по)\s+феврал", text):
        return "unsupported", clean
    return ("ok" if full_months else "missing"), clean


NUMBER = (r"(?:\d{1,4}|два|две|двух|двумя|пять|пяти|пятью|десять|десяти|десятью|"
          r"три|трех|четыре|четырех|шесть|шести|семь|семи|восемь|восьми|девять|девяти)")
UNIT = r"(?:сесси\w*|дн(?:я|ей|и|е|ев\w*)|день|период\w*|бар\w*|свеч\w*|закрыти\w*)"
WINDOW_PATTERNS = [
    re.compile(r"\bsma\s*[-(:=]?\s*(?P<n>" + NUMBER + r")\s*\)?"),
    re.compile(r"\b(?:окн\w*|период\w*|длин\w*|средн\w*)\s*(?:средн\w*|усреднения|sma)?"
               r"\s*(?:за|из|по|на|в|=|:|—|-)?\s*(?P<n>" + NUMBER + r")\b"),
    re.compile(r"(?<![а-я\d])(?P<n>" + NUMBER + r")\s*[- ]?\s*(?:торгов\w*\s+)?" + UNIT),
]
NUMBERS = {"два": 2, "две": 2, "двух": 2, "двумя": 2,
           "пять": 5, "пяти": 5, "пятью": 5, "десять": 10, "десяти": 10, "десятью": 10}


def _window(clean, last_reply):
    evidence = {}
    for pattern in WINDOW_PATTERNS:
        for m in pattern.finditer(clean):
            evidence[m.span("n")] = m.group("n")
    if last_reply:
        reply = re.fullmatch(r"\s*(?:за|на)?\s*(" + NUMBER + r")\s*[,;.!]?\s*(?:да)?\s*[.!]?\s*", last_reply)
        if reply:
            offset = clean.rfind(last_reply)
            if offset >= 0:
                evidence[(offset + reply.start(1), offset + reply.end(1))] = reply[1]
    windows = {int(value) if value.isdigit() else NUMBERS.get(value, -1) for value in evidence.values()}
    residue = list(clean)
    for start, end in evidence:
        residue[start:end] = " " * (end - start)
    return windows, "".join(residue)


# Each clause must assign equities to the positive state and cash to the complementary states.
# Consume compound comparisons and cash phrases before scanning their individual words.
STATE_TOKENS = (
    ("F", r"(?:во?\s+)?(?:всех\s+)?(?:остальн\w*|прочих|других|иных)\s+случа\w*|"
          r"в\s+противном\s+случае|в\s+остальн\w*\s+время|иначе"),
    ("LE", r"(?:ниже|меньше)\s*(?:или|либо|/)\s*(?:равн\w*|на\s+уровне)|"
           r"(?:равн\w*|на\s+уровне)\s*(?:или|либо|/)\s*(?:ниже|меньше)|"
           r"не\s+(?:выше|больше|превыша\w*)|<=|≤"),
    ("GE", r"(?:выше|больше)\s*(?:или|либо|/)\s*равн\w*|не\s+(?:ниже|меньше)|>=|≥"),
    ("H", r"выше|больше|превыша\w*|>"),
    ("L", r"ниже|меньше|<"),
    ("E", r"(?:при\s+)?равенств\w*|равн[ыоае]\b|совпада\w*|на\s+уровне|==(?![=])"),
    ("C", r"(?:остава\w*|остаюсь|нахожусь|держ\w*)\s+(?:в\s+)?(?:деньг\w*|денеж\w*|к[еэ]ш\w*)|"
          r"(?:держ\w*|остав\w*)\s+наличн\w*|деньг\w*|денеж\w*|к[еэ]ш\w*|вне\s+(?:рынка|позиции)|"
          r"без\s+(?:акци\w*|позиции)|выход\w*|выхо[дж]\w*|прода\w*|закрыва\w*\s+позици\w*|"
          r"закрыть\s+позици\w*|ликвидир\w*\s+позици\w*"),
    ("S", r"(?:(?<=[—–:])\s*акци\w*|в\s+(?:позици\w*|акци\w*|бумаг\w*|лонге)|покуп\w*|куп\w*|держ\w*|"
          r"вход\w*|вхож\w*|открыва\w*\s+позици\w*|открыть\s+позици\w*|влад\w*|удерж\w*)"),
)
STATE_REGEX = re.compile("|".join("(?P<" + key + ">" + expr + ")" for key, expr in STATE_TOKENS))


OPERAND = re.compile(r"(?P<close>закрыти\w*|закрыл(?:ась|ся)|закрыва(?:ется|лась)|\bclose\b)|"
                     r"(?P<sma>\bsma(?=\b|\d)|средн\w*)")
COMPARISONS = {"H", "L", "LE", "GE", "E"}
REVERSED = {"H": "L", "L": "H", "LE": "GE", "GE": "LE", "E": "E"}


def _comparison_tokens(text):
    """Put every comparison in close-to-SMA order before assigning position outcomes."""
    parts = re.split(r"[,;.!?\n]", text)
    tokens = []
    last_subject = None
    for clause in parts:
        operands = list(OPERAND.finditer(clause))
        states = list(STATE_REGEX.finditer(clause))
        comparisons = [m for m in states if m.lastgroup in COMPARISONS]
        normalized = {}
        for i, cmp in enumerate(comparisons):
            # Bind operands only within the current comparison, never across a clause break.
            start = comparisons[i-1].end() if i else 0
            end = comparisons[i+1].start() if i+1 < len(comparisons) else len(clause)
            left = [m for m in operands if start <= m.start() and m.end() <= cmp.start()]
            right = [m for m in operands if cmp.end() <= m.start() < end]
            subject = left[-1].lastgroup if left else None
            if right:
                obj = right[0].lastgroup
                if subject == obj:
                    # Example: close > close, even if an SMA is mentioned elsewhere.
                    return []
                if not subject:
                    subject = "sma" if obj == "close" else "close"
            subject = subject or last_subject
            if not subject:
                # An isolated nominal equality does not depend on operand order.
                if cmp.lastgroup != "E":
                    return []
            else:
                last_subject = subject
            normalized[cmp.start()] = REVERSED[cmp.lastgroup] if subject == "sma" else cmp.lastgroup
        tokens.extend(normalized.get(m.start(), m.lastgroup) for m in states)
    return tokens


def _states(text):
    tokens = _comparison_tokens(text)
    # Consecutive synonyms ("купить и держать", "продаю и в деньги") describe one action.
    tokens = [v for i, v in enumerate(tokens) if i == 0 or v != tokens[i - 1]]
    if not tokens or "H" not in tokens or "S" not in tokens:
        return "condition"
    # Try both syntaxes: "выше — акции, иначе — деньги" and "акции, пока выше; деньги, если ниже".
    # The user may change word order between clauses. Enumerate pairs bounded by clause breaks.
    # Dynamic programming enumerates adjacent comparisons with one action, in either order.
    valid_states = {"S": {"H"}, "C": {"L", "E", "LE", "F"}}
    def choices(offset, known):
        if offset == len(tokens):
            if "H" not in known:
                return set()
            return {frozenset(known)}
        outcomes = set()
        for length in (2, 3):
            group = tokens[offset:offset+length]
            if len(group) < length:
                continue
            actions = [v for v in group if v in ("S", "C")]
            if len(actions) != 1 or group[0] not in ("S", "C") and group[-1] not in ("S", "C"):
                continue
            states = {v for v in group if v not in ("S", "C")}
            if states <= valid_states[actions[0]]:
                outcomes.update(choices(offset + length, known | states))
        return outcomes
    # Conservative upper bound for highly repetitive/contradictory instructions.
    if len(tokens) > 16:
        return "condition"
    options = choices(0, set())
    if not options:
        return "condition"
    if any("F" in states or "LE" in states or {"L", "E"} <= states for states in options):
        return "ok"
    return "on_equal"


# Unknown content words can express an extra trading condition. Require confirmation in
# the form of a revised rule if their meaning is outside the supported vocabulary.
RULE_WORDS = re.compile(
    r"(?:а|без|был[аио]?|бы|в|во|весь|вся|все\w*|для|до|его|ее|же|за|и|из|или|к|как|ко|"
    r"между|на|над|но|ни|о|об|от|перед|по|под|пока|после|при|про|с|со|то|у|чем|что|"
    r"чтобы|я|мы|мне|моя|мой|мою|эт\w*|если|когда|пусть|где|тогда|иначе|то|да|либо|"
    r"пожалуйста|значит|именно|включительно|включая|включить|соответственно|"
    r"провер\w*|проверь\w*|покаж\w*|посчита\w*|рассчита\w*|проверя\w*|проверяю|"
    r"возьм\w*|взять|бери|бер[уе]\w*|использ\w*|исполн\w*|счита\w*|тестир\w*|протестир\w*|"
    r"правил\w*|стратеги\w*|текст\w*|описани\w*|хочу|хотим|нуж\w*|следующ\w*|"
    r"расчет\w*|результат\w*|бэктест\w*|истори\w*|инструмент\w*|тикер\w*|бумаг\w*|"
    r"феврал\w*|март\w*|месяц\w*|год\w*|г|период\w*|интервал\w*|дат\w*|"
    r"начал\w*|начин\w*|старт\w*|конец|конц\w*|оконча\w*|время|отрез\w*|"
    r"сбер\w*|газпром\w*|sber|gazp|sma|tqbr|close|rub|мосбирж\w*|"
    r"акци\w*|позици\w*|предыдущ\w*|остальн\w*|случа\w*|услови\w*|друг\w*|"
    r"проч\w*|ины[ехм]|противн\w*|наличн\w*|к[еэ]ш\w*|деньг\w*|денеж\w*|рынк\w*|"
    r"днем|день|дн\w*|ежеднев\w*|торг\w*|сесси\w*|свеч\w*|бар\w*|"
    r"средн\w*|прост\w*|скользя\w*|арифметич\w*|усреднен\w*|значени\w*|индикатор\w*|"
    r"окн\w*|длин\w*|последн\w*|параметр\w*|текущ\w*|два|две|двух\w*|двумя|пят[ьи]\w*|десят[ьи]\w*|"
    r"цен[еуыа]?|котировк\w*|закры\w*|равн\w*|равенств\w*|совпад\w*|уровн\w*|"
    r"выше|ниже|больше|меньше|превыш\w*|строго|"
    r"актив\w*|держ\w*|удерж\w*|влад\w*|лонг\w*|покуп\w*|куп\w*|вход\w*|вхож\w*|"
    r"переход\w*|перехож\w*|выход\w*|выхо[дж]\w*|выйти|прода\w*|продаж\w*|вне|"
    r"остаюсь|остава\w*|остав\w*|сохран\w*|нахож\w*|откр\w*|обратн\w*|перев\w*|"
    r"фиксир\w*|стои\w*|ликвидир\w*|использ\w*)"
)


# Only a complete, isolated statement of the supported execution convention is removable.
# All other explicit fill/cost/quantity/time overrides require a separate product contract.
STANDARD_EXECUTION = re.compile(
    r"(?:^|(?<=[.;]))\s*(?:сигнал\s+(?:по|на)\s+(?:текущ\w*\s+)?закрыти\w*\s*[,;]\s*)?"
    r"исполнение\s+на\s+(?:следующем\s+открытии|открытии\s+следующей\s+(?:торговой\s+)?сессии)"
    r"\s*(?=[.;]|$)")
OUT_OF_SCOPE_EXECUTION = re.compile(
    r"исполне\w*|исполня\w*|исполнить|заявк\w*|ордер\w*|\b(?:fill|execution|fee|lag|delay|slippage)\b|"
    r"комисси\w*|проскальзыван\w*|задерж\w*|отлож\w*|лаг(?:ом|и|а)?\b|через\s+|спустя\s+|"
    r"в\s+(?:тот\s+же|день\s+сигнала)|размер\w*|капитал\w*|депозит\w*|дол(?:я|ю|ей)\b|"
    r"лот(?:а|ов|ами|ом|ы)?\b|половин\w*|\bчаст[ьи]ю?\b|предыдущ\w*|вчера\w*|позавчера\w*|"
    r"прошл\w*\s+(?:дн\w*|цен\w*|сесси\w*|закрыти\w*|открыти\w*)|\b(?:previous|yesterday|prior|shifted)\b|"
    r"(?:покуп\w*|куп\w*|прода\w*|вход\w*|выйти|выход\w*|торгу\w*|сделк\w*)\s+"
    r"(?:(?:акци\w*|бумаг\w*)\s+)?(?:по|на)\s+(?:цене\s+)?(?:закрыти\w*|открыти\w*|close|open)\b|"
    r"цен\w*\s+открыти|\bopen\b|открыти\w*\s+(?:дня|сессии)|следующ\w*\s+(?:закрыти|сесси|дн)"
)


def _guard_ready(history, proposal, area):
    """Check evidence for executable proposals. Only a complete positive decision can reach confirmation."""
    if proposal["status"] != "ready":
        return proposal
    rule = proposal["rule"]
    text = " ".join(history).casefold().replace("ё", "е")
    text = STANDARD_EXECUTION.sub(" ", text)
    if OUT_OF_SCOPE_EXECUTION.search(text):
        return {"status": "unsupported", "reason": "condition"}
    for pattern, code in [
        (r"пересеч|пересек", "crossing"), (r"шорт|коротк\w* позици", "short"),
        (r"\brsi\b|\bema\b|экспоненциальн|взвешенн|macd|боллинджер", "indicator"),
        (r"при равенств[^.!?]{0,45}(?:ничего не дел|(?:сохран|остав)\w*\s+(?:текущ|прежн|позици)|прежн)", "on_equal"),
        (r"лукойл|яндекс|\blkoh\b|\bydex\b", "symbol"),
        (r"внутридн|внутри дня|часов(?:ые|ой|ых)|минутн|недельн|стоп[- ]?лосс|тейк[- ]?профит|"
         r"плеч[оа]|плечом|добав\w* позици|объем|оборот|ликвидн|прибыл|убыт|"
         r"волатильн|импульс|новост|дивиденд|цен\w* открыти|цена откро|раз в|процент|%", "condition"),
    ]:
        if re.search(pattern, text):
            return {"status": "unsupported", "reason": code}
    tickers = {s for s, pattern in SYMBOL_ALIASES.items() if re.search(pattern, text)}
    explicit_names = set(re.findall(r"\b[A-Z]{3,7}\b", " ".join(history)))
    if explicit_names - set(area["symbols"]) - {"SMA", "TQBR", "RUB", "CLOSE"}:
        return {"status": "unsupported", "reason": "symbol"}
    if len(tickers) > 1:
        return {"status": "unsupported", "reason": "multiple_symbols"}
    missing = []
    if tickers != {rule["symbol"]}:
        missing.append("symbol")
    period, clean = _period(text, area)
    if period == "unsupported":
        return {"status": "unsupported", "reason": "period"}
    if period == "missing":
        missing.append("period")
    if not re.search(r"\bsma(?=\b|\d)|прост\w*[^.!?]{0,35}средн|средн\w*[^.!?]{0,35}прост", clean):
        missing.append("kind")
    last = history[-1].casefold().replace("ё", "е") if len(history) > 1 else ""
    windows, residue = _window(clean, last)
    if windows - set(area["windows"]):
        return {"status": "unsupported", "reason": "window"}
    if windows != {rule["window"]}:
        missing.append("window")
    if re.search(r"\d", residue):
        return {"status": "unsupported", "reason": "condition"}
    # Negated comparators with stable meaning are supported; other negations require clarification.
    plain = re.sub(r"\bне\s+(?:выше|ниже|больше|меньше|превыша\w*)", "", clean)
    if re.search(r"\b(?:не|никогда|нет|кроме|противоположн\w*|исключ\w*|только\s+если|"
                 r"дополнительн\w*|одновременно|при\s+условии)\b", plain):
        missing.append("condition")
    elif any(not RULE_WORDS.fullmatch(word) for word in re.findall(r"[а-яa-z]+", plain)):
        missing.append("condition")
    elif not re.search(r"закрыти|закрыва(?:ется|лась)|закрыл(?:ась|ся)|close", clean):
        missing.append("condition")
    else:
        state = _states(clean)
        if state != "ok":
            missing.append(state)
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
