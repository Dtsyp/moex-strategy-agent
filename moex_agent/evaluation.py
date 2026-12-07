"""Seal predictions from one mode, or rescore the saved bytes without a model."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


MODES = ("live", "template")
VALID = {"ready", "clarify", "unsupported"}
RULE_FIELDS = ("symbol", "from", "to", "kind", "window", "on_equal")
ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval"
DEFAULT_RUN = EVAL / "runs" / "cp2"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def record_digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def frozen_corpus(corpus=EVAL):
    freeze = read_json(corpus / "freeze.json")
    gold_path = corpus / "gold.jsonl"
    rubric_path = corpus / "rubric.md"
    if not rubric_path.exists():
        rubric_path = EVAL / "rubric.md"
    for path, field in ((gold_path, "gold_sha256"), (rubric_path, "rubric_sha256")):
        if digest(path) != freeze[field]:
            raise ValueError(f"Изменился замороженный файл {path.name}")
    gold = read_lines(gold_path)
    if len({g["id"] for g in gold}) != len(gold) or Counter(g["gold_status"] for g in gold) != freeze["expected"]:
        raise ValueError("Нарушена структура корпуса")
    return freeze, gold


def run(mode, out, corpus=EVAL):
    from .parser import parse

    freeze, gold = frozen_corpus(corpus)
    scope_hash = freeze.get("scope_sha256")
    if scope_hash and digest(ROOT / "configs" / "scope.json") != scope_hash:
        raise ValueError("Область приложения изменилась после заморозки корпуса")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{mode}.jsonl"
    manifest = out / f"{mode}.manifest.json"
    partial = out / f"{mode}.partial.jsonl"
    if path.exists() or manifest.exists():
        raise FileExistsError("Этот прогон уже сохранён. Выберите новый --out.")
    start = datetime.now(timezone.utc).isoformat()
    parser_hash = digest(ROOT / "moex_agent" / "parser.py")
    # Retain a partial transcript if an external process stops the experiment.
    with partial.open("x", encoding="utf-8") as handle:
        for g in gold:
            try:
                response = parse([g["text"]], mode=mode)
            except Exception as exc:
                # An internal exception has unknown transport state, so it cannot confirm a live call.
                response = {"status": "error", "error": type(exc).__name__, "mode": mode, "attempts": 0}
            if response.get("mode", mode) != mode:
                raise ValueError("Парсер вернул результат другого режима")
            disposition = response["status"]
            if mode == "live" and response.get("attempts") == 0 and disposition == "error":
                disposition = "not_run"
            row = {"id": g["id"], "mode": mode, "gold_sha256": freeze["gold_sha256"],
                   "parser_sha256": parser_hash, "disposition": disposition, "response": response}
            handle.write(canonical(row) + "\n")
            handle.flush()
    if digest(ROOT / "moex_agent" / "parser.py") != parser_hash:
        raise ValueError("Код парсера изменился во время прогона")
    rows = read_lines(partial)
    versions = {}
    for field in ("prompt_hash", "schema_hash", "model"):
        values = sorted({r["response"][field] for r in rows if r["response"].get(field)})
        if len(values) > 1:
            raise ValueError(f"Значение {field} изменилось во время прогона")
        versions[field] = values
    seal = {"id": str(uuid4()), "mode": mode, "corpus_version": freeze["version"],
            "gold_sha256": freeze["gold_sha256"], "rubric_sha256": freeze["rubric_sha256"],
            "parser_sha256": parser_hash, "versions": versions, "predictions_sha256": digest(partial),
            "start_utc": start, "end_utc": datetime.now(timezone.utc).isoformat(), "rows": len(rows)}
    if scope_hash:
        seal["scope_sha256"] = scope_hash
    partial.rename(path)
    write_json(manifest, seal)
    print(f"{mode}: {len(rows)} ID, {path}, sha256={seal['predictions_sha256']}")


def authentic(response):
    """A provider response can be genuine even if the content fails schema validation."""
    return response.get("mode") == "live" and response.get("attempts", 0) > 0 and bool(response.get("raw"))


def fraction(n, total):
    return {"n": n, "N": total}


def summarize(gold, rows, mode, judgments):
    if [r["id"] for r in rows] != [g["id"] for g in gold]:
        raise ValueError("Нарушен состав или порядок ID")
    statuses = Counter()
    fields = Counter()
    exact = 0
    structured = Counter()
    symbol_hits = Counter()
    symbol_sizes = Counter()
    errors = []
    no_answer = []
    human_hits = Counter()
    human_seen = Counter()
    groups = Counter(g["gold_status"] for g in gold)
    total = len(rows)
    attempted = real = retries = 0
    for g, r in zip(gold, rows):
        if r["mode"] != mode:
            raise ValueError("Смешаны разные режимы")
        answer = r["response"]
        state = r["disposition"]
        statuses[state] += 1
        attempts = answer.get("attempts", 0)
        real += int(authentic(answer))
        attempted += int(attempts > 0)
        retries += max(0, attempts - 1)
        label = g["gold_status"]
        if label == "ready":
            rule = answer.get("rule", {}) if state == "ready" else {}
            sym = g["gold_rule"]["symbol"]
            symbol_sizes[sym] += 1
            symbol_hits[sym] += int(rule.get("symbol") == sym)
            for field in RULE_FIELDS:
                fields[field] += int(rule.get(field) == g["gold_rule"][field])
            correct = rule == g["gold_rule"]
            exact += int(correct)
        elif label == "clarify":
            correct = state == label and set(answer.get("missing", [])) == set(g["required_fields"])
        else:
            correct = state == label
        structured[label] += int(correct)
        if state in {"not_run", "error"}:
            no_answer.append(g["id"])
        elif not correct:
            errors.append(g["id"])
        judgment = judgments.get((mode, g["id"]))
        if judgment:
            if label == "ready" or judgment["prediction_sha256"] != record_digest(r):
                raise ValueError("Решение человека относится к другому ответу")
            human_seen[label] += 1
            human_hits[label] += int(correct and judgment["passed"])

    measured = mode in {"template", "recorded_guard"} or real > 0
    out = {"planned": total, "status_counts": dict(statuses), "schema_accepted": fraction(sum(statuses[s] for s in VALID), total),
           "quality_status": "measured_against_provisional_gold" if measured else "not_measured",
           "human_label_review": "pending", "structural_errors": errors, "without_usable_answer": no_answer}
    if mode == "live":
        out.update({"actually_attempted": fraction(attempted, total), "genuine_responses": fraction(real, total), "retries": retries})
    elif mode == "template":
        # Abstentions use a separate status or an explicit marker from the adapter.
        abstentions = sum(r["disposition"] == "abstain" or bool(r["response"].get("abstained")) for r in rows)
        substantive = sum(r["disposition"] in VALID and not r["response"].get("abstained") for r in rows)
        out.update({"substantive": fraction(substantive, total), "abstentions": abstentions})
    if measured:
        out.update({"exact_ready": fraction(exact, groups["ready"]),
                    "ready_fields": {f: fraction(fields[f], groups["ready"]) for f in RULE_FIELDS},
                    "symbol_by_gold_ticker": {s: fraction(symbol_hits[s], n) for s, n in sorted(symbol_sizes.items())},
                    "clarify_status_and_fields": fraction(structured["clarify"], groups["clarify"]),
                    "unsupported_status": fraction(structured["unsupported"], groups["unsupported"])})
        out["human_semantics"] = {}
        for label in ("clarify", "unsupported"):
            reviewed = human_seen[label]
            out["human_semantics"][label] = {
                "status": "measured" if reviewed == groups[label] else "partially_measured" if reviewed else "not_assessed",
                "reviewed": fraction(reviewed, groups[label]), "confirmed_correct": fraction(human_hits[label], groups[label]) if reviewed else None,
            }
    return out


def provider_rows(rows):
    """Extract the provider decision before the application's semantic guard."""
    baseline = []
    for row in rows:
        answer = row["response"]
        provider = answer.get("validated_provider")
        if not isinstance(provider, dict) or provider.get("status") not in VALID:
            provider = {"status": "not_run" if row["disposition"] == "not_run" else "error"}
        response = {**provider, "mode": "live", "attempts": answer.get("attempts", 0), "raw": answer.get("raw")}
        baseline.append({**row, "disposition": provider["status"], "response": response})
    return baseline


