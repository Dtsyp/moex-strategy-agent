"""Текст стратегии на русском -> правило бэктеста.

Три режима: rules (только правила), llm (модель с проверкой по тексту),
hybrid (правила, а модель заполняет то, что правила не нашли).
"""

import calendar
import json
import logging
import re
from datetime import date
from pathlib import Path

from . import llm, logs
from .strategies import STOP_KEYS, STRATEGIES, defaults, describe, validate_rule
from .universe import STOCKS, find_tickers

log = logging.getLogger(__name__)
PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "parse.txt"
DEFAULT_YEARS = 3

QUESTIONS = {
    "ticker": "Какую акцию проверить? Например: Сбербанк, Лукойл, Газпром, Яндекс.",
    "strategy": "По какому правилу покупать и продавать? Например: «пока цена выше 50-дневной средней», "
                "«пока 20-дневная средняя выше 50-дневной», «RSI ниже 30 - покупать, выше 70 - продавать» "
                "или «покупать на пробое 20-дневного максимума».",
}
UNSUPPORTED = [
    (r"новост|дивиденд|отчетност", "Сигналы по новостям, отчётности и дивидендам не поддерживаются."),
    (r"(?:>=|<=|≥|≤|\bне\s+(?:выше|ниже)|или\s+равн)", "Доступны только строгие сравнения индикаторов."),
    (r"недельн\w+\s+(?:свеч|график|таймфрейм)|месячн\w+\s+свеч", "Расчёт доступен только по дневным свечам."),
    (r"трейлинг|скользящ\w+\s+стоп|плавающ\w+\s+стоп|trailing", "Поддерживается только фиксированный стоп."),
    (r"(?:половин\w*|треть|часть|\d+\s*%)\s+(?:от\s+)?(?:капитал|портфел|депозит|средств)|поровну",
     "В одной стратегии можно купить только одну акцию на весь капитал."),
    (r"объем\w*\s+(?:раст|пад|выш|ниж|больш|меньш|увелич)|по\s+объем", "Условия на объём торгов пока не поддерживаются."),
    (r"тейк\w*(?:-профит\w*)?\s+(?:на\s+|по\s+)?\d+(?:[.,]\d+)?\s*(?:руб|₽)", "Тейк-профит задаётся в процентах."),
    (r"шорт|в\s+коротк|коротк\w+\s+позиц|продава\w*\s+без\s+покрыт", "Короткие позиции не поддерживаются: можно только купить акцию и потом продать."),
    (r"плеч[оа]м?\b|маржинальн", "Торговля с плечом не поддерживается."),
    (r"внутри\s+дня|внутридн|минутн|часов\w+\s+(?:свеч|график)|интрадей", "Поддерживаются только дневные свечи."),
    (r"фьючерс|опцион|облигац|валют|крипт|биткоин", "Поддерживаются только акции Мосбиржи."),
    (r"macd|боллинджер|стохастик|ichimoku|ишимоку|фибоначчи", "Этот индикатор пока не поддерживается. Доступны: средние, RSI, пробой."),
]
NUMERALS = [
    (r"одиннадцат\w*", 11), (r"двенадцат\w*", 12), (r"тринадцат\w*", 13), (r"шестнадцат\w*", 16),
    (r"семнадцат\w*", 17), (r"восемнадцат\w*", 18), (r"девятнадцат\w*", 19),
    (r"двухсот\w*|двести", 200), (r"ста|сто", 100), (r"пятидесят\w*|пятьдесят", 50),
    (r"сорок(?:а)?", 40), (r"шестьдесят", 60), (r"семьдесят", 70), (r"восемьдесят", 80), (r"девяносто", 90),
    (r"один|одну", 1), (r"четыре|четырех", 4), (r"шесть|шести", 6), (r"семь|семи", 7),
    (r"восемь|восьми", 8), (r"девять|девяти", 9),
    (r"тридцат\w*", 30), (r"двадцат\w*", 20), (r"пятнадцат\w*", 15), (r"четырнадцат\w*", 14),
    (r"десят[иь]\w*", 10), (r"пят(?:ь|и|ью)", 5), (r"тр[её]х|три", 3), (r"дв[уа]х|два|две|двум\w*", 2),
]
MONTHS = ["январ", "феврал", "март", "апрел", "ма[йяюе]", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр"]
MONTH = r"(?<!\w)(" + "|".join(MONTHS) + r")\w*"
DATE = r"(\d{1,2})[./](\d{1,2})[./](\d{4})|(\d{4})-(\d{2})-(\d{2})|(\d{1,2})\s+" + MONTH + r"\s+(\d{4})"
YEAR = r"(?<!\d)(20[0-3]\d)(?!\d)"
MONTH_YEAR = MONTH + r"(?:\s+" + YEAR + r")?"
GOLDEN_CROSS = r"золот\w*\s+крест|смерт\w*\s+крест"
EMA = r"\bema|экспоненц"
# Без хотя бы одного из этих слов стратегия из ответа модели считается выдуманной.
MA_HINT = r"средн|\bsma|\bema|\bma\b|скользящ|мувинг|крест|пересе|днев[нк]"
BUY_HOLD = (r"(?:куп|покуп)\w*[^.]{0,80}?держ|buy\s*(?:and|&|n)\s*hold|(?:куп|покуп)\w*[^.]{0,50}?на\s+открыти"
            r"|просто\s+держ")
STRATEGY_HINTS = {
    "price_ma": MA_HINT, "ma_cross": MA_HINT,
    "rsi": r"\brsi\b|\bрси\b|относительн\w+\s+сил|перепродан|перекуплен",
    "breakout": r"пробо|пробит|breakout|дончиан|канал|максимум|минимум|\bхай\b|(?<!\w)вход",
    "buy_hold": BUY_HOLD + r"|тейк|стоп|take|stop",
}
AMOUNT = r"(\d+(?:[.,]\d+)?)"
TAKE_PROFIT = (r"(?:тейк\w*(?:-?профит\w*)?|take[\s-]?profit|фиксир\w*\s+прибыл\w*|прибыл\w*|рост\w*|вырост\w*|выраст\w*"
               r"|подним\w*|подорож\w*|изменени\w*\s+цены)\s*(?:на\s+|в\s+|при\s+)?\+?\s*" + AMOUNT + r"\s*%"
               r"|\+\s*" + AMOUNT + r"\s*%")
STOP_PCT = (r"(?:стоп\w*(?:-?лосс\w*)?|stop[\s-]?loss|убыт\w*|паден\w*|упад\w*|сниж\w*|подешев\w*)"
            r"\s*(?:на\s+|в\s+|при\s+|по\s+)?-?\s*" + AMOUNT + r"\s*%|(?<![\w\d])-\s*" + AMOUNT + r"\s*%")
RUBLES = r"\s*(?:руб\w*\.?|₽|р\.)"
STOP_PRICE = (r"(?:стоп\w*|stop)\s*(?:по\s+цене\s+|на\s+|в\s+|по\s+|при\s+)?" + AMOUNT + RUBLES
              + r"|(?:опуст\w*|упад\w*|сниж\w*|подешев\w*)\s+(?:до|ниже)\s+" + AMOUNT + RUBLES)
CONFIRM = r"(?:по\s+)?(\d{1,2})\s*(?:закрыти\w*|дн\w*|сесси\w*)\s+подряд"
FUTURE = r"завтра|послезавтра|сегодня|на\s+следующ\w+\s+недел"
FIELD_NAMES = {"ticker": "акция", "strategy": "стратегия", "start": "начало периода", "end": "конец периода",
               "window": "окно средней", "fast": "быстрая средняя", "slow": "медленная средняя", "ma": "тип средней",
               "period": "период RSI", "buy_below": "уровень покупки RSI", "sell_above": "уровень продажи RSI",
               "entry": "окно входа", "exit": "окно выхода", "take_profit_pct": "тейк-профит, %",
               "stop_loss_pct": "стоп, %", "stop_price": "стоп по цене", "confirm": "закрытий подряд для стопа"}
LATIN_TERMS = {"sma", "ema", "rsi", "breakout", "moex", "tqbr", "donchian"}
BUY = r"куп|покуп|вход|вхож|бер[уе]|перепродан"
SELL = r"прода|выход|выйти|выхож|закрыв|перекуплен"


def normalize(text):
    text = text.lower().replace("ё", "е").replace("−", "-")
    text = re.sub(r"\bема(?=\b|\d)", "ema", text)
    text = re.sub(r"\bсма(?=\b|\d)", "sma", text)
    text = re.sub(r"\bрси(?=\b|\d)", "rsi", text)
    # «пятидесятидневная» -> «пятидесяти-дневная», дальше числительное заменится числом.
    text = re.sub(r"(\w+надцати)(дневн)", r"\1-\2", text)
    text = re.sub(r"(двухсот|сто|сорока|пятидесяти|тридцати|двадцати|пятнадцати|четырнадцати|десяти|пяти|трех|двух)(дневн)",
                  r"\1-\2", text)
    # Не склеивать соседние числа из разных параметров.
    text = re.sub(r"\b(двадцать|тридцать|сорок|пятьдесят|шестьдесят|семьдесят|восемьдесят|девяносто)\s+"
                  r"(один|одну|два|две|три|четыре|пять|шесть|семь|восемь|девять)\b",
                  lambda m: str(int(normalize(m[1])) + int(normalize(m[2]))), text)
    for pattern, value in NUMERALS:
        text = re.sub(r"(?<!\w)(?:" + pattern + r")(?!\w)", str(value), text)
    return text


def month_index(token):
    return next(i for i, stem in enumerate(MONTHS, 1) if re.match(stem, token))


def _last_day(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])


