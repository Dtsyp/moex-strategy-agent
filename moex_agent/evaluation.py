"""Оценка парсера на размеченных фразах eval/golden.jsonl и выбора акцента отчёта моделью.

python -m moex_agent.evaluation --mode rules --split test
python -m moex_agent.evaluation --explain
"""

import argparse
import json
import time
from collections import Counter, defaultdict
from hashlib import sha256
from math import ceil
from datetime import date
from pathlib import Path

from . import explain, llm, logs, workflow
from .data import DataError
from .strategies import validate_rule
from .parser import PROMPT, parse

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "eval" / "golden.jsonl"
EXPLAIN_CASES = ROOT / "eval" / "explain_rules.jsonl"
RESULTS = ROOT / "eval" / "results"
# Разметка периодов по умолчанию и «последних N лет» сделана относительно этой даты.
TODAY = date(2026, 12, 22)


def load(split="all"):
    rows = [json.loads(line) for line in GOLDEN.read_text(encoding="utf-8").splitlines() if line.strip()]
    ids, histories = set(), set()
    for row in rows:
        history = tuple(" ".join(turn.casefold().split()) for turn in row["history"])
        if not history or not all(history) or row["id"] in ids or history in histories:
            raise ValueError(f"Пустая или повторяющаяся запись {row['id']}")
        ids.add(row["id"])
        histories.add(history)
        if row["status"] == "ready":
            if validate_rule(row["rule"]) != row["rule"]:
                raise ValueError(f"Неполный эталон {row['id']}")
        elif row["status"] == "clarify":
            if not row.get("missing"):
                raise ValueError(f"Не задано поле уточнения {row['id']}")
        elif row["status"] != "unsupported":
            raise ValueError(f"Неизвестный статус {row['id']}")
    selected = [row for row in rows if split == "all" or row["split"] == split]
    if not selected:
        raise ValueError(f"Пустая выборка {split}")
    return selected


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
            "exits": bool(rule) and rule.get("exits") == expected.get("exits"),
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
    candidate = predicted.get("unverified_rule")
    stopped = predicted.get("missing") == ["check"] and isinstance(candidate, dict) and bool(candidate)
    result["check_caught"] = stopped and candidate != gold.get("rule")
    result["check_false_alarm"] = stopped and candidate == gold.get("rule")
    return result


def share(values):
    values = list(values)
    return round(100 * sum(values) / len(values), 1) if values else None


def counts(values):
    values = list(values)
    return {"n": sum(values), "N": len(values), "pct": share(values)}


def model_usage(outputs):
    """Идентификатор конфигурации сам по себе не подтверждает участие модели."""
    models = Counter(out["model"] for out in outputs if out.get("model"))
    providers = Counter(out["response_model"] for out in outputs if out.get("model") and out.get("response_model"))
    return {"model": next(iter(models)) if len(models) == 1 else None,
            "models": dict(models), "response_models": dict(providers),
            "retried": sum(bool(out.get("retried")) for out in outputs)}


