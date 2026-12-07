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
    "kind": "Укажите вид средней, например «простая скользящая средняя (SMA)».",
    "window": "За сколько торговых сессий считать среднюю?",
    "on_equal": "Что делать при равенстве? Например, «при равенстве — в деньги».",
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


SYMBOL_ALIASES = {"SBER": r"\b(?:sber|сбер(?:банк)?(?:а|у|ом|е)?)\b",
                  "GAZP": r"\b(?:gazp|газпром(?:а|у|ом|е)?)\b"}
MONTHS = ("январ", "феврал", "март", "апрел", "ма[йяе]", "июн", "июл", "август",
          "сентябр", "октябр", "ноябр", "декабр")
MONTH = r"\b(?:" + "|".join(MONTHS) + r")\w*\b"
NAMED_RANGE = re.compile(
    r"\b(?:феврал[ьея](?:\s+2024)?\s+(?:и|по)\s+март(?:е|а)?"
    r"|февраль(?:\s+2024)?\s*[-—–]\s*март)\s+2024\b"
)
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
    # Named calendar months must form one explicitly ordered inclusive range.
    # «До марта» can refer to the start of March. Do not invent an end date.
    if len(months) == 1 and re.search(r"\b(?:за|только в)\s+" + MONTH, text):
        return "unsupported", clean
    if len(months) != 2 or len(re.findall(MONTH, text)) != 2:
        return "missing", clean
    named = NAMED_RANGE.search(text)
    if not named or (start.isoformat(), end.isoformat()) != ("2024-02-01", "2024-03-31"):
        return "missing", clean
    return "ok", clean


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
    parts = re.split(r"([,;.!?\n])", text)
    statements = [[]]
    last_subject = None
    for clause in parts:
        if clause in (".", ";", "!", "?", "\n"):
            if statements[-1]:
                statements.append([])
            continue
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
        local = [normalized.get(m.start(), m.lastgroup) for m in states]
        # Treat consecutive action synonyms inside *one clause* as one action.
        # A new declaration separated by punctuation always keeps its own action.
        statements[-1].extend(tag for i, tag in enumerate(local)
                              if i == 0 or tag not in ("S", "C") or tag != local[i-1])
    return [statement for statement in statements if statement]


def _statement_bindings(statement):
    """All complete syntactic bindings in one statement, including conflicting ones."""
    if not statement:
        yield ()
        return
    for size in (2, 3):
        pair = statement[:size]
        if len(pair) < size:
            continue
        actions = [tag for tag in pair if tag in ("C", "S")]
        if len(actions) != 1 or (actions[0] != pair[0] and actions[0] != pair[-1]):
            continue
        states = [tag for tag in pair if tag not in ("C", "S")]
        for suffix in _statement_bindings(statement[size:]):
            yield tuple((state, actions[0]) for state in states) + suffix


def _states(text):
    from itertools import product

    statements = _comparison_tokens(text)
    if not statements or sum(map(len, statements)) > 16:
        return "condition"
    if sum(statement.count("S") for statement in statements) != 1:
        return "condition"
    options = [tuple(_statement_bindings(statement)) for statement in statements]
    if any(not bindings for bindings in options):
        return "condition"
    expand = {"L": "L", "E": "E", "H": "H", "LE": "LE", "GE": "GE", "F": "F"}
    expected = {"L": "C", "E": "C", "H": "S"}
    outcomes = set()
    for interpretation in product(*options):
        actions = {}
        for bindings in interpretation:
            for state, action in bindings:
                for outcome in expand[state]:
                    if outcome in actions and actions[outcome] != action:
                        return "condition"
                    actions[outcome] = action
        table = tuple(actions.get(key, actions.get("F")) for key in ("L", "E", "H"))
        if any(actual is not None and actual != expected[key]
               for key, actual in zip(("L", "E", "H"), table)):
            return "condition"
        outcomes.add(table)
    if outcomes == {("C", "C", "S")}:
        return "ok"
    if outcomes == {("C", None, "S")}:
        return "on_equal"
    return "condition"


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
    r"\bоткрыти\w*|\bopen\b|цен\w*\s+открыти|следующ\w*\s+(?:закрыти|сесси|дн)"
)