def load_judgments(path, freeze, gold):
    judgments = {}
    for j in read_lines(path):
        key = j["mode"], j["id"]
        if (key in judgments or j["mode"] not in MODES or j["id"] not in {g["id"] for g in gold}
                or j.get("reviewer_type") != "human" or not j.get("reviewer") or not j.get("rationale")
                or type(j.get("passed")) is not bool or j.get("rubric_sha256") != freeze["rubric_sha256"]):
            raise ValueError("Решение человека неполно, дублируется или относится к другой рубрике")
        judgments[key] = j
    return judgments


def sealed_rows(run_dir, mode, freeze):
    path = run_dir / f"{mode}.jsonl"
    seal = read_json(run_dir / f"{mode}.manifest.json")
    if (seal["mode"] != mode or seal.get("scope_sha256") != freeze.get("scope_sha256")
            or digest(path) != seal["predictions_sha256"] or seal["gold_sha256"] != freeze["gold_sha256"]
            or seal["rubric_sha256"] != freeze["rubric_sha256"] or seal["corpus_version"] != freeze["version"]):
        raise ValueError("Контрольные суммы или версии прогона расходятся")
    rows = read_lines(path)
    if len(rows) != seal["rows"] or any(r["gold_sha256"] != freeze["gold_sha256"] or r["parser_sha256"] != seal["parser_sha256"] for r in rows):
        raise ValueError("Запись относится к иной версии корпуса или парсера")
    for field, values in seal["versions"].items():
        if sorted({r["response"][field] for r in rows if r["response"].get(field)}) != values:
            raise ValueError(f"Расхождение версий {field}")
    return rows, seal


