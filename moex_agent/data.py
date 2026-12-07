"""Pinned MOEX ISS inputs and deterministic Q1 2024 preprocessing (stdlib)."""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
FIELDS = ("board", "secid", "date", "begin", "end", "open", "high", "low", "close", "volume", "value")
PRICES = ("open", "high", "low", "close")


def sha256(payload):
    return hashlib.sha256(payload).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(payload)
            temp.flush()
        except BaseException:
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def checked_bytes(path, expected):
    if not path.is_file():
        raise ValueError(f"Файл {path.name} отсутствует. Восстановите срез: python -m moex_agent.data --fetch")
    payload = path.read_bytes()
    if sha256(payload) != expected:
        raise ValueError(f"Ошибка SHA-256: {path.name}. Исходная версия отличается от закреплённой.")
    return payload


def table(payload, section):
    rows = json.loads(payload)[section]
    columns = rows["columns"]
    if len(set(columns)) != len(columns):
        raise ValueError(f"Повтор имён столбцов ISS в {section}")
    return (dict(zip(columns, values, strict=True)) for values in rows["data"])


def checked_quote(row):
    for key in (*PRICES, "volume", "value"):
        value = row[key]
        if key == "value" and value is None:
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(f"Некорректное число {key} за {row['date']}")
        if value < 0 or (key in PRICES and value == 0):
            raise ValueError(f"Знак {key} за {row['date']}")
    if not (row["low"] <= min(row["open"], row["close"]) <=
            max(row["open"], row["close"]) <= row["high"]):
        raise ValueError(f"Нарушены границы OHLC за {row['date']}")


def normalize(symbol, candles, history, calendar, scope):
    first, last = scope["warmup_from"], scope["to"]
    unique, reported = {}, {}
    total = selected = duplicates = 0
    for candle in table(candles, "candles"):
        total += 1
        begin = datetime.fromisoformat(candle["begin"])
        day = begin.date().isoformat()
        if not first <= day <= last:
            continue
        end = datetime.fromisoformat(candle["end"])
        if end < begin or end.date() != begin.date():
            raise ValueError(f"Недопустимые границы дневной свечи {day}")
        selected += 1
        row = {"board": scope["board"], "secid": symbol, "date": day}
        row.update({key: candle.get(key) for key in FIELDS[3:]})
        checked_quote(row)
        if day in unique:
            if unique[day] != row:
                raise ValueError(f"Конфликт свечей {symbol} {day}")
            duplicates += 1
        unique[day] = row
    for record in table(history, "history"):
        day = record["TRADEDATE"]
        if not first <= day <= last:
            continue
        if record["SECID"] != symbol or record["BOARDID"] != scope["board"]:
            raise ValueError(f"Неверная бумага или режим торгов в history за {day}")
        # The pinned history pages use TRADINGSESSION=3 (all sessions).
        if record["TRADINGSESSION"] != 3:
            raise ValueError(f"Неожиданная сессия ISS history за {day}")
        quote = {key: record[key.upper()] for key in (*PRICES, "volume", "value")}
        if day in reported and quote != reported[day]:
            raise ValueError(f"Конфликт ISS history {day}")
        reported[day] = quote
    dates = sorted(unique)
    if dates != calendar or sorted(reported) != calendar:
        raise ValueError(f"Сессии {symbol} расходятся с календарём TQBR")
    rows = [unique[d] for d in dates]
    for row in rows:
        if any(row[key] != value for key, value in reported[row["date"]].items() if key != "value" or row["value"] is not None):
            raise ValueError(f"Свеча {symbol} {row['date']} расходится с независимой таблицей history")
    for prev, current in zip(rows, rows[1:]):
        # A large jump requires a new, explicitly reviewed version of the snapshot.
        if max(abs(current[k] / prev["close"] - 1) for k in ("open", "close")) >= 0.15:
            raise ValueError(f"Требуется проверка корпоративных событий {symbol} {current['date']}")
    warmup = sum(d < scope["from"] for d in dates)
    if warmup < max(scope["windows"]) - 1:
        raise ValueError(f"Недостаточно сессий для прогрева {symbol}")
    quality = {
        "raw_candle_page_rows": total, "selected_before_dedup": selected, "identical_duplicates": duplicates,
        "validated_rows": len(rows), "warmup_sessions": warmup, "report_sessions": len(rows)-warmup,
        "first_session": dates[0], "last_session": dates[-1], "first_report_session": dates[warmup],
        "cross_checked_with_history": len(reported), "missing_sessions": 0,
        "flagged_absolute_gaps_or_close_moves_ge_15pct": 0,
    }
    return rows, quality


