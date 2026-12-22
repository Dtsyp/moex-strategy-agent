"""Версионированный календарь на одну акцию в единицах исторических свечей."""

import csv
from datetime import date
from math import isfinite
from pathlib import Path

from .data import CACHE, DataError
from .universe import STOCKS

CALENDAR = CACHE.parent / "dividends.csv"
COVERAGE_END = "2026-12-22"
FX_NOTE = ("РУСАЛ объявил 0,02 USD на акцию. Для оценки использован курс Банка России на "
           "19.10.2022 (61,7033 ₽ за доллар). Фактическое зачисление могло отличаться.")


def read_calendar(path: Path):
    calendar = {ticker: [] for ticker in STOCKS}
    try:
        with path.open(encoding="utf8", newline="") as src:
            for row in csv.DictReader(src):
                events = calendar[row.pop("ticker")]
                last, ex, record = [date.fromisoformat(row[key]).isoformat()
                                    for key in ("last_buy", "ex_date", "record_date")]
                amount = float(row["rub_per_share"])
                if not ("2018-01-01" <= last < ex <= record <= COVERAGE_END and isfinite(amount)
                        and amount > 0 and (not events or events[-1]["ex_date"] < ex
                                            and events[-1]["record_date"] < record)):
                    raise ValueError
                events.append(dict(last_buy=last, ex_date=ex, record_date=record, rub_per_share=amount))
        if not all(calendar.values()):
            raise ValueError
    except (OSError, TypeError, KeyError, ValueError, csv.Error) as exc:
        raise DataError("Календарь дивидендов недоступен или повреждён. Отключите дивиденды.") from exc
    return calendar


def for_period(ticker, bars, first):
    start, end = bars[first]["date"], bars[-1]["date"]
    if end > COVERAGE_END:
        raise DataError(f"Календарь дивидендов доступен по {COVERAGE_END}. "
                        "Сократите период или отключите дивиденды.")
    events = [e for e in read_calendar(CALENDAR)[ticker] if start <= e["ex_date"] <= end]
    previous = {b["date"]: a["date"] for a, b in zip(bars, bars[1:])}
    for event in events:
        if previous.get(event["ex_date"]) != event["last_buy"]:
            raise DataError(f"У {ticker} пропущена сессия на границе дивиденда {event['ex_date']}.")
    return events