def evaluate(mode, split, backtests=False):
    if mode != "rules" and not llm.configured():
        raise ValueError("Задайте NEURALDEEP_API_KEY или MOEX_LLM_BASE_URL для оценки с моделью.")
    cases = load(split)
    rows = []
    for gold in cases:
        started = time.monotonic()
        with logs.trace() as run_id:
            predicted = parse(gold["history"], mode, today=TODAY)
        latency = time.monotonic() - started
        rows.append({"id": gold["id"], "run_id": run_id, "split": gold["split"], "category": gold["category"], "history": gold["history"],
                     "gold_status": gold["status"], "predicted": predicted, "latency_s": round(latency, 6),
                     **score_case(gold, predicted)})
        if backtests and gold["status"] == "ready":
            with logs.trace(run_id):
                rows[-1]["backtest"] = check_pipeline(rows[-1])
    ready = [r for r in rows if r["gold_status"] == "ready"]
    eligible = [r for r in rows if r["predicted"]["mode"] == mode
                and (mode == "rules" or r["predicted"].get("model"))
                and not r["predicted"].get("llm_error") and r["predicted"]["status"] != "error"]
    latencies = sorted(row["latency_s"] for row in rows)
    confusion = {status: dict(Counter(row["predicted"]["status"] for row in rows if row["gold_status"] == status))
                 for status in ("ready", "clarify", "unsupported")}
    by_category = defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row["correct"])
    predicted_unsupported = [r for r in rows if r["predicted"]["status"] == "unsupported"]
    gold_unsupported = [r for r in rows if r["gold_status"] == "unsupported"]
    summary = {
        "mode": mode, "split": split, "cases": len(rows),
        "as_of": TODAY.isoformat(), "gold_sha256": sha256(GOLDEN.read_bytes()).hexdigest(),
        "configured_model": llm.model_name() if mode != "rules" else None,
        **model_usage([row["predicted"] for row in rows]),
        "prompt_template_sha256": sha256(PROMPT.read_bytes()).hexdigest() if mode != "rules" else None,
        "effective_modes": dict(Counter(row["predicted"]["mode"] for row in rows)),
        "llm_failures": sum(bool(r["predicted"].get("llm_error")) or r["predicted"]["status"] == "error" for r in rows),
        "completed_in_mode": counts(r["correct"] for r in eligible),
        "exact": counts(r["correct"] for r in rows),
        "dangerous": counts(r["dangerous"] for r in rows),
        "confusion": confusion,
        "by_split": {key: counts(r["correct"] for r in rows if r["split"] == key)
                     for key in sorted({r["split"] for r in rows})},
        "by_status": {key: counts(r["correct"] for r in rows if r["gold_status"] == key) for key in confusion},
        "p95_latency_s": latencies[ceil(len(rows) * .95) - 1],
        "exact_match_pct": share(r["correct"] for r in rows),
        "status_accuracy_pct": share(r["status"] for r in rows),
        "ready_fields_pct": {field: share(r[field] for r in ready)
                             for field in ("ticker", "strategy", "period", "params", "exits")},
        "clarify_missing_pct": share(r["missing"] for r in rows if r["gold_status"] == "clarify"),
        "unsupported_recall_pct": share(r["status"] for r in gold_unsupported),
        "unsupported_precision_pct": share(r["gold_status"] == "unsupported" for r in predicted_unsupported),
        "dangerous_pct": share(r["dangerous"] for r in rows),
        "check_caught": sum(r["check_caught"] for r in rows),
        "check_false_alarms": sum(r["check_false_alarm"] for r in rows),
        "errors": sum(r["predicted"]["status"] == "error" for r in rows),
        "by_category_pct": {key: share(values) for key, values in sorted(by_category.items())},
        "mean_latency_s": round(sum(r["latency_s"] for r in rows) / len(rows), 6),
    }
    if backtests:
        summary["pipeline"] = dict(Counter(r["backtest"]["status"] for r in ready))
    return summary, rows


def check_pipeline(row):
    """Только точные разборы. Данные из репозитория, без сети и генерации текста."""
    if not row["correct"]:
        return {"status": "parse_mismatch"}
    try:
        result = workflow.run(row["predicted"]["rule"], with_news=False, refresh=False)
    except DataError as exc:
        return {"status": "data_unavailable", "reason": str(exc)}
    if result["verification"]["status"] != "passed":
        return {"status": "verification_failed", "checks": result["verification"]["checks"]}
    facts = result["facts"]
    out = explain.explain(facts)
    return {"status": "passed" if out["text"] else "template_failed", "problems": out["problems"],
            "start": facts["first_session"], "end": facts["last_session"], "sessions": facts["sessions"]}