# A ready rule must consume the entire instruction. The earlier field checks diagnose
# missing details; this grammar gates execution and fails closed on extra assertions.
_DATE = r"(?:\d{4}-\d\d?-\d\d?|\d\d?[./-]\d\d?[./-]\d{4}|\d\d?\s+(?:февраля|марта)(?:\s+20\d\d)?)"
_MONTHS = r"(?:феврал[ьяе]|марта?|марте)"
_FULL_PERIOD = re.compile(
    r"(?<!\w)(?:(?:период|даты|интервал)\s*[:—]?\s*)?"
    r"(?:(?:за|на|в|с|от|между)\s+)?(?:"
    + _DATE + r"\s*(?:по|до|и|[-—–])\s*" + _DATE
    + r"|(?:до|по)\s+" + _DATE + r"\s*,?\s*(?:начиная\s+)?(?:с|от)\s+" + _DATE
    + r"|" + _MONTHS + r"(?:\s+20\d\d)?\s*(?:и|по|до|[—–-])\s*" + _MONTHS
    + r"\s+20\d\d)(?:\s+(?:года|год|г))?(?:\s+включительно)?(?!\w)")
_EXACT_N = r"(?:\d{1,3}|два|две|двух|двумя|пять|пяти|пятью|десять|десяти|десятью)"
_SESSIONS = r"(?:торгов(?:ых|ые|ую|ым|ыми)\s+)?(?:сесс(?:ий|ии|ию|иям)|дн(?:ей|я|ям|и)|день|закрыти[йя])"
_WINDOW_PART = r"(?:\s*(?:[-(:=]\s*)?" + _EXACT_N + r"\s*\)?|\s+(?:за|по|на|из)\s+" + _EXACT_N + r"\s+" + _SESSIONS + r")"
_WINDOW_REPLY = re.compile(r"\s*(?:(?:окно|период)(?:\s+(?:средней|sma))?\s*[:=—-]?\s*|за\s+)?"
                           + _EXACT_N + r"(?:\s+" + _SESSIONS + r")?\s*[!.]?\s*")
_AVERAGE_FORM = (r"(?:sma" + _WINDOW_PART + r"?|"
                 r"(?:прост(?:ая|ую|ой|ою)\s+)?(?:скользящ(?:ая|ую|ей|ею)\s+)?"
                 r"средн(?:яя|юю|ей|ею)" + _WINDOW_PART + r"?)")
_AVERAGE = (r"(?:(?:двух|пяти|десяти|\d{1,3}[- ]?)дневн(?:ая|ую|ой|ою)\s+)?" + _AVERAGE_FORM)
_CLOSE = r"(?:(?:дневн(?:ое|ого|ой)|текущ(?:ее|его|ей))\s+)?(?:цен[аыеу]\s+)?(?:закрыти[еяию]|close)"
_TICKER = "(?:" + "|".join(SYMBOL_ALIASES.values()) + ")"
_ACTION_CASH = (r"(?:выхожу|выходить|выйти|продаю|продай|продать|продавай|продаем|продавать)"
                r"(?:\s+(?:в\s+деньги|акци[июи]|бумагу|в\s+к[еэ]ш))?|"
                r"(?:(?:держу|держать|оставляю|остаюсь|оставайся|перехожу|перейти)\s+)?"
                r"(?:в\s+)?(?:деньг(?:и|ах|ами)|к[еэ]ш[еа]?|наличных|денежных\s+средствах|"
                r"вне\s+(?:рынка|позиции)|без\s+(?:позиции|акций))|"
                r"(?:закрываю|закрыть|закрой)\s+позицию")
_ACTION_STOCK = (r"(?:держу|держи|держать|держим|удерживаю|удерживать|покупаю|покупать|покупай|"
                 r"купи|купить|беру|владею)(?:\s+(?:бумаг(?:у|и|ой)|акци(?:и|ю|ей|ями)))?|"
                 r"(?:открываю|открыть|открой)\s+позицию|(?:остаюсь\s+)?в\s+(?:позиции|акциях|бумаге|лонге)|акции")
_CONTRAST = (r"(?:во?\s+)?(?:всех\s+)?(?:остальных|прочих|других|иных)\s+случаях|"
             r"в\s+противном\s+случае|в\s+остальное\s+время|иначе")
_REL = (r"(?:ниже|меньше|выше|больше)\s*(?:или|либо|/)\s*равн(?:о|а|ы|а\s+ей)|"
        r"(?:не\s+)?(?:выше|ниже|больше|меньше|превышает)|[<>]=?|==|[≤≥]")
_EQ = r"(?:(?:при\s+)?равенстве|равн[оаы]|на\s+уровне)"
# Replace only whole recognized phrases. Letters, digits and other unparsed source
# characters survive as unrecognized text and cannot be consumed by the final grammar.
_LEXER_PARTS = [
    ("I", _AVERAGE), ("R", r"(?:строго\s+)?" + "(?:" + _REL + ")"), ("E", _EQ), ("F", _CONTRAST),
    ("C", _ACTION_CASH), ("S", _ACTION_STOCK), ("B", _CLOSE),
    ("P", r"по"), ("K", r"если|когда|пока|при"), ("A", r"а|и|то|тогда"),
]
_LEXER = re.compile("|".join("(?P<" + tag + ">(?<![а-яa-z0-9_])(?:" + pat
                              + ")(?![а-яa-z0-9_]))" if tag not in ("R",) else
                              "(?P<R>(?:" + pat + "))" for tag, pat in _LEXER_PARTS))
