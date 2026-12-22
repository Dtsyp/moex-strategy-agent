"""Проверка правила из терминала: python -m moex_agent.cli "Сбер, цена выше SMA 50, 2023-2024"."""

import argparse
import sys

from . import explain, logs
from .data import DataError
from .parser import parse
from .strategies import describe
from .workflow import run


def main(argv=None):
    cli = argparse.ArgumentParser(description="Проверка торгового правила на акциях Мосбиржи")
    cli.add_argument("text", help="правило обычными словами")
    cli.add_argument("--mode", choices=["rules", "llm", "hybrid"], default="hybrid")
    cli.add_argument("--yes", action="store_true", help="не спрашивать подтверждение правила")
    cli.add_argument("--no-news", action="store_true", help="не искать новости")
    args = cli.parse_args(argv)
    logs.setup()
    history = [args.text]
    result = parse(history, args.mode)
    while result["status"] == "clarify":
        answer = input(result["question"] + "\n> ").strip()
        if not answer:
            return 1
        history.append(answer)
        result = parse(history, args.mode)
    if result["status"] != "ready":
        print(result["message"])
        return 1
    rule = result["rule"]
    print(f"{describe(rule)} Период {rule['start']} - {rule['end']}.")
    if not args.yes and input("Запустить? [Y/n] ").strip().lower() not in ("", "y", "д", "да"):
        return 1
    try:
        facts = run(rule, with_news=not args.no_news)["facts"]
    except DataError as exc:
        print(exc)
        return 1
    print()
    print(explain.template(facts))
    for move in facts["moves"]:
        for item in move.get("news") or []:
            print(f"  {move['date']}: {item['title']} ({item['source']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
