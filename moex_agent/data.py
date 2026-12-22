"""Дневные свечи акций TQBR из MOEX ISS с локальным кэшем в data/cache."""

import argparse
import csv
import json
import logging
import ssl
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from .universe import STOCKS

log = logging.getLogger(__name__)

CACHE = Path(__file__).resolve().parents[1] / "data" / "cache"
HISTORY_START = date(2018, 1, 1)
CANDLES = "https://iss.moex.com/iss/engines/stock/markets/shares/boards/TQBR/securities/{ticker}/candles.json"
COLUMNS = ("date", "open", "high", "low", "close", "volume")


class DataError(ValueError):
    pass


# Сертификат ISS выпущен Russian Trusted Root CA (Минцифры), которого нет в хранилище Python.
TLS = ssl.create_default_context()
TLS.load_verify_locations(Path(__file__).with_name("certs") / "russian_trusted_root_ca.pem")


def _download(url):
    with urlopen(url, timeout=60, context=TLS) as response:
        return json.load(response)


def _fetch_page(ticker, start, till, offset, attempts=6):
    query = urlencode({"interval": 24, "from": start, "till": till, "start": offset, "iss.meta": "off",
                       "candles.columns": "begin,open,high,low,close,volume"})
    url = CANDLES.format(ticker=ticker) + "?" + query
    for attempt in range(1, attempts + 1):
        try:
            return _download(url)["candles"]
        except (OSError, ValueError, KeyError) as exc:
            log.warning("ISS %s offset=%s, попытка %s: %s", ticker, offset, attempt, exc)
            if attempt == attempts:
                raise DataError(f"MOEX ISS не отвечает для {ticker}. Попробуйте позже.") from exc
            time.sleep(2 * attempt)


def fetch(ticker, start, till):
    """Все дневные свечи за [start, till] постранично."""
    rows = []
    while True:
        page = _fetch_page(ticker, start, till, len(rows))
        columns = page["columns"]
        batch = [dict(zip(columns, values)) for values in page["data"]]
        rows.extend({"date": item["begin"][:10], "open": item["open"], "high": item["high"],
                     "low": item["low"], "close": item["close"], "volume": item["volume"]}
                    for item in batch)
        if not batch:
            return rows
        log.info("ISS %s: %s свечей до %s", ticker, len(rows), rows[-1]["date"])


def _cache_path(ticker):
    return CACHE / f"{ticker}.csv"


def read_cache(ticker):
    path = _cache_path(ticker)
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as file:
        return [{"date": row["date"], **{key: float(row[key]) for key in COLUMNS[1:]}}
                for row in csv.DictReader(file)]


def write_cache(ticker, rows):
    CACHE.mkdir(parents=True, exist_ok=True)
    temp = _cache_path(ticker).with_suffix(".tmp")
    with temp.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: round(value, 6) if key != "date" else value for key, value in row.items()}
                         for row in rows)
    temp.replace(_cache_path(ticker))


def update_cache(ticker, until=None):
    """Докачать свечи после последней даты в кэше."""
    until = until or date.today()
    rows = read_cache(ticker)
    start = date.fromisoformat(rows[-1]["date"]) if rows else HISTORY_START
    if start >= until:
        return rows
    fresh = [row for row in fetch(ticker, start.isoformat(), until.isoformat())
             if all(row[key] is not None for key in COLUMNS[1:]) and row["volume"] > 0]
    merged = {row["date"]: row for row in rows}
    merged.update({row["date"]: row for row in fresh})
    rows = [merged[day] for day in sorted(merged)]
    write_cache(ticker, rows)
    return rows


def load_bars(ticker, start, end, warmup=0, refresh=True):
    """Свечи с start по end плюс warmup сессий перед start для прогрева индикаторов.

    Используем цены ISS без дополнительной корректировки на корпоративные действия.
    """
    rows = read_cache(ticker)
    if refresh and (not rows or rows[-1]["date"] < end):
        try:
            rows = update_cache(ticker, min(date.fromisoformat(end), date.today()))
        except DataError:
            if not rows:
                raise
            log.warning("Использую кэш %s до %s: ISS недоступен", ticker, rows[-1]["date"])
    if not rows:
        raise DataError(f"Нет данных по {ticker}.")
    first = next((i for i, row in enumerate(rows) if row["date"] >= start), None)
    if first is None or rows[first]["date"] > end:
        raise DataError(f"По {ticker} нет торгов в периоде {start} - {end}. "
                        f"Данные есть с {rows[0]['date']} по {rows[-1]['date']}.")
    if warmup >= len(rows):
        raise DataError(f"Для {ticker} не хватает истории. Для прогрева нужно {warmup} сессий, "
                        f"всего доступно {len(rows)}. Уменьшите окно индикатора.")
    if first < warmup:
        raise DataError(f"Для {ticker} не хватает истории до {start}: для индикатора нужно торговых дней до начала "
                        f"периода: {warmup}, есть: {first}. Самое раннее начало для этого правила - {rows[warmup]['date']}.")
    last = max(i for i, row in enumerate(rows) if row["date"] <= end)
    bars = rows[first - warmup:last + 1]
    return bars, {"ticker": ticker, "first_session": rows[first]["date"], "last_session": rows[last]["date"],
                  "warmup": warmup}


def main():
    cli = argparse.ArgumentParser(description="Обновить кэш дневных свечей из MOEX ISS")
    cli.add_argument("tickers", nargs="*", help="по умолчанию все акции из moex_agent/universe.py")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for ticker in args.tickers or STOCKS:
        rows = update_cache(ticker)
        print(f"{ticker}: торговых дней {len(rows)}, {rows[0]['date']} - {rows[-1]['date']}")


if __name__ == "__main__":
    main()