def _shift_years(day, years):
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _role(text, position):
    """Слово перед датой: «с 2021» - начало, «до 2023» - конец."""
    before = text[max(0, position - 12):position]
    if re.search(r"(?:\bс|\bот|начиная\s+с)\s*$", before):
        return "start"
    if re.search(r"(?:\bпо|\bдо)\s*$", before):
        return "end"
    return None


def extract_period(text, today):
    """Вернуть (start, end, остаток текста без дат). Отсутствующие границы - None."""
    points = []

    def take(match, start_day, end_day):
        points.append((match.start(), start_day, end_day, _role(text, match.start())))
        return " " * len(match.group())

    def full_date(m):
        g = m.groups()
        if g[0]:
            day = date(int(g[2]), int(g[1]), int(g[0]))
        elif g[3]:
            day = date(int(g[3]), int(g[4]), int(g[5]))
        else:
            day = date(int(g[8]), month_index(g[7]), int(g[6]))
        return take(m, day, day)

    try:
        rest = re.sub(DATE, full_date, text)
    except ValueError:
        raise ValueError("Некорректная календарная дата.") from None
    # Месяцы: «с марта 2023 по июнь 2024», «с марта по июнь 2024», «за март 2024».
    month_tokens = list(re.finditer(MONTH_YEAR, rest))
    if month_tokens:
        years = [int(m.group(2)) for m in month_tokens if m.group(2)]
        if years:
            for m in month_tokens:
                year = int(m.group(2)) if m.group(2) else years[-1]
                month = month_index(m.group(1))
                points.append((m.start(), date(year, month, 1), _last_day(year, month), _role(rest, m.start())))
            for m in reversed(month_tokens):
                rest = rest[:m.start()] + " " * (m.end() - m.start()) + rest[m.end():]
    for m in re.finditer(YEAR, rest):
        year = int(m.group(1))
        points.append((m.start(), date(year, 1, 1), date(year, 12, 31), _role(rest, m.start())))
    rest = re.sub(YEAR + r"(?:\s*(?:год[ау]?|гг?\.?))?", " ", rest)
    points.sort(key=lambda p: p[0])
    if len(points) > 2 or (len(points) == 2 and re.search(r"\bили\b", text[points[0][0]:points[1][0]])):
        raise ValueError("Выберите один период.")
    if len(points) == 2:
        if points[0][1] >= points[1][2]:
            raise ValueError("Конец периода должен быть позже начала.")
        return points[0][1], points[-1][2], rest
    if len(points) == 1:
        _, first, last, role = points[0]
        if role == "start":
            return first, None, rest
        if role == "end":
            return None, last, rest
        return first, last, rest
    relative = re.search(r"(?:последн\w*|прошл\w*)\s+(\d+\s+)?(год|года|лет|месяц\w*|полгода)|(?:за\s+)(год|полгода)\b", rest)
    if re.search(r"\bпрошл(?:ый|ом)\s+год(?:у)?\b", rest):
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), rest
    if relative:
        count = int(relative.group(1) or 1)
        if count > 1200:
            raise ValueError("Слишком длинный период.")
        unit = relative.group(2) or relative.group(3)
        if unit == "полгода":
            count, unit = 6, "месяц"
        if unit.startswith("месяц"):
            months = today.year * 12 + today.month - 1 - count
            start = date(months // 12, months % 12 + 1, min(today.day, calendar.monthrange(months // 12, months % 12 + 1)[1]))
        else:
            start = _shift_years(today, count)
        return start, today, rest.replace(relative.group(), " ")
    return None, None, rest


def _threshold_action(text, previous_end, start, end):
    """К какому действию относится порог RSI: ближайшее слово «покупать» или «продавать».

    Действие перед порогом ищем после предыдущего порога («покупать, когда RSI ниже 30»),
    после порога - только до запятой («ниже 30 покупать, выше 70 продавать», «< 30 - покупка»).
    """
    action = "(" + BUY + ")|(" + SELL + ")"
    candidates = []
    for m in re.finditer(action, text[previous_end:start]):
        candidates.append((start - (previous_end + m.end()), 0, "buy" if m.group(1) else "sell"))
    after = re.split(r"[,.;]", text[end:end + 40])[0]
    if candidates and re.search(r"\b(?:ниже|выше|больше|меньше)\b|[<>]", after):
        return min(candidates)[2]
    if m := re.search(action, after):
        gap = m.start() if not re.match(r"\s*[-\u2013\u2014:]", after) else 0
        candidates.append((gap, 1 if gap else -1, "buy" if m.group(1) else "sell"))
    return min(candidates)[2] if candidates else None


def _amount(match):
    value = float(next(g for g in match.groups() if g).replace(",", "."))
    return int(value) if value.is_integer() else value


def extract_exits(text):
    """Тейк-профит и стоп из текста. Возвращает (exits, текст без этих фраз), чтобы их числа
    не приняли за окно средней или уровень RSI."""
    text = re.sub(r"\s*процент\w*", "%", text)
    exits = {}

    def take(key, pattern, value=_amount):
        nonlocal text
        if m := re.search(pattern, text):
            exits[key] = value(m)
            text = text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]

    take("stop_price", STOP_PRICE)
    take("take_profit_pct", TAKE_PROFIT)
    take("stop_loss_pct", STOP_PCT)
    take("confirm", CONFIRM, lambda m: int(m.group(1)))
    return exits, text


