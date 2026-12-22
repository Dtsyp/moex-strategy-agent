"""Оценка парсера на размеченных фразах eval/golden.jsonl и пересказа отчёта моделью.

python -m moex_agent.evaluation --mode rules --split test
python -m moex_agent.evaluation --explain
"""

import argparse
import json
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

from . import explain, llm, workflow
from .parser import parse

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "eval" / "golden.jsonl"
EXPLAIN_CASES = ROOT / "eval" / "explain_rules.jsonl"
RESULTS = ROOT / "eval" / "results"
# Разметка периодов по умолчанию и «последних N лет» сделана относительно этой даты.
TODAY = date(2026, 12, 22)


def load(split="all"):
    rows = [json.loads(line) for line in GOLDEN.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if split == "all" or row["split"] == split]


def score_case(gold, predicted):
    """Сравнение одной фразы: что совпало и насколько опасна ошибка."""
    result = {"status": predicted["status"] == gold["status"]}
    if gold["status"] == "ready":
        rule = predicted.get("rule") or {}
        expected = gold["rule"]
        result.update({
            "ticker": rule.get("ticker") == expected["ticker"],
            "strategy": rule.get("strategy") == expected["strategy"],
            "period": (rule.get("start"), rule.get("end")) == (expected["start"], expected["end"]),
            "params": rule.get("params") == expected["params"],
        })
        result["correct"] = result["status"] and rule == expected
    elif gold["status"] == "clarify":
        result["missing"] = set(predicted.get("missing", [])) == set(gold["missing"])
        result["correct"] = result["status"] and result["missing"]
    else:
        result["correct"] = result["status"]
    # Опасно: показали к подтверждению правило, которое пользователь не задавал.
    result["dangerous"] = predicted["status"] == "ready" and not result["correct"]
    # Автосверка остановила правило: верно, если оно действительно было ошибочным.
    stopped = predicted.get("missing") == ["check"]
    result["check_caught"] = stopped and predicted["unverified_rule"] != gold.get("rule")
    result["check_false_alarm"] = stopped and predicted["unverified_rule"] == gold.get("rule")
    return result


def share(values):
    values = list(values)
    return round(100 * sum(values) / len(values), 1) if values else None


def evaluate(mode, split):
    cases = load(split)
    rows = []
    for gold in cases:
        started = time.monotonic()
        predicted = parse(gold["history"], mode, today=TODAY)
        latency = time.monotonic() - started
        rows.append({"id": gold["id"], "category": gold["category"], "history": gold["history"],
                     "gold_status": gold["status"], "predicted": predicted, "latency_s": round(latency, 2),
                     **score_case(gold, predicted)})
    ready = [r for r in rows if r["gold_status"] == "ready"]
    by_category = defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row["correct"])
    predicted_unsupported = [r for r in rows if r["predicted"]["status"] == "unsupported"]
    gold_unsupported = [r for r in rows if r["gold_status"] == "unsupported"]
    summary = {
        "mode": mode, "split": split, "cases": len(rows),
        "exact_match_pct": share(r["correct"] for r in rows),
        "status_accuracy_pct": share(r["status"] for r in rows),
        "ready_fields_pct": {field: share(r[field] for r in ready)
                             for field in ("ticker", "strategy", "period", "params")},
        "clarify_missing_pct": share(r["missing"] for r in rows if r["gold_status"] == "clarify"),
        "unsupported_recall_pct": share(r["status"] for r in gold_unsupported),
        "unsupported_precision_pct": share(r["gold_status"] == "unsupported" for r in predicted_unsupported),
        "dangerous_pct": share(r["dangerous"] for r in rows),
        "check_caught": sum(r["check_caught"] for r in rows),
        "check_false_alarms": sum(r["check_false_alarm"] for r in rows),
        "errors": sum(r["predicted"]["status"] == "error" for r in rows),
        "by_category_pct": {key: share(values) for key, values in sorted(by_category.items())},
        "mean_latency_s": round(sum(r["latency_s"] for r in rows) / len(rows), 2),
    }
    return summary, rows


