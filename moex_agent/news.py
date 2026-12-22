"""Заголовки новостей рядом с датой движения цены (Google News RSS) с кэшем на диске.

Совпадение по времени не означает причину: заголовки показываются как контекст.
"""

import json
import logging
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib import error, parse, request

from .universe import mentions, name

log = logging.getLogger(__name__)
CACHE = Path(__file__).resolve().parents[1] / "data" / "news"
FEED = "https://news.google.com/rss/search?"
PER_MOVE = 3
MARKET = re.compile(r"рын\w* акций|фондов\w* рын|индекс\w* мосбирж|imoex|мосбирж\w*", re.IGNORECASE)


def _query(ticker, day):
    after = (day - timedelta(days=2)).isoformat()
    before = (day + timedelta(days=2)).isoformat()
    return f'"{name(ticker)}" акции after:{after} before:{before}'


def fetch(ticker, day):
    """Заголовки за день до, в день и день после движения."""
    url = FEED + parse.urlencode({"q": _query(ticker, day), "hl": "ru", "gl": "RU", "ceid": "RU:ru"})
    req = request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with request.urlopen(req, timeout=15) as response:
        root = ET.fromstring(response.read())
    items = []
    for item in root.findall("./channel/item"):
        source = item.findtext("source") or ""
        title = item.findtext("title") or ""
        published = parsedate_to_datetime(item.findtext("pubDate")).date()
        if source:
            title = re.sub(r"\s+-\s+" + re.escape(source) + r"$", "", title)
        about_company = mentions(ticker, title)
        if abs((published - day).days) > 1 or not (about_company or MARKET.search(title)):
            continue
        items.append({"date": published.isoformat(), "source": source, "link": item.findtext("link"),
                      "title": title, "about_company": about_company})
    items.sort(key=lambda item: (not item["about_company"], abs((date.fromisoformat(item["date"]) - day).days)))
    return items[:PER_MOVE]


def headlines(ticker, day):
    """Заголовки из кэша или из сети. None, если сеть недоступна и кэша нет."""
    path = CACHE / f"{ticker}-{day}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        items = fetch(ticker, date.fromisoformat(day))
    except (error.URLError, OSError, ET.ParseError, TypeError, ValueError) as exc:
        log.warning("Новости %s %s недоступны: %s", ticker, day, exc)
        return None
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    return items


def attach(ticker, moves):
    """Добавить к каждому крупному движению ключ news: список заголовков или None."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(copy_context().run, headlines, ticker, move["date"]) for move in moves]
        found = [job.result() for job in jobs]
    return [{**move, "news": items} for move, items in zip(moves, found)]
