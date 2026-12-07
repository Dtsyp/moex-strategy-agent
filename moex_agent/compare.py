"""Compare independently computed, unrounded portfolios with absolute tolerances."""

from math import isfinite


TOLERANCES = {
    "price": 0.000001,
    "qty": 1e-8,
    "open_qty": 1e-8,
    "commission": 0.01,
    "cash": 0.01,
    "equity": 0.01,
    "return_pct": 0.001,
    "max_drawdown_pct": 0.001,
    "annualized_return_pct": 0.001,
}
_ABSENT = object()
_NULLABLE = {"peak_date", "trough_date", "recovery_date", "signal_date", "annualized_return_pct"}
_SUMMARY = ("closed_trades", "open_qty", "return_pct", "max_drawdown_pct", "peak_date",
            "trough_date", "recovery_date", "annualized_return_pct")
_SERIES = {
    "fills": ("fill_date", "signal_date", "side", "price", "qty", "commission"),
    "equity": ("date", "cash", "qty", "equity"),
}


def _same(field, left, right):
    if left is _ABSENT or right is _ABSENT:
        return False
    if left is None or right is None:
        return left is right and field in _NULLABLE
    if field in TOLERANCES:
        if not all(type(x) in (float, int) and isfinite(x) for x in (left, right)):
            return False
        return abs(left - right) <= TOLERANCES[field]
    if field == "closed_trades":
        return type(left) is int and type(right) is int and left == right
    return isinstance(left, str) and isinstance(right, str) and left == right


def _printable(value):
    if value is _ABSENT:
        return "<missing>"
    if isinstance(value, float) and not isfinite(value):
        return str(value)
    return value


def _day(a, b, key):
    days = [row[key] for row in (a, b) if isinstance(row, dict) and isinstance(row.get(key), str)]
    if "initial" in days:
        return "initial"
    return min(days) if days else None


def compare(main, ref):
    """Return the earliest dated discrepancy across both strategies and both ledgers."""
    differences = []

    def record(path, day, left, right):
        differences.append({
            "path": path, "date": day, "main": _printable(left), "reference": _printable(right),
        })

    for leg in ("strategy", "buy_hold"):
        left = main.get(leg) if isinstance(main, dict) else None
        right = ref.get(leg) if isinstance(ref, dict) else None
        if not isinstance(left, dict) or not isinstance(right, dict):
            record(leg, None, type(left).__name__, type(right).__name__)
            continue
        for series_name, fields in _SERIES.items():
            a, b = left.get(series_name), right.get(series_name)
            prefix = f"{leg}.{series_name}"
            if not isinstance(a, list) or not isinstance(b, list):
                record(prefix, None, type(a).__name__, type(b).__name__)
                continue
            if series_name == "equity" and (len(a) < 2 or len(b) < 2):
                record(prefix + ".length", None, len(a), len(b))
            for i in range(max(len(a), len(b))):
                row_a = a[i] if i < len(a) else _ABSENT
                row_b = b[i] if i < len(b) else _ABSENT
                event_date = _day(row_a, row_b, fields[0])
                if not isinstance(row_a, dict) or not isinstance(row_b, dict):
                    record(f"{prefix}[{i}]", event_date, row_a, row_b)
                    continue
                for field in fields:
                    val_a, val_b = (row.get(field, _ABSENT) for row in (row_a, row_b))
                    if not _same(field, val_a, val_b):
                        record(f"{prefix}[{i}].{field}", event_date, val_a, val_b)
        for field in _SUMMARY:
            val_a, val_b = (result.get(field, _ABSENT) for result in (left, right))
            if not _same(field, val_a, val_b):
                record(f"{leg}.{field}", None, val_a, val_b)

    first = min(differences, key=lambda d: "" if d["date"] == "initial" else d["date"] or "~",
                default=None)
    return {
        "status": "failed" if differences else "passed",
        "first_difference": first,
        "difference_count": len(differences),
        "tolerances": dict(TOLERANCES),
    }
