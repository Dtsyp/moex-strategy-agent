"""Журналы приложения: logs/app.log (события и ошибки) и logs/llm.jsonl (каждый вызов модели)."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGS = Path(__file__).resolve().parents[1] / "logs"


def setup(level=logging.INFO):
    """Писать события пакета moex_agent в logs/app.log. Повторный вызов ничего не добавляет."""
    root = logging.getLogger("moex_agent")
    if any(isinstance(handler, RotatingFileHandler) for handler in root.handlers):
        return
    LOGS.mkdir(exist_ok=True)
    handler = RotatingFileHandler(LOGS / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(level)