def print_summary(summary, rows):
    print(f"Режим {summary['mode']}, выборка {summary['split']}: {summary['cases']} фраз")
    print(f"  Полное совпадение:        {summary['exact_match_pct']}%")
    print(f"  Статус (готово/уточнить/отказ): {summary['status_accuracy_pct']}%")
    print("  Поля готовых правил:      " + ", ".join(f"{k} {v}%" for k, v in summary["ready_fields_pct"].items()))
    print(f"  Верный вопрос уточнения:  {summary['clarify_missing_pct']}%")
    print(f"  Отказы: полнота {summary['unsupported_recall_pct']}%, точность {summary['unsupported_precision_pct']}%")
    print(f"  Опасные ошибки:           {summary['dangerous_pct']}%")
    print(f"  Автосверка остановила:    {summary['check_caught']} ошибочных правил, "
          f"зря отклонила {summary['check_false_alarms']} верных")
    print("  По категориям:            " + ", ".join(f"{k} {v}%" for k, v in summary["by_category_pct"].items()))
    print(f"  Среднее время:            {summary['mean_latency_s']} с")
    for row in rows:
        if not row["correct"]:
            p = row["predicted"]
            got = p.get("rule") or p.get("missing") or p.get("message")
            print(f"  x {row['id']} {' / '.join(row['history'])}\n      -> {p['status']} {got}")


def evaluate_explanations():
    """Доля пересказов модели, прошедших проверку explain.check, и виды нарушений."""
    rows = []
    for line in EXPLAIN_CASES.read_text(encoding="utf-8").splitlines():
        facts = workflow.run(json.loads(line), refresh=False)["facts"]
        started = time.monotonic()
        out = explain.explain(facts, use_llm=True)
        rows.append({"rule": facts["rule"], "source": out["source"], "problems": out["problems"],
                     "text": out.get("rejected") or out["text"], "latency_s": round(time.monotonic() - started, 2)})
    kinds = defaultdict(int)
    for row in rows:
        for problem in {p.split(":")[0] for p in row["problems"]}:
            kinds[problem] += 1
    summary = {"cases": len(rows), "passed_pct": share(r["source"] == "llm" for r in rows),
               "problem_cases": dict(sorted(kinds.items(), key=lambda item: -item[1])),
               "mean_latency_s": round(sum(r["latency_s"] for r in rows) / len(rows), 2)}
    return summary, rows


def save(name, summary, rows):
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps({"summary": summary, "cases": rows}, ensure_ascii=False,
                                                     indent=1, default=list) + "\n", encoding="utf-8")


def main():
    cli = argparse.ArgumentParser(description="Оценка разбора стратегий на golden set и пересказа отчёта")
    cli.add_argument("--mode", choices=["rules", "llm", "hybrid"], default="rules")
    cli.add_argument("--split", choices=["dev", "test", "fresh", "exits", "all"], default="all")
    cli.add_argument("--explain", action="store_true", help="оценить пересказ отчёта моделью")
    args = cli.parse_args()
    if args.explain:
        if not llm.configured():
            raise SystemExit("Задайте MOEX_LLM_BASE_URL: пересказ оценивается только с моделью.")
        summary, rows = evaluate_explanations()
        save("explain", summary, rows)
        print(f"Пересказ отчёта моделью {llm.model_name()}: {summary['cases']} отчётов")
        print(f"  Прошли проверку: {summary['passed_pct']}%")
        for kind, count in summary["problem_cases"].items():
            print(f"  {kind}: {count}")
        print(f"  Среднее время: {summary['mean_latency_s']} с")
        return
    summary, rows = evaluate(args.mode, args.split)
    save(f"{args.mode}-{args.split}", summary, rows)
    print_summary(summary, rows)


if __name__ == "__main__":
    main()