def extract_strategy(text):
    """Вид стратегии и явно названные параметры."""
    numbers = r"(\d{1,3})"
    if re.search(STRATEGY_HINTS["rsi"], text):
        params = {}
        if m := re.search(r"(?:rsi|рси)\s*[(\[]?\s*" + numbers + r"\b|(?:rsi|рси|относительн\w+\s+сил\w*)[^.,;]{0,25}?(?:за|период\w*)\s+" + numbers, text):
            params["period"] = int(m.group(1) or m.group(2))
        previous_end = 0
        for m in re.finditer(r"(?P<below>ниже|меньше|<|до)|(?P<above>выше|больше|>|превыш\w*)", text):
            value = re.match(r"\s*" + numbers + r"(?!\d)", text[m.end():])
            if not value:
                continue
            action = _threshold_action(text, previous_end, m.start(), m.end() + value.end())
            previous_end = m.end() + value.end()
            level = int(value.group(1))
            if m.group("above") and action == "buy":
                return "unsupported", {"message": "Покупка на росте RSI не поддерживается: "
                                                  "RSI-стратегия покупает на перепроданности (низкий RSI)."}
            if m.group("below") and action == "sell":
                return "unsupported", {"message": "Продажа при низком RSI не поддерживается."}
            if m.group("below"):
                params["buy_below"] = level
            elif m.group("above"):
                params["sell_above"] = level
        if m := re.search(r"(?:уровн\w*|rsi(?:\s*\(\d+\))?)\s+(\d{1,2})\s*(?:и|/)\s*(\d{1,2})", text):
            low, high = sorted(int(g) for g in m.groups())
            params.setdefault("buy_below", low)
            params.setdefault("sell_above", high)
        return "rsi", params
    if re.search(r"пробо|пробит|breakout|дончиан|канал\w*\s+цен|максимум|минимум|\bхай\b|(?<!\w)вход\w*\s+(?:за\s+|по\s+)?\d", text):
        params = {}
        if m := re.search(r"максимум\w*\s+(?:за\s+)?(?:последн\w*\s+)?" + numbers + r"|" + numbers + r"\s*-?\s*(?:дневн|сессионн)\w*\s+максимум", text):
            params["entry"] = int(m.group(1) or m.group(2))
        if m := re.search(r"минимум\w*\s+(?:за\s+)?(?:последн\w*\s+)?" + numbers + r"|" + numbers + r"\s*-?\s*(?:дневн|сессионн)\w*\s+минимум", text):
            params["exit"] = int(m.group(1) or m.group(2))
        for key, word in (("entry", r"(?<!\w)вход"), ("exit", r"выход")):
            if m := re.search(word + r"\w*\s+(?:за\s+|по\s+)?" + numbers, text):
                params.setdefault(key, int(m.group(1)))
        if m := re.search(r"(?:breakout|пробо\w*|канал\w*|дончиан\w*)\s+" + numbers + r"\s*(?:/|и)\s*" + numbers, text):
            params.setdefault("entry", int(m.group(1)))
            params.setdefault("exit", int(m.group(2)))
        return "breakout", params
    golden = re.search(GOLDEN_CROSS, text)
    if not golden and not re.search(r"средн|\bsma|\bema|\bma\b|скользящ|мувинг|пересе|\d\s*-?\s*днев[нк]", text):
        return ("buy_hold", {}) if re.search(BUY_HOLD, text) else (None, {})
    params = {"ma": "ema"} if re.search(EMA, text) else {}
    windows = []
    pair = numbers + r"(?:\s*(?:и|/)\s*(\d{1,3}))?"
    for m in re.finditer(r"(?:sma|ema|ma)\s*[-(\[]?\s*" + pair + r"|" + pair
                         + r"\s*-?\s*(?:днев[нк]\w*|дн(?:я|ей|\.)?|день|сесси\w*|период\w*|бар\w*|свеч\w*)"
                         + r"|(?:средн\w*|скользящ\w*|окн\w*|период\w*|длинн\w*|коротк\w*|быстр\w*|медленн\w*)\s+"
                         + r"(?:средн\w*\s+)?(?:за\s+|в\s+|на\s+)?" + pair, text):
        for value in (int(g) for g in m.groups() if g):
            if value not in windows:
                windows.append(value)
    labeled = {}
    for key, words in (("fast", r"быстр|коротк"), ("slow", r"медленн|длинн")):
        if m := re.search(r"(?:" + words + r")\w*\s+(?:средн\w*\s+|sma\s*|ema\s*)?(?:за\s+|в\s+|на\s+)?" + numbers, text):
            labeled[key] = int(m.group(1))
    cross_words = re.search(r"пересе\w*\s+(?:двух\s+)?(?:скользящ\w*\s+|sma\s+|ema\s+)?(?:средн|\d)|быстр\w*|медленн\w*|"
                            r"средн\w*\s+пересека|коротк\w*\s+средн|длинн\w*\s+средн|коротк\w*\s+выше\s+длинн", text)
    if len(windows) > 2:
        return "unsupported", {"message": "В одном правиле можно использовать не больше двух средних."}
    if golden and not windows:
        windows = [50, 200]
    if len(windows) >= 2 or golden or cross_words:
        if len(labeled) == 1 and len(windows) == 2:
            (key, value), = labeled.items()
            other = next(w for w in windows if w != value)
            labeled["slow" if key == "fast" else "fast"] = other
        if len(labeled) == 2:
            params.update(labeled)
        elif len(windows) >= 2:
            params["fast"], params["slow"] = min(windows[:2]), max(windows[:2])
        elif windows:
            params["fast"] = windows[0]
        return "ma_cross", params
    if windows:
        params["window"] = windows[0]
    return "price_ma", params


