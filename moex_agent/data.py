"""Дневные свечи акций TQBR из MOEX ISS с локальным кэшем в data/cache."""

import argparse
import csv
import json
import logging
import math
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
# Кратности сплитов и консолидаций, которые встречались на Мосбирже.
SPLIT_FACTORS = (2, 3, 4, 5, 10, 20, 25, 50, 100, 1000, 5000)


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
        writer.writerows(rows)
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


def _split_factor(ratio):
    """Кратность сплита, если скачок цены на открытии ей соответствует, иначе None."""
    for factor in SPLIT_FACTORS:
        for value in (factor, 1 / factor):
            if abs(math.log(ratio / value)) < 0.15:
                return value
    return None


def adjust_splits(rows):
    """Пересчитать цены до сплита в масштаб последних цен. Возвращает (свечи, список сплитов)."""
    rows = [dict(row) for row in rows]
    splits = []
    for i in range(len(rows) - 1, 0, -1):
        ratio = rows[i - 1]["close"] / rows[i]["open"]
        if not (ratio > 1.8 or ratio < 0.55):
            continue
        factor = _split_factor(ratio)
        if factor is None:
            continue
        splits.append({"date": rows[i]["date"], "factor": factor})
        for row in rows[:i]:
            for key in ("open", "high", "low", "close"):
                row[key] /= factor
            row["volume"] *= factor
    return rows, sorted(splits, key=lambda item: item["date"])


def load_bars(ticker, start, end, warmup=0, refresh=True):
    """Свечи с start по end плюс warmup сессий перед start для прогрева индикаторов."""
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
    rows, splits = adjust_splits(rows)
    first = next((i for i, row in enumerate(rows) if row["date"] >= start), None)
    if first is None or rows[first]["date"] > end:
        raise DataError(f"По {ticker} нет торгов в периоде {start} - {end}. "
                        f"Данные есть с {rows[0]['date']} по {rows[-1]['date']}.")
    if first < warmup:
        raise DataError(f"Для {ticker} не хватает истории до {start}: нужно {warmup} сессий, "
                        f"есть {first}. Данные есть с {rows[0]['date']}.")
    last = max(i for i, row in enumerate(rows) if row["date"] <= end)
    bars = rows[first - warmup:last + 1]
    return bars, {"ticker": ticker, "first_session": rows[first]["date"], "last_session": rows[last]["date"],
                  "warmup": warmup, "splits": [s for s in splits if s["date"] <= rows[last]["date"]]}


def main():
    cli = argparse.ArgumentParser(description="Обновить кэш дневных свечей из MOEX ISS")
    cli.add_argument("tickers", nargs="*", help="по умолчанию все акции из moex_agent/universe.py")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for ticker in args.tickers or STOCKS:
        rows = update_cache(ticker)
        print(f"{ticker}: {len(rows)} сессий, {rows[0]['date']} - {rows[-1]['date']}")


if __name__ == "__main__":
    main()