_COMPARISON = r"(?:BRI|IRB|RIPB|BR|IR|RI|RB|R|E)"
_PREDICATE = r"(?:F|K?" + _COMPARISON + r"(?:A" + _COMPARISON + r")?)"
_PAIR = r"(?:[SC]K?" + _PREDICATE + r"|" + _PREDICATE + r"A?[SC])"
_FULL_RULE = re.compile(r"A?" + _PAIR + r"(?:A?" + _PAIR + r"){1,4}")
_HEADER = re.compile(r"^\s*(?:(?:пожалуйста[, ]+)?(?:проверь|проверить|протестируй|посчитай)"
                     r"(?:\s+(?:правило|стратегию|бэктест))?\s*[:;,]?\s*)", re.I)


def _fully_recognized(history):
    pieces = []
    for i, turn in enumerate(history):
        text = turn.casefold().replace("ё", "е")
        if i and (_WINDOW_REPLY.fullmatch(text) or re.fullmatch(
                r"\s*(?:простая скользящая средняя(?:\s*\(sma\))?|sma)[.!]?\s*", text)):
            continue
        text = STANDARD_EXECUTION.sub(" ", text)
        text = _HEADER.sub(" ", text)
        text = _FULL_PERIOD.sub(" ", text)
        # A verified ticker is allowed as the subject, in a position clause, or in a heading.
        text = re.sub(r"(?:(?<!\w)(?:для|по)\s+)?(?:акци(?:я|ю|и|й|ям|ях|ей|ями)\s+)?"
                      + _TICKER, " ", text)
        text = _LEXER.sub(lambda match: match.lastgroup, text)
        pieces.append(text)
    # Capitalization of the original text has already been folded. The uppercase markers
    # now come only from the lexer. Ellipses, foreign symbols and unparsed words fail.
    skeleton = re.sub(r"[\s,.;:!?—–-]+", "", " ".join(pieces))
    return skeleton.count("S") == 1 and bool(_FULL_RULE.fullmatch(skeleton))


def _guard_ready(history, proposal, area):
    """Check evidence for executable proposals. Only a complete positive decision can reach confirmation."""
    if proposal["status"] == "clarify" and set(proposal["missing"]) & {"on_equal", "kind"}:
        return _clarify(proposal["missing"])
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
    elif not re.search(r"закрыти|закрыва(?:ется|лась)|закрыл(?:ась|ся)|close", clean):
        missing.append("condition")
    else:
        state = _states(clean)
        if state != "ok":
            missing.append(state)
    if not missing and not _fully_recognized(history):
        missing.append("condition")
    return _clarify(missing) if missing else proposal


def _prompt(area):
    base = (ROOT / "prompts/parse.txt").read_text(encoding="utf8")
    return base + "\nCurrent scope (authoritative): " + json.dumps(area, ensure_ascii=False, sort_keys=True)


def _valid_history(history):
    return (isinstance(history, list) and 1 <= len(history) <= 12
            and all(type(turn) is str and turn.strip() for turn in history)
            and sum(map(len, history)) <= 16000)


def _apply_provider(history, raw, area):
    if not _valid_history(history):
        raise ValueError("История запроса отсутствует или имеет неверный формат")
    provider = validate(json.loads(raw), area)
    result = _guard_ready(history, provider, area)
    return {**result, "validated_provider": provider, "guard_applied": result != provider}


def validate_recorded_provider(history, raw):
    """Apply the same schema and workflow guard to a recorded model completion, without I/O to a model."""
    area = scope()
    hashes = {"prompt_hash": hashlib.sha256(_prompt(area).encode()).hexdigest(),
              "schema_hash": digest(schema(area))}
    try:
        return {**_apply_provider(history, raw, area), **hashes}
    except (ValueError, TypeError, KeyError) as exc:
        return {"status": "error", "error": str(exc), "error_type": "provider_or_schema", **hashes}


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

    if not _valid_history(history):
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
            result = _apply_provider(history, meta["raw"], area)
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
            result = _apply_provider(history, raw, area)
            return finish(result)
        except error.HTTPError as exc:
            entry["error"] = f"HTTP {exc.code}"
            if exc.code not in (408, 429, 500, 502, 503, 504):
                break
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            entry["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return finish({"status": "error", "error": meta["attempts_log"][-1]["error"], "error_type": "provider_or_schema"})
