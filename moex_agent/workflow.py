"""Один запуск: подтверждённое правило -> данные -> сигналы -> бэктест -> факты отчёта."""

import logging
import time

from . import dividends, logs, news, report
from .data import load_bars
from .engine import Costs, backtest
from .metrics import summarize
from .strategies import indicators, signal_details, validate_rule, warmup
from .verify import verify

log = logging.getLogger(__name__)


@logs.stage("backtest")
def run(rule, costs=Costs(), with_news=True, refresh=True, include_dividends=False):
    """Бэктест правила и удержания акции на тех же сессиях. Ошибки данных - DataError."""
    started = time.monotonic()
    rule = validate_rule(rule)
    bars, meta = load_bars(rule["ticker"], rule["start"], rule["end"], warmup(rule), refresh)
    first = meta["warmup"]
    decisions, reasons = signal_details(rule, bars, first)
    events = dividends.for_period(rule["ticker"], bars, first) if include_dividends else None
    extra = {"events": events} if include_dividends else {}
    strategy = backtest(bars, first, decisions, costs, **extra)
    for trade in strategy["trades"]:
        trade["reason"] = reasons.get(trade["exit_date"], "сигнал правила") if trade["exit_date"] else "открыта"
    buy_hold = backtest(bars, first, [True] * len(decisions), costs, **extra)
    strategy["metrics"], buy_hold["metrics"] = summarize(strategy), summarize(buy_hold)
    facts = report.build(rule, strategy, buy_hold, bars)
    facts["dividends"] = include_dividends
    if include_dividends:
        facts["dividends_until"] = dividends.COVERAGE_END
        if rule["ticker"] == "RUAL" and events:
            facts.setdefault("rule_warnings", []).append(dividends.FX_NOTE)
    verification = verify(rule, bars, first, decisions, strategy, buy_hold, facts, costs, events)
    if with_news and verification["status"] == "passed":
        facts["moves"] = news.attach(rule["ticker"], facts["moves"])
    log.info("run %s %s %s..%s dividends=%s: strategy %.1f%%, buy&hold %.1f%%, %.2f s", rule["ticker"], rule["strategy"],
             meta["first_session"], meta["last_session"], include_dividends, strategy["metrics"]["return_pct"],
             buy_hold["metrics"]["return_pct"], time.monotonic() - started)
    return {"dividends": include_dividends, "rule": rule, "costs": costs, "bars": bars[first:],
            "indicators": {label: line[first:] for label, line in indicators(rule, bars).items()},
            "strategy": strategy, "buy_hold": buy_hold, "facts": facts, "verification": verification}
