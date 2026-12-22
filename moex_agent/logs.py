"""Связь событий одного диалога в Streamlit, CLI и оценке."""

import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock
from uuid import uuid4

LOGS = Path(__file__).resolve().parents[1] / "logs"
_current = ContextVar("run_id", default=None)
_lock = Lock()
log = logging.getLogger(__name__)


def new_id():
    return uuid4().hex


@contextmanager
def trace(run_id=None):
    token = _current.set(run_id or new_id())
    try:
        yield _current.get()
    finally:
        _current.reset(token)


def _add_id(record):
    record.run_id = _current.get() or "-"
    return True


def setup(level=logging.INFO):
    with _lock:
        for name, filename, fmt in (
            ("moex_agent", "app.log", "%(asctime)s %(levelname)s run_id=%(run_id)s %(name)s %(message)s"),
            ("moex_agent.calls", "llm.jsonl", "%(message)s"),
        ):
            logger = logging.getLogger(name)
            logger.propagate = name != "moex_agent.calls"
            if any(isinstance(handler, RotatingFileHandler) for handler in logger.handlers):
                continue
            LOGS.mkdir(exist_ok=True)
            handler = RotatingFileHandler(LOGS / filename, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter(fmt))
            handler.addFilter(_add_id)
            logger.addHandler(handler)
            logger.setLevel(level)


def journal(**fields):
    setup()
    logging.getLogger("moex_agent.calls").info(json.dumps({
        "time": datetime.now(timezone.utc).isoformat(), "run_id": _current.get(), **fields,
    }, ensure_ascii=False))


def stage(name):
    """Записывать только метаданные, в том числе при раннем возврате и исключении."""
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            with trace(_current.get()):
                start = time.monotonic()
                details = {"stage": name, "status": "error"}
                try:
                    result = fn(*args, **kwargs)
                    if name == "parse":
                        mode = kwargs.get("mode", args[1] if len(args) > 1 else "hybrid")
                        details.update(requested=mode, mode=result["mode"], status=result["status"],
                                       missing=result.get("missing"), retried=bool(result.get("retried")),
                                       check_failed="unverified_rule" in result, llm_error="llm_error" in result)
                    elif name == "backtest":
                        details.update(status=result["verification"]["status"], rule=result["rule"],
                                       costs=vars(result["costs"]))
                    elif name == "explain":
                        details.update(status="passed" if result["text"] else "failed", source=result["source"],
                                       problems=len(result["problems"]), retried=bool(result.get("retried")))
                    return result
                except Exception as exc:
                    details["error"] = type(exc).__name__
                    raise
                finally:
                    details["latency_ms"] = round((time.monotonic() - start) * 1000, 2)
                    log.info("%s", json.dumps(details, ensure_ascii=False))
        return wrapped
    return decorate