def incompatible_conditions(text):
    """Проверка ограничений до подстановки стандартных параметров."""
    ma = r"(?:\bsma|\bema|средн|скользящ|мувинг)"
    has_ma = re.search(ma, text)
    if re.search(STRATEGY_HINTS["rsi"], text) and re.search(r"дончиан|пробо[яйею]|breakout", text):
        return "В одном правиле нельзя объединять RSI и пробой."
    if has_ma and re.search(STRATEGY_HINTS["rsi"] + r"|пробо[яйею]|дончиан", text):
        return "В одном правиле нельзя объединять разные индикаторы."
    if re.search(EMA, text) and re.search(r"\bsma|прост\w+\s+средн", text):
        return "Для обеих средних нужен один тип, SMA или EMA."
    if has_ma:
        if pair := re.search(r"(?:sma|ema)\s*\(?(\d+)\)?\s*(?:выше|>)\s*(?:sma|ema)\s*\(?(\d+)", text):
            if int(pair[1]) >= int(pair[2]):
                return "Правило требует, чтобы короткая средняя была выше длинной."
        # «ниже средней продаю» допустимо. Для входа направление противоположное.
        for match in re.finditer(r"(?:ниже|\bпод\b|меньше|<|сверху\s+вниз)", text):
            prefix = re.split(r"[.;]|,\s*(?:а\s+)?(?:если\s+)?(?=прода|выход|закрыва)", text[:match.start()])[-1]
            actions = list(re.finditer(r"(куп|покуп|беру|держ|вход|вхож)|(прода|выхо|вый|закрыва)", prefix))
            suffix = text[match.end():]
            if actions and actions[-1].group(2):
                continue
            if re.match(r"\s*[-—–:]?\s*(?:прода|выход|выхож|закрыва)", suffix):
                continue
            if not actions and re.match(r"[^,.;]{0,32}(?:,\s*|\s+|[-—]\s*)(?:прода|выход|выхож|закрыва)", suffix):
                continue
            if re.search(ma, suffix) or re.search(r"сверху\s+вниз", match.group()) or actions:
                return "Вход ниже средней или на пересечении сверху вниз не поддерживается."
    return None


