"""Shared confirmation boundary and deterministic report for the two entry points."""
from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from . import engine, reference
from .compare import compare
from .data import load_bars

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    cash: float = 100000.0
    fee: float = 0.0005
    slippage: float = 0.001
    dividends: str = "excluded"


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    return sha256(encoded).hexdigest()


def make_proposal(history, mode, parsed, settings=Settings(), *, revision=None):
    if parsed.get("status") != "ready":
        raise ValueError("Для расчёта требуется полное правило.")
    rule = deepcopy(parsed["rule"])
    scope = json.loads((ROOT / "configs/scope.json").read_text(encoding="utf-8"))
    if (set(rule) != {"symbol", "from", "to", "window", "kind", "on_equal"}
        or rule["symbol"] not in scope["symbols"] or rule["from"] != scope["from"]
        or rule["to"] != scope["to"] or type(rule["window"]) is not int
        or rule["window"] not in scope["windows"] or rule["kind"] != "close_above_sma"
        or rule["on_equal"] != "cash"):
        raise ValueError("Параметры правила выходят за проверенную область.")
    _, meta = load_bars(rule["symbol"])
    content = dict(rule=rule, settings=asdict(settings), data_sha256=meta["sha256"],
                   data_mode="market", parse_mode=mode, model=parsed.get("model"),
                   history=list(history), parse_sha256=digest(parsed),
                   parse_trace={k: deepcopy(parsed[k]) for k in (
                       "run_id", "source_run_id", "model", "mode", "prompt_hash", "schema_hash",
                       "raw", "validated_provider", "guard_applied", "attempts", "latency_ms"
                   ) if k in parsed})
    if revision is not None:
        content["user_revision"] = deepcopy(revision)
    return {**content, "confirmation_id": digest(content)}


def simulate(proposal, confirmed_id):
    content = {k: v for k, v in proposal.items() if k != "confirmation_id"}
    if confirmed_id != proposal["confirmation_id"] or digest(content) != confirmed_id:
        raise ValueError("Подтвердите текущую версию правила и расходов.")
    rule = proposal["rule"]
    bars, meta = load_bars(rule["symbol"])
    if meta["sha256"] != proposal["data_sha256"]:
        raise ValueError("Срез изменился. Заново разберите и подтвердите правило.")
    money = {key: proposal["settings"][key] for key in ("cash", "fee", "slippage")}
    primary = engine.calculate(bars, rule, **money)
    second = reference.calculate(bars, rule, **money)
    verification = compare(primary, second)
    return {**deepcopy(proposal), "run_id": uuid4().hex,
            "engines": {"primary": "cash-qty-v1", "reference": "holding-intervals-v1"},
            **primary, "independent": second, "verification": verification,
            "limits": ["Дробные акции, без плеча и ограничений на лот.",
                       "Дивиденды, налоги и проценты на остаток исключены.",
                       "Поиск новостей в ЧП2 не выполнялся.",
                       "Исторический результат. Не является инвестиционной рекомендацией."]}