def score(run_dir, modes, corpus=EVAL):
    freeze, gold = frozen_corpus(corpus)
    judgment_path = run_dir / "judgments.jsonl"
    judgments = load_judgments(judgment_path, freeze, gold) if judgment_path.exists() else {}
    result = {"corpus_version": freeze["version"], "gold_sha256": freeze["gold_sha256"], "rubric_sha256": freeze["rubric_sha256"],
              "judgments_sha256": digest(judgment_path) if judgment_path.exists() else None, "modes": {}}
    for mode in modes:
        rows, seal = sealed_rows(run_dir, mode, freeze)
        stats = summarize(gold, rows, mode, judgments)
        if mode == "live":
            provider = provider_rows(rows)
            stats["provider_before_guard"] = summarize(gold, provider, mode, {})
            stats["guard_changed_ids"] = [
                row["id"] for row, orig in zip(rows, provider)
                if row["disposition"] in VALID and any(row["response"].get(k) != orig["response"].get(k)
                                                       for k in ("status", "missing", "rule"))
            ]
        result["modes"][mode] = {"predictions_sha256": seal["predictions_sha256"], **stats}
    return result


def decision(answer):
    fields = ("status", "rule", "missing", "question", "reason", "error", "error_type")
    return {key: answer[key] for key in fields if key in answer}