def extract_rules(raw, today):
    """Черновик правила по одной реплике: только то, что явно есть в тексте."""
    text = normalize(raw)
    for pattern, message in UNSUPPORTED:
        if re.search(pattern, text):
            return {"unsupported": message}
    draft = {}
    tickers = find_tickers(text)
    if len(tickers) > 1:
        return {"unsupported": "За один запуск проверяется одна акция. Назовите одну из: "
                               + ", ".join(tickers) + "."}
    if tickers and tickers[0] != "TRNFP" and re.search(r"преф\w*|привилегир", text):
        return {"unsupported": "Привилегированные акции этого эмитента не поддерживаются."}
    if tickers:
        draft["ticker"] = tickers[0]
    if not tickers or re.search(r"\b(?:и|или|сравн\w*)\b", text):
        latin = {word for word in re.findall(r"\b[A-Z][A-Za-z]{2,9}\b", raw)
                 if word.lower() not in LATIN_TERMS | {"buy", "hold", "and", "stop", "loss", "take", "profit"}
                 and word.upper() not in STOCKS}
        if latin:
            return {"unsupported": f"Акция {', '.join(sorted(latin))} не поддерживается. "
                                   f"Доступны: {', '.join(STOCKS)}."}
    exits, text = extract_exits(text)
    if (not any(k in exits for k in STOP_KEYS) and re.search(r"(?<!без )\b(?:стоп\w*|stop)\b", text)
            or "take_profit_pct" not in exits and re.search(r"(?<!без )\b(?:тейк\w*|take)\b", text)):
        draft["needs_exit"] = True
    try:
        start, end, rest = extract_period(text, today)
    except ValueError:
        draft["needs_dates"] = True
        rest = re.sub(DATE + "|" + YEAR, " ", text)
        start = end = None
    if start:
        draft["start"] = start.isoformat()
    if end:
        draft["end"] = end.isoformat()
    if exits:
        draft["exits"] = exits
    if re.search(r"(?:sma|ema|средн|rsi).*?\bили\b.*?(?:sma|ema|средн|rsi)", rest):
        return {**draft, "needs_strategy": True}
    if problem := incompatible_conditions(rest):
        return {"unsupported": problem}
    kind, params = extract_strategy(rest)
    if kind == "unsupported":
        return {"unsupported": params["message"]}
    if not kind and exits:
        kind, params = "buy_hold", {}
        draft["inferred"] = True
    if kind:
        draft["strategy"] = kind
        draft["params"] = params
    return draft


def merge(drafts):
    """Более поздняя реплика уточняет более раннюю."""
    result = {}
    for draft in drafts:
        if draft.get("unsupported"):
            return {"unsupported": draft["unsupported"]}
        if draft.get("start") or draft.get("end"):
            result.pop("needs_dates", None)
        if draft.get("strategy") and not draft.get("inferred"):
            result.pop("needs_strategy", None)
        if draft.get("exits"):
            result.pop("needs_exit", None)
        # «Купить и держать», выведенное только из стопа в уточнении, не отменяет уже названную стратегию.
        if draft.get("inferred") and result.get("strategy"):
            draft = {k: v for k, v in draft.items() if k not in ("strategy", "params", "inferred")}
        if "strategy" in draft and draft["strategy"] != result.get("strategy"):
            result["params"] = {}
        params = {**result.get("params", {}), **draft.get("params", {})}
        exits = {**result.get("exits", {}), **draft.get("exits", {})}
        if "strategy" in draft:
            result.pop("inferred", None)
        result.update({k: v for k, v in draft.items() if k not in ("params", "exits")})
        if params or "strategy" in result:
            result["params"] = params
        if exits:
            result["exits"] = exits
    return result


