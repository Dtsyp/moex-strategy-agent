"""Акции, которые понимает парсер: тикер, название и формы названия в тексте."""

import re

# Голубые фишки из индекса Мосбиржи, режим торгов TQBR.
STOCKS = {
    "SBER": ("Сбербанк", r"сбер(?!еж)\w*|sber"),
    "GAZP": ("Газпром", r"газпром(?!\s*нефт)\w*|gazp"),
    "LKOH": ("Лукойл", r"лукойл\w*|lkoh"),
    "GMKN": ("Норникель", r"норникел\w*|норильск\w*\s+никел\w*|gmkn"),
    "NVTK": ("Новатэк", r"новат[эе]к\w*|nvtk"),
    "ROSN": ("Роснефть", r"роснефт\w*|rosn"),
    "TATN": ("Татнефть", r"татнефт\w*|tatn"),
    "SNGS": ("Сургутнефтегаз", r"сургутнефтегаз\w*|сургут\w*|sngs"),
    "SIBN": ("Газпром нефть", r"газпром\s*нефт\w*|sibn"),
    "PLZL": ("Полюс", r"полюс\w*|plzl"),
    "YDEX": ("Яндекс", r"яндекс\w*|ydex"),
    "MGNT": ("Магнит", r"магнит(?!огорск)\w*|mgnt"),
    "MTSS": ("МТС", r"мтс|mtss"),
    "CHMF": ("Северсталь", r"северстал\w*|chmf"),
    "NLMK": ("НЛМК", r"нлмк|nlmk"),
    "MAGN": ("ММК", r"ммк|магнитогорск\w*|magn"),
    "ALRS": ("Алроса", r"алрос\w*|alrs"),
    "VTBR": ("ВТБ", r"втб|vtbr"),
    "MOEX": ("Мосбиржа", r"мосбирж\w*|московск\w+\s+бирж\w*|moex"),
    "AFLT": ("Аэрофлот", r"аэрофлот\w*|aflt"),
    "PHOR": ("ФосАгро", r"фосагро|phor"),
    "RUAL": ("Русал", r"русал\w*|rual"),
    "IRAO": ("Интер РАО", r"интер\s*рао|irao"),
    "TRNFP": ("Транснефть", r"транснефт\w*|trnfp"),
}

_PATTERNS = {ticker: re.compile(r"(?<![\w])(?:" + aliases + r")(?![\w])", re.IGNORECASE)
             for ticker, (_, aliases) in STOCKS.items()}


def name(ticker):
    return STOCKS[ticker][0]


def mentions(ticker, text):
    return bool(_PATTERNS[ticker].search(text.replace("ё", "е")))


def find_tickers(text):
    """Тикеры, упомянутые в тексте, в порядке первого упоминания."""
    found = []
    for ticker, pattern in _PATTERNS.items():
        match = pattern.search(text)
        if match:
            found.append((match.start(), ticker))
    tickers = [ticker for _, ticker in sorted(found)]
    # «На Мосбирже» обычно означает площадку, а не акцию MOEX.
    if len(tickers) > 1 and "MOEX" in tickers and re.search(
            r"\bна\s+(?:мосбирже|московской бирже|moex)\b", text, re.IGNORECASE):
        tickers.remove("MOEX")
    return tickers