def rescore_guard(run_dir, corpus):
    from .parser import validate_recorded_provider

    freeze, gold = frozen_corpus(corpus)
    rows, seal = sealed_rows(run_dir, "live", freeze)
    if [r["id"] for r in rows] != [g["id"] for g in gold]:
        raise ValueError("Не совпали ID исходного эксперимента")
    versions = seal["versions"]
    if any(len(versions.get(k, [])) != 1 for k in ("model", "prompt_hash", "schema_hash")):
        raise ValueError("Требуется однозначная версия провайдера, схемы и промпта")
    if freeze.get("scope_sha256") and digest(ROOT / "configs" / "scope.json") != freeze["scope_sha256"]:
        raise ValueError("Область корпуса расходится с текущей конфигурацией")
    parser_path = ROOT / "moex_agent" / "parser.py"
    guard_hash = digest(parser_path)
    output = []
    score_rows = []
    changed = []
    for sample, row in zip(gold, rows):
        prior = row["response"]
        attempts = prior.get("attempts_log", [])
        if (row["mode"] != "live" or not authentic(prior) or not isinstance(prior["raw"], str)
                or len(attempts) != prior["attempts"] or attempts[-1].get("raw") != prior["raw"]
                or prior.get("model") != versions["model"][0] or attempts[-1].get("reported_model") != versions["model"][0]):
            raise ValueError(f"{sample['id']}: нет подтверждённого ответа указанной модели")
        derived = validate_recorded_provider([sample["text"]], prior["raw"])
        for k in ("prompt_hash", "schema_hash"):
            if prior.get(k) != versions[k][0] or derived.get(k) != versions[k][0]:
                raise ValueError(f"{sample['id']}: текущая версия {k} расходится с источником")
        if derived.get("validated_provider") != prior.get("validated_provider"):
            raise ValueError(f"{sample['id']}: исходный ответ не воспроизводит записанный результат проверки схемы")
        before, after = decision(prior), decision(derived)
        if after != before:
            changed.append(sample["id"])
        output.append({"id": sample["id"], "source_run_id": prior["run_id"],
                       "raw_sha256": hashlib.sha256(prior["raw"].encode()).hexdigest(),
                       "previous_decision": before, "current_decision": after})
        score_rows.append({"id": sample["id"], "mode": "recorded_guard", "response": after, "disposition": after["status"]})
    if digest(parser_path) != guard_hash:
        raise ValueError("Код проверки изменился во время пересчёта")
    return {"evaluation_mode": "offline_guard_on_recorded_live_responses", "new_model_calls": 0,
            "source": {"run_id": seal["id"], "source_mode": "live", "model": versions["model"][0],
                       "input_count": len(rows), "manifest_sha256": digest(run_dir / "live.manifest.json"),
                       "predictions_sha256": seal["predictions_sha256"], "parser_sha256": seal["parser_sha256"],
                       "prompt_hash": versions["prompt_hash"][0], "schema_hash": versions["schema_hash"][0]},
            "guard_parser_sha256": guard_hash, "gold_sha256": freeze["gold_sha256"], "rubric_sha256": freeze["rubric_sha256"],
            "corpus_version": freeze["version"], "changed_ids": changed,
            "metrics": summarize(gold, score_rows, "recorded_guard", {}), "decisions": output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run_cmd = sub.add_parser("run")
    run_cmd.add_argument("--mode", required=True, choices=MODES)
    run_cmd.add_argument("--out", type=Path, default=DEFAULT_RUN)
    score_cmd = sub.add_parser("score")
    score_cmd.add_argument("--mode", choices=MODES)
    score_cmd.add_argument("--run", type=Path, default=DEFAULT_RUN)
    score_cmd.add_argument("--output", type=Path)
    guard_cmd = sub.add_parser("rescore-guard", help="Проверить текущим кодом сохранённые ответы без вызова модели")
    guard_cmd.add_argument("--run", type=Path, required=True)
    target = guard_cmd.add_mutually_exclusive_group()
    target.add_argument("--output", type=Path)
    target.add_argument("--check", type=Path, help="Сверить пересчёт с сохранённым результатом")
    for command in (run_cmd, score_cmd, guard_cmd):
        command.add_argument("--corpus", type=Path, default=EVAL, help="Папка с gold.jsonl и freeze.json")
    args = parser.parse_args()
    if args.command == "run":
        run(args.mode, args.out, args.corpus)
        return
    if args.command == "rescore-guard":
        result = rescore_guard(args.run, args.corpus)
        if args.check:
            if result != read_json(args.check):
                raise ValueError("Сохранённая оценка итоговой проверки не совпала с пересчётом")
            print(f"Подтверждено: {args.check}, новых обращений к модели: 0")
            return
    else:
        result = score(args.run, [args.mode] if args.mode else MODES, args.corpus)
    if args.output:
        write_json(args.output, result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