LLM_SCHEMA = {
    "type": "object",
    "properties": {
        "ticker": {"type": ["string", "null"]},
        "strategy": {"type": ["string", "null"], "enum": [*STRATEGIES, None]},
        "start": {"type": ["string", "null"]},
        "end": {"type": ["string", "null"]},
        "params": {"type": "object", "properties": {
            **{key: {"type": ["integer", "null"]} for key in
               ("window", "fast", "slow", "period", "buy_below", "sell_above", "entry", "exit")},
            "ma": {"type": ["string", "null"], "enum": ["sma", "ema", None]}}},
        "unsupported": {"type": ["string", "null"]},
    },
    "required": ["ticker", "strategy", "start", "end", "params", "unsupported"],
}


def extract_llm(history, today, feedback=None):
    """Черновик от модели, где оставлено только то, что подтверждается текстом пользователя."""
    system = PROMPT.read_text(encoding="utf-8").format(
        today=today.isoformat(),
        stocks="\n".join(f"{ticker} - {name}" for ticker, (name, _) in STOCKS.items()))
    payload = {"реплики": history}
    if feedback:
        payload["ошибки_прошлой_попытки"] = feedback
    answer = llm.chat_json(system, json.dumps(payload, ensure_ascii=False),
                           LLM_SCHEMA, "parse_strategy", attempt=2 if feedback else 1)
    text = normalize(" ".join(history))
    numbers = {int(n) for n in re.findall(r"\d+", text)}
    if re.search(GOLDEN_CROSS, text):
        numbers |= {50, 200}
    rejected = []
    draft = {}
    if answer.get("unsupported"):
        draft["unsupported"] = str(answer["unsupported"])
    ticker = answer.get("ticker")
    if ticker:
        if ticker in find_tickers(text) or (ticker in STOCKS and ticker.lower() in text):
            draft["ticker"] = ticker
        else:
            rejected.append(f"ticker={ticker}")
    kind = answer.get("strategy")
    if kind in STRATEGIES and not re.search(STRATEGY_HINTS[kind], text):
        rejected.append(f"strategy={kind}")
    elif kind in STRATEGIES:
        draft["strategy"] = kind
        params = {}
        for key, value in (answer.get("params") or {}).items():
            if value is None or key not in defaults(kind):
                continue
            if key == "ma":
                if value == "ema" and not re.search(EMA, text):
                    rejected.append("ma=ema")
                else:
                    params[key] = value
            elif value in numbers:
                params[key] = value
            else:
                rejected.append(f"{key}={value}")
        draft["params"] = params
    relative = re.search(r"последн|прошл\w*\s+\d*\s*(?:год|лет|месяц)|за\s+(?:год|полгода)", text)
    for key in ("start", "end"):
        value = answer.get(key)
        if not value:
            continue
        try:
            day = date.fromisoformat(value)
        except ValueError:
            rejected.append(f"{key}={value}")
            continue
        if str(day.year) in text or relative:
            draft[key] = day.isoformat()
        else:
            rejected.append(f"{key}={value}")
    if rejected:
        log.info("LLM: отброшено значений без опоры в тексте: %s", len(rejected))
    return draft, rejected


def finalize(draft, today):
    """Готовое правило, вопрос пользователю или отказ."""
    if draft.get("unsupported"):
        return {"status": "unsupported", "message": draft["unsupported"]}
    if draft.get("needs_dates") or (draft.get("start") and draft.get("end") and draft["start"] >= draft["end"]) \
            or draft.get("start", "2018") < "2018":
        return {"status": "clarify", "missing": ["dates"],
                "question": "Укажите один корректный период с 2018 года. Например, с января по июнь 2024 года."}
    if draft.get("needs_strategy"):
        return {"status": "clarify", "missing": ["strategy"], "question": "Какое одно правило использовать?"}
    if draft.get("needs_exit"):
        return {"status": "clarify", "missing": ["exits"],
                "question": "Укажите условие выхода с величиной, например «стоп 4%» или «тейк 8%»."}
    missing = [key for key in ("ticker", "strategy") if not draft.get(key)]
    if missing:
        return {"status": "clarify", "missing": missing,
                "question": " ".join(QUESTIONS[key] for key in missing)}
    assumed, notes = [], []
    if draft.get("end") and draft["end"] < "2018-01-01":
        return {"status": "clarify", "missing": ["dates"], "question": "Укажите период с 2018 года."}
    if draft.get("start") and date.fromisoformat(draft["start"]) > today:
        return {"status": "clarify", "missing": ["dates"],
                "question": f"Период с {draft['start'][:4]} года ещё не наступил: данные Мосбиржи есть по "
                            f"{today.isoformat()}. Приложение проверяет правило на прошлых ценах и не "
                            "прогнозирует будущую цену. Укажите прошлый период, например «с 2022 по 2026»."}
    if draft.get("end") and date.fromisoformat(draft["end"]).year > today.year:
        notes.append(f"Конец периода {draft['end']} ещё не наступил, поэтому расчёт сделан по "
                     f"{today.isoformat()} - последний день с данными. Прогноз будущей цены приложение не "
                     "делает: результат показывает, как правило сработало бы в прошлом.")
    end = min(date.fromisoformat(draft["end"]), today) if draft.get("end") else today
    if draft.get("start"):
        start = date.fromisoformat(draft["start"])
        if not draft.get("end"):
            assumed.append("end_date")
    else:
        start = _shift_years(end, DEFAULT_YEARS)
        assumed.append("dates")
    if start.year < 2018:
        return {"status": "clarify", "missing": ["dates"],
                "question": "История начинается в 2018 году. Укажите обе даты в доступном периоде."}
    kind = draft["strategy"]
    params = {k: v for k, v in draft.get("params", {}).items() if k in defaults(kind)}
    assumed += [key for key in STRATEGIES[kind].params if key not in params]
    if draft.get("inferred"):
        assumed.append("strategy")
    exits = draft.get("exits") or {}
    if any(key in exits for key in STOP_KEYS) and "confirm" not in exits:
        assumed.append("confirm")
    try:
        rule = validate_rule({"ticker": draft["ticker"], "start": start.isoformat(),
                              "end": end.isoformat(), "strategy": kind, "params": params, "exits": exits})
    except ValueError as exc:
        return {"status": "clarify", "missing": ["params"], "question": f"{exc} Уточните, пожалуйста."}
    return {"status": "ready", "rule": rule, "assumed": assumed, **({"notes": notes} if notes else {})}


