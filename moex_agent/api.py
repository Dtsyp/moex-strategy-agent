"""HTTP interface to the same parser, ledger and independent checks as the CLI."""

import json
import os
from datetime import date, timedelta
from pathlib import Path
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import data, explain, llm, logs, news, workflow
from .engine import Costs
from .parser import parse
from .strategies import describe, validate_rule
from .universe import STOCKS

app = FastAPI(title="MOEX Strategy Agent", version="1.0")
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(CORSMiddleware, allow_origins=[
    "https://dtsyp.github.io", "http://localhost:5173", "http://127.0.0.1:5173",
], allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
logs.setup()

_locks = {ticker: Lock() for ticker in STOCKS}
_checked = {}
_running = BoundedSemaphore(3)
_budget = llm.WebBudget()
RunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    run_id: RunId = Field(default_factory=logs.new_id)


class Dialog(Request):
    history: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]] = Field(
        min_length=1, max_length=10)
    mode: Literal["rules", "hybrid", "llm"] = "rules"


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    ticker: str
    strategy: str
    start: str
    end: str
    params: dict[str, int | str] = Field(max_length=6)
    exits: dict[str, int | float] = Field(default_factory=dict, max_length=4)


class Calculation(Request):
    confirmed: Literal[True]
    rule: Rule
    cash: float = Field(default=100000, ge=10000, le=100000000)
    fee: float = Field(default=.0005, ge=0, le=.01)
    slippage: float = Field(default=.001, ge=0, le=.01)
    use_llm: bool = False
    include_dividends: bool = Field(default=False, strict=True)


def refresh(ticker, end):
    """Limit repeat ISS calls on holidays, concurrent requests and outages."""
    with _locks[ticker]:
        rows = data.read_cache(ticker)
        if not rows or rows[-1]["date"] < end:
            if monotonic() >= _checked.get(ticker, 0):
                try:
                    rows = data.update_cache(ticker, date.today())
                except data.DataError:
                    if not rows:
                        raise HTTPException(503, "Котировки временно недоступны.") from None
                _checked[ticker] = monotonic() + 900
        if not rows:
            raise HTTPException(503, "Нет котировок.")
        return rows


@app.get("/v1/runtime")
@app.get("/health")
def health(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok", "model": llm.model_name() if llm.configured() else None,
            "provider": "NeuralDeep" if llm.endpoint() == llm.NEURALDEEP_URL else None,
            "version": os.getenv("RENDER_GIT_COMMIT", "local")[:12], "today": date.today()}


@app.get("/v1/quotes/{ticker}")
def quotes(ticker: str):
    if ticker not in STOCKS:
        raise HTTPException(404, "Неизвестная акция.")
    return refresh(ticker, date.today().isoformat())


@app.post("/v1/parse")
def parse_text(dialog: Dialog):
    with logs.trace(dialog.run_id), _budget.bind():
        result = parse(dialog.history, dialog.mode)
        if result["status"] == "ready":
            result["description"] = describe(result["rule"])
        return {"run_id": dialog.run_id, **result}


@app.post("/v1/backtest")
def calculate(request: Calculation):
    with logs.trace(request.run_id), _budget.bind():
        try:
            rule = validate_rule(request.rule.model_dump())
            if rule["start"] < data.HISTORY_START.isoformat() or rule["end"] > date.today().isoformat():
                raise ValueError("Период должен начинаться с 2018 года и заканчиваться не позднее сегодня.")
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not _running.acquire(blocking=False):
            raise HTTPException(503, "Сервер занят. Повторите расчёт через несколько секунд.")
        try:
            rows = refresh(rule["ticker"], rule["end"])
            costs = Costs(request.cash, request.fee, request.slippage)
            result = workflow.run(rule, costs, with_news=False, refresh=False,
                                  include_dividends=request.include_dividends)
            if result["verification"]["status"] != "passed":
                raise HTTPException(409, "Независимая сверка не пройдена. Отчёт заблокирован.")
            message = explain.explain(result["facts"], use_llm=request.use_llm)
            # Only validated report text and attribution, never raw replies or diagnostics.
            public = ("text", "source", "focus", "model", "response_model", "fallback", "retried", "limited")
            return {**result, "run_id": request.run_id, "description": describe(rule),
                    "explanation": {key: message[key] for key in public if key in message},
                    "cached_until": rows[-1]["date"]}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            _running.release()


@app.get("/v1/news/{ticker}/{day}")
def publications(ticker: str, day: date, run_id: RunId):
    if ticker not in STOCKS or not data.HISTORY_START <= day <= date.today():
        raise HTTPException(404, "Неизвестная бумага или дата.")
    with logs.trace(run_id):
        items = news.headlines(ticker, day.isoformat())
        if items is None:
            raise HTTPException(503, "Источник новостей временно недоступен.")
        return [item for item in items if item.get("source") and (item.get("link") or "").startswith("https://")
                and abs(date.fromisoformat(item["date"]) - day) <= timedelta(days=1)]


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/app/")


# Serve only the checked-in public release, never the checkout or runtime cache.
_SITE = Path(__file__).resolve().parents[1] / "frontend" / "site"
_MARKET = json.loads((_SITE / "market.json").read_text(encoding="utf-8"))


@app.get("/app/market.json", include_in_schema=False)
def market(response: Response):
    # Same-origin clients receive the live public configuration with their first API response.
    return {**_MARKET, "runtime": health(response)}


app.mount("/app", StaticFiles(directory=_SITE, html=True), name="web")
