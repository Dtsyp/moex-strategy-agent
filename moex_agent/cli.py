"""Проверка правила из терминала: python -m moex_agent.cli "Сбер, цена выше SMA 50, 2023-2024"."""

import argparse
import sys

from . import explain, logs
from .data import DataError
from .engine import Costs
from .parser import parse
from .strategies import describe
from .workflow import run


def main(argv=None):
    cli = argparse.ArgumentParser(description="Проверка торгового правила на акциях Мосбиржи")
    cli.add_argument("text", help="правило обычными словами")
    cli.add_argument("--mode", choices=["rules", "llm", "hybrid"], default="hybrid")
    cli.add_argument("--yes", action="store_true", help="не спрашивать подтверждение правила")
    cli.add_argument("--no-news", action="store_true", help="не искать новости")
    cli.add_argument("--no-dividends", action="store_true", help="считать только изменение цены и издержки")
    args = cli.parse_args(argv)
    logs.setup()
    with logs.trace() as run_id:
        print(f"ID запроса {run_id}")
        return process(args)


def process(args):
    history = [args.text]
    result = parse(history, args.mode)
    while result["status"] == "clarify":
        answer = input(result["question"] + "\n> ").strip()
        if not answer:
            return 1
        history = [answer] if result["missing"] == ["check"] else history + [answer]
        result = parse(history, args.mode)
    if result["status"] != "ready":
        print(result["message"])
        return 1
    for note in result.get("notes", []):
        print(note)
    rule = result["rule"]
    print(f"{describe(rule)} Период {rule['start']} - {rule['end']}.")
    if args.no_dividends and result.get("include_dividends"):
        print("Флаг --no-dividends противоречит описанию правила.")
        return 1
    include = result.get("include_dividends", not args.no_dividends)
    costs = Costs()
    print(f"Капитал {costs.cash:g} ₽, комиссия {costs.fee:.2%}, проскальзывание {costs.slippage:.2%}. "
          f"Дивиденды {'учтены без налогов и реинвестирования' if include else 'отключены'}. "
          "Сигнал по закрытию, исполнение на следующем открытии.")
    if not args.yes and input("Запустить? [Y/n] ").strip().lower() not in ("", "y", "д", "да"):
        return 1
    try:
        result = run(rule, costs=costs, with_news=not args.no_news, include_dividends=include)
    except DataError as exc:
        print(exc)
        return 1
    verification, facts = result["verification"], result["facts"]
    if verification["status"] != "passed":
        print("Автопроверка расчёта не пройдена, отчёт не выводится:")
        for check in verification["checks"]:
            if not check["ok"]:
                print(f"  {check['name']}: {check['detail']}")
        return 2
    for warning in verification["warnings"]:
        print(f"Необычные данные: {warning}")
    for warning in facts.get("rule_warnings", []):
        print(f"Внимание: {warning}")
    out = explain.explain(facts)
    if out["text"] is None:
        print("Вывод не прошёл автопроверку текста: " + "; ".join(out["problems"]))
        return 2
    print(f"Автопроверка пройдена: независимых сверок {len(verification['checks'])}.")
    print()
    print(out["text"])
    for move in facts["moves"]:
        for item in move.get("news") or []:
            print(f"  {item['date']}: {item['title']} ({item['source']}) {item['link']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