def verify_rule(history, rule, assumed, today):
    """Независимая сверка готового правила с текстом пользователя. Пустой список - правило подтверждено.

    Ловит то, что пропускает пополевая проверка ответа модели: потерянные числа,
    чужую стратегию, тип средней, период без опоры в тексте, расхождение описания с правилом.
    """
    turns = [normalize(turn) for turn in history]
    text = " ".join(turns)
    problems = []
    explicit = merge(extract_rules(turn, today) for turn in history)
    if explicit.get("unsupported"):
        return [explicit["unsupported"]]
    if any(explicit.get(key) for key in ("needs_dates", "needs_strategy", "needs_exit")):
        return ["требуется уточнение условий"]
    if explicit.get("end"):
        explicit["end"] = min(explicit["end"], today.isoformat())
    elif explicit.get("start"):
        explicit["end"] = today.isoformat()
    for key in ("ticker", "strategy", "start", "end"):
        if explicit.get(key) and explicit[key] != rule[key]:
            problems.append(f"{FIELD_NAMES[key]}: в запросе {explicit[key]}, в правиле {rule[key]}")
    if explicit.get("strategy") == rule["strategy"]:
        for key, value in explicit.get("params", {}).items():
            if rule["params"].get(key) != value:
                problems.append(f"{FIELD_NAMES.get(key, key)}: в запросе {value}, в правиле {rule['params'].get(key)}")
    said, used = explicit.get("exits", {}), rule.get("exits", {})
    for key in sorted(set(said) | set(used)):
        if key == "confirm" and key not in said and used.get(key) == 1:
            continue
        if said.get(key) != used.get(key):
            problems.append(f"{FIELD_NAMES[key]}: в запросе {said.get(key, 'нет')}, в правиле {used.get(key, 'нет')}")
    if rule["ticker"] not in find_tickers(text) and rule["ticker"].lower() not in text:
        problems.append(f"акция {rule['ticker']} не упоминается в запросе")
    # Слова «стоп» и «тейк» относятся к выходам, а не к выбору стратегии.
    hints = {**STRATEGY_HINTS, "buy_hold": BUY_HOLD}
    hinted = [turn for turn in turns if any(re.search(hint, turn) for hint in hints.values())]
    if hinted:
        last = hinted[-1]
        if not re.search(hints[rule["strategy"]], last):
            problems.append(f"в запросе нет признаков стратегии «{STRATEGIES[rule['strategy']].title}»")
        if rule["strategy"] == "price_ma" and re.search(r"пересе|крест|быстр|медленн", last):
            problems.append("в запросе пересечение двух средних, а в правиле одна средняя")
    ma = rule["params"].get("ma")
    if ma == "ema" and not re.search(EMA, text):
        problems.append("в правиле экспоненциальная средняя, а в запросе её нет")
    if ma == "sma" and hinted and re.search(EMA, hinted[-1]):
        problems.append("в запросе экспоненциальная средняя, а в правиле простая")
    # Числа стратегии ищутся в тексте без фраз о стопе и тейке: «стоп 3%» не может дать окно средней 3.
    values = {v for v in rule["params"].values() if isinstance(v, int)}
    numbers = []
    for turn in turns:
        rest = extract_exits(turn)[1]
        try:
            rest = extract_period(rest, today)[2]
        except ValueError:
            rest = re.sub(DATE + "|" + YEAR, " ", rest)
        numbers.append(re.findall(r"\d+", rest))
    stated = {int(token) for tokens in numbers for token in tokens}
    if re.search(GOLDEN_CROSS, text):
        stated |= {50, 200}
    for key, value in rule["params"].items():
        if isinstance(value, int) and key not in assumed and value not in stated:
            problems.append(f"{FIELD_NAMES[key]} {value}: этого числа нет в описании правила")
    for i, (turn, tokens) in enumerate(zip(turns, numbers)):
        # Число из ранней реплики может быть заменено новым числом в следующих («лучше SMA 100»).
        overridden = any(numbers[i + 1:])
        for token in tokens:
            if int(token) not in values and not overridden \
                    and not (re.search(GOLDEN_CROSS, turn) and int(token) in (50, 200)):
                problems.append(f"число {token} из запроса не попало в правило")
    relative = re.search(r"последн|прошл|за\s+(?:год|полгода)|полгода", text)
    if "dates" not in assumed:
        if rule["start"][:4] not in text and not relative:
            problems.append(f"начало периода {rule['start']} не следует из запроса")
        if "end_date" not in assumed and rule["end"] != today.isoformat() and rule["end"][:4] not in text \
                and not relative:
            problems.append(f"конец периода {rule['end']} не следует из запроса")
    echo = finalize(merge([extract_rules(f"{describe(rule)} С {rule['start']} по {rule['end']}.", today)]), today)
    if echo.get("rule") != rule:
        problems.append("описание правила в карточке расходится с тем, что будет посчитано")
    return problems