def canonical_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def materialize(source, raw_dir=None, fetch=False):
    dest = DATA / source["file"]
    if dest.exists():
        return checked_bytes(dest, source["sha256"])
    if raw_dir is not None:
        for name in (Path(source["file"]).name, Path(source["upstream_path"]).name):
            candidate = raw_dir / name
            if candidate.exists():
                body = checked_bytes(candidate, source["sha256"])
                atomic_write(dest, body)
                return body
    if not fetch:
        return checked_bytes(dest, source["sha256"])
    with urlopen(Request(source["url"], headers={"User-Agent": "MOEX-Strategy-Agent/1.0"}), timeout=20) as result:
        payload = result.read()
    if sha256(payload) != source["sha256"]:
        raise ValueError(f"ISS вернул другую редакцию страницы {dest.name}; закреплённые данные не изменены")
    atomic_write(dest, payload)
    return payload


def collect(raw_dir=None, fetch=False):
    source_map = read_json(DATA / "sources.json")
    scope = read_json(ROOT / "configs/scope.json")
    calendar = read_json(DATA / "calendar.json")["sessions"]
    result = {}
    for symbol in scope["symbols"]:
        pages = source_map["pages"][symbol]
        candles = materialize(pages["candles"], raw_dir, fetch)
        history = materialize(pages["history"], raw_dir, fetch)
        rows, report = normalize(symbol, candles, history, calendar, scope)
        result[symbol] = canonical_csv(rows), report
    return result


def prepare(raw_dir=None, fetch=False):
    """Rebuild both immutable CSVs, verifying all inputs before replacing either."""
    manifest = read_json(DATA / "manifest.json")
    checked_bytes(DATA / "sources.json", manifest["sources_sha256"])
    checked_bytes(DATA / "calendar.json", manifest["calendar_sha256"])
    checked_bytes(ROOT / "configs/scope.json", manifest["scope_sha256"])
    qualities = read_json(DATA / "quality.json")
    result = collect(Path(raw_dir) if raw_dir else None, fetch)
    for symbol, (payload, quality) in result.items():
        if sha256(payload) != manifest["symbols"][symbol]["sha256"] or quality != qualities[symbol]:
            raise ValueError(f"Предобработка {symbol} расходится с закреплённым результатом")
    for symbol, (payload, _) in result.items():
        atomic_write(DATA / manifest["symbols"][symbol]["file"], payload)
    return {s: item[1] for s, item in result.items()}


def load_bars(symbol, dataset="market"):
    manifest = read_json(DATA / "manifest.json")
    if symbol not in manifest["symbols"]:
        raise ValueError(f"Недоступный инструмент {symbol}")
    if dataset == "market":
        meta = manifest["symbols"][symbol]
    elif dataset == "fixture":
        meta = manifest["fixtures"][symbol]
    else:
        raise ValueError(f"Неизвестный набор {dataset}")
    body = checked_bytes(DATA / meta["file"], meta["sha256"])
    reader = csv.DictReader(io.StringIO(body.decode("utf-8"), newline=""))
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError("Некорректная схема CSV")
    rows = []
    for row in reader:
        if row["secid"] != symbol or row["board"] != meta["board"]:
            raise ValueError("SECID/режим торгов не совпадает с манифестом")
        for k in (*PRICES, "volume", "value"):
            row[k] = float(row[k]) if row[k] else None
        checked_quote(row)
        rows.append(row)
    return rows, dict(meta, symbol=symbol, dataset=dataset)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Восстановление закреплённого среза ISS за I квартал 2024")
    method = cli.add_mutually_exclusive_group()
    method.add_argument("--fetch", action="store_true", help="при отсутствии страницы запросить её у ISS по URL из манифеста")
    method.add_argument("--offline", action="store_true", help="проверить исходники и переcобрать оба CSV без сети")
    cli.add_argument("--raw-dir", type=Path, help="папка с четырьмя страницами из источников манифеста")
    args = cli.parse_args()
    try:
        print(json.dumps(prepare(args.raw_dir, args.fetch), ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError) as error:
        cli.exit(1, f"Данные не подготовлены: {error}\n")