def print_summary(summary, rows):
    print(f"Режим {summary['mode']}, выборка {summary['split']}: {summary['cases']} фраз")
    print(f"  Полное совпадение с учётом сбоев и резерва: {summary['exact']}")
    print(f"  Только завершённые разборы в выбранном режиме: {summary['completed_in_mode']}")
    print(f"  Фактические режимы: {summary['effective_modes']}, сбоев модели: {summary['llm_failures']}")
    print(f"  По выборкам: {summary['by_split']}")
    if "pipeline" in summary:
        print(f"  Отчёты по запросам с эталоном ready: {summary['pipeline']}")
    print(f"  95-й перцентиль времени разбора: {summary['p95_latency_s']} с")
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
    """Результат выбора акцента и фактически показанный текст по каждому правилу."""
    if not llm.configured():
        raise ValueError("Задайте NEURALDEEP_API_KEY или MOEX_LLM_BASE_URL для оценки с моделью.")
    rows = []
    for line in EXPLAIN_CASES.read_text(encoding="utf-8").splitlines():
        with logs.trace() as run_id:
            result = workflow.run(json.loads(line), refresh=False, with_news=False)
        if result["verification"]["status"] != "passed":
            raise ValueError("Отчёт не прошёл сверку")
        facts = result["facts"]
        started = time.monotonic()
        with logs.trace(run_id):
            out = explain.explain(facts, use_llm=True)
        rows.append({"run_id": run_id, "rule": facts["rule"], **out,
                     "latency_s": round(time.monotonic() - started, 6)})
    kinds = Counter(problem for row in rows for problem in set(row["problems"]))
    passed = counts(row["source"] == "llm" and bool(row.get("model")) for row in rows)
    summary = {
        "evaluation": "focus_v1", "cases": len(rows), "configured_model": llm.model_name(),
        **model_usage(rows),
        "gold_sha256": sha256(EXPLAIN_CASES.read_bytes()).hexdigest(),
        "prompt_template_sha256": sha256(explain.PROMPT.read_bytes()).hexdigest(),
        "passed": passed, "passed_pct": passed["pct"],
        "focus_counts": dict(Counter(row["focus"] for row in rows if row.get("focus"))),
        "fallbacks": sum(row["fallback"] for row in rows),
        "errors": sum(not row["text"] for row in rows),
        "problem_cases": dict(kinds), "retry_problem_cases": dict(Counter(
            problem for row in rows for problem in set(row["retry_problems"]))),
        "mean_latency_s": round(sum(row["latency_s"] for row in rows) / len(rows), 6),
    }
    return summary, rows


def save(name, summary, rows):
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps({"summary": summary, "cases": rows}, ensure_ascii=False,
                                                     indent=1, default=list) + "\n", encoding="utf-8")


def check_model(name):
    """Контроль разбора и выбора темы на одних данных для разных серверов."""
    logs.setup()
    text = "Сбер, держать пока цена выше SMA 20 за 2025 год"
    expected = {"ticker": "SBER", "strategy": "price_ma", "params": {"window": 20, "ma": "sma"},
                "start": "2025-01-01", "end": "2025-12-31"}
    draft = parse([text], "llm", today=TODAY)
    if not draft.get("model") or draft.get("llm_error") or draft["mode"] != "llm":
        raise SystemExit("Разбор с моделью не подтверждён. Проверьте журнал logs/llm.jsonl.")
    matched = draft.get("rule") == expected and draft["status"] == "ready"
    print(f"Контрольное правило совпало с эталоном: {matched}. Проверяем отчёты…", flush=True)
    summary, rows = evaluate_explanations()
    save(name, {**summary, "provider": name, "probe": {"text": text, "matched": matched, "result": draft}}, rows)
    accepted = sum(row["source"] == "llm" for row in rows)
    print(f"Принято решений модели: {accepted}/{len(rows)}. Результаты в eval/results/{name}.json")
    if not matched or accepted != len(rows):
        raise SystemExit(1)


def main():
    cli = argparse.ArgumentParser(description="Оценка разбора стратегий на golden set и выбора акцента отчёта")
    cli.add_argument("--mode", choices=["rules", "llm", "hybrid"], default="rules")
    cli.add_argument("--split", choices=["dev", "test", "fresh", "exits", "challenge", "holdout", "all"], default="all")
    cli.add_argument("--explain", action="store_true", help="оценить выбор акцента отчёта моделью")
    cli.add_argument("--backtests", action="store_true", help="проверить готовые правила на локальных свечах")
    args = cli.parse_args()
    logs.setup()
    if (args.mode != "rules" or args.explain) and not llm.configured():
        cli.error("Для оценки модели задайте NEURALDEEP_API_KEY или MOEX_LLM_BASE_URL. Для проверки без модели выберите --mode rules.")
    if args.explain:
        summary, rows = evaluate_explanations()
        save("explain", summary, rows)
        print(f"Выбор акцента, настроена модель {llm.model_name()}, отчётов {summary['cases']}")
        print(f"  Повторы {summary['retried']}, переходы на шаблон {summary['fallbacks']}, без текста {summary['errors']}")
        print(f"  Прошли проверку: {summary['passed_pct']}%")
        for kind, count in summary["problem_cases"].items():
            print(f"  {kind}: {count}")
        print(f"  Среднее время: {summary['mean_latency_s']} с")
        if summary["errors"] or summary["fallbacks"]:
            raise SystemExit(1)
        return
    summary, rows = evaluate(args.mode, args.split, args.backtests)
    save(f"{args.mode}-{args.split}", summary, rows)
    print_summary(summary, rows)
    if summary["llm_failures"] or (args.backtests and set(summary["pipeline"]) & {"verification_failed", "template_failed"}):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