# Режим учёта дохода отделён от правил входа и выхода. Его не выбирает модель.
DIVIDEND_OPTION = re.compile(
    r"\b(?:(?P<off>без(?:\s+уч[её]та)?|не\s+учитыва(?:ть|й)|исключи(?:ть)?)|"
    r"с(?:\s+уч[её]том)?|учти(?:те)?|учитыва(?:ть|й)|включи(?:ть)?)\s+дивиденд(?:ы|ов|ами)\b", re.I)


@logs.stage("parse")
def parse(history, mode="hybrid", today=None):
    """history - реплики пользователя по порядку: исходный запрос и ответы на уточнения."""
    today = today or date.today()
    history = [turn.strip() for turn in history if turn and turn.strip()]
    if len(" ".join(history)) > 3000:
        return {"status": "unsupported", "message": "Сократите описание до 3000 символов.", "mode": mode}
    if not history:
        return {"status": "clarify", "missing": ["ticker", "strategy"],
                "question": "Опишите стратегию: какую акцию, когда покупать и когда продавать.", "mode": mode}
    text = " ".join(history)
    options = {m["off"] is None for m in DIVIDEND_OPTION.finditer(text)}
    if len(options) > 1:
        return {"status": "clarify", "missing": ["check"], "mode": mode,
                "question": "В описании два режима дивидендов. Повторите правило с одним режимом."}
    history = [DIVIDEND_OPTION.sub(" ", turn) for turn in history]
    remaining = re.sub(r"\bбез\s+(?:реинвестирования|налогов)(?:\s+и\s+(?:реинвестирования|налогов))?\b",
                       "", " ".join(history), flags=re.I)
    if re.search(r"реинвест|налог", remaining, re.I):
        return {"status": "unsupported", "mode": mode,
                "message": "Расчёт доступен только без налогов и реинвестирования."}
    rules = merge(extract_rules(turn, today) for turn in history)
    result_meta = {"mode": mode}

    def _merge_with_rules(model):
        if any(rules.get(key) for key in ("needs_dates", "needs_strategy", "needs_exit")):
            return rules
        # Выходы (тейк, стоп) модель не извлекает: они всегда из детерминированного разбора.
        if mode == "llm":
            return {**model, **({"exits": rules["exits"]} if rules.get("exits") else {})}
        # Отказы модели не используются: на dev у qwen2.5:3b их точность около 60%.
        merged = dict(rules)
        if not rules.get("unsupported"):
            for key in ("ticker", "strategy", "start", "end"):
                if not merged.get(key) and model.get(key):
                    merged[key] = model[key]
            if merged.get("strategy") == model.get("strategy"):
                taken = set(rules.get("params", {}).values())
                extra = {k: v for k, v in model.get("params", {}).items()
                         if k not in rules.get("params", {}) and (k == "ma" or v not in taken)}
                merged["params"] = {**extra, **rules.get("params", {})}
        return merged

    if mode == "rules" or (mode == "hybrid" and not llm.configured()):
        draft = rules
        result_meta["mode"] = "rules"
    else:
        try:
            model, rejected = extract_llm(history, today)
            result_meta.update(model=llm.model_name(), rejected=rejected)
        except llm.LLMError as exc:
            if mode == "llm":
                return {"status": "error", "message": str(exc), **result_meta}
            model = {}
            result_meta.update(mode="rules", llm_error=str(exc))
        draft = _merge_with_rules(model)
    result = {**finalize(draft, today), **result_meta}
    if result["status"] == "ready":
        problems = verify_rule(history, result["rule"], result["assumed"], today)
        if problems and result_meta["mode"] != "rules":
            log.warning("Повтор разбора после сверки, ошибок: %d", len(problems))
            result_meta.update(retried=True, retry_problems=problems)
            try:
                model, rejected = extract_llm(history, today, feedback=problems)
                result_meta["rejected"] = rejected
                result = {**finalize(_merge_with_rules(model), today), **result_meta}
                problems = verify_rule(history, result["rule"], result["assumed"], today) if result["status"] == "ready" else []
            except llm.LLMError as exc:
                result_meta["llm_error"] = str(exc)
        if result["status"] == "ready" and problems:
            log.warning("Правило отклонено, ошибок сверки: %d", len(problems))
            result = {"status": "clarify", "missing": ["check"], "problems": problems,
                      "unverified_rule": result["rule"], **result_meta,
                      "question": "Не получилось однозначно понять правило: " + "; ".join(p.rstrip(".") for p in problems)
                                  + ". Опишите правило заново одной фразой или укажите параметры вручную."}
    if re.search(FUTURE, normalize(" ".join(history))):
        result.setdefault("notes", []).append("Приложение не торгует и не выставляет заявки на завтра: оно проверяет, как правило "
                           "сработало бы на истории. Покупка «на открытии» означает открытие дня после сигнала.")
    if options and result["status"] == "ready":
        result["include_dividends"] = options.pop()
    return result
