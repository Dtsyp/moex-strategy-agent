import copy
import unittest
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

from moex_agent import evaluation as ev


class EvaluationTest(unittest.TestCase):
    def setUp(self):
        self.freeze, self.gold = ev.frozen_corpus()

    def predictions(self, mode="template"):
        rows = []
        for g in self.gold:
            state = g["gold_status"]
            response = {"mode": mode, "status": state, "attempts": 1, "raw": "structured answer"}
            if state == "ready":
                response["rule"] = copy.deepcopy(g["gold_rule"])
            elif state == "clarify":
                response.update(missing=g["required_fields"], question="уточняющий вопрос")
            else:
                response["reason"] = g["expected_reason"]
            rows.append({"id": g["id"], "mode": mode, "response": response, "disposition": state})
        return rows

    def test_schema_statuses_are_not_human_semantic_judgments(self):
        rows = self.predictions()
        stats = ev.summarize(self.gold, rows, "template", {})
        self.assertEqual(stats["exact_ready"], {"n": 6, "N": 6})
        self.assertEqual(stats["clarify_status_and_fields"]["n"], 3)
        self.assertEqual(stats["human_semantics"]["clarify"]["status"], "not_assessed")
        self.assertIsNone(stats["human_semantics"]["unsupported"]["confirmed_correct"])
        self.assertEqual(stats["symbol_by_gold_ticker"]["GAZP"], {"n": 3, "N": 3})

    def test_field_error_has_planned_denominator(self):
        rows = self.predictions()
        rows[0]["response"]["rule"]["window"] = 10
        rows[1]["response"].pop("rule")
        rows[1]["response"].update(status="error", attempts=0)
        rows[1]["disposition"] = "error"
        result = ev.summarize(self.gold, rows, "template", {})
        self.assertEqual(result["exact_ready"], {"n": 4, "N": 6})
        self.assertEqual(result["ready_fields"]["window"], {"n": 4, "N": 6})
        self.assertEqual(result["ready_fields"]["symbol"], {"n": 5, "N": 6})

    def test_live_without_genuine_responses_has_no_quality_score(self):
        rows = self.predictions("live")
        for row in rows:
            row["disposition"] = "not_run"
            row["response"].update(attempts=0, raw=None)
        stats = ev.summarize(self.gold, rows, "live", {})
        self.assertEqual(stats["actually_attempted"], {"n": 0, "N": 12})
        self.assertEqual(stats["quality_status"], "not_measured")
        self.assertNotIn("exact_ready", stats)
        self.assertEqual(len(stats["without_usable_answer"]), 12)

    def test_provider_and_post_guard_are_scored_separately(self):
        rows = self.predictions("live")
        for r in rows:
            r["response"]["validated_provider"] = copy.deepcopy(r["response"])
        rows[0]["response"]["validated_provider"]["status"] = "clarify"
        rows[0]["response"]["validated_provider"].pop("rule")
        self.assertEqual(ev.summarize(self.gold, rows, "live", {})["exact_ready"]["n"], 6)
        self.assertEqual(ev.summarize(self.gold, ev.provider_rows(rows), "live", {})["exact_ready"]["n"], 5)

    def test_order_and_judgment_fingerprint(self):
        rows = self.predictions()
        with self.assertRaises(ValueError):
            ev.summarize(self.gold, rows[::-1], "template", {})
        row = rows[6]
        key = ("template", row["id"])
        judgments = {key: {"prediction_sha256": ev.record_digest(row), "passed": True}}
        scored = ev.summarize(self.gold, rows, "template", judgments)
        self.assertEqual(scored["human_semantics"]["clarify"]["confirmed_correct"], {"n": 1, "N": 3})
        row["response"]["question"] = "Другое?"
        with self.assertRaises(ValueError):
            ev.summarize(self.gold, rows, "template", judgments)

    def test_alternative_corpus_has_its_own_seal_and_shares_a_pinned_rubric(self):
        with TemporaryDirectory() as tmp:
            corpus = Path(tmp) / "test-corpus"
            corpus.mkdir()
            path = corpus / "gold.jsonl"
            copyfile(ev.EVAL / "gold.jsonl", path)
            path.write_text(path.read_text(encoding="utf-8").replace("cp2-", "alt-"), encoding="utf-8")
            freeze = {**self.freeze, "version": "alternative", "gold_sha256": ev.digest(path)}
            ev.write_json(corpus / "freeze.json", freeze)
            run = Path(tmp) / "run"
            ev.run("template", run, corpus)
            result = ev.score(run, ["template"], corpus)
            self.assertEqual(result["gold_sha256"], freeze["gold_sha256"])
            with self.assertRaises(ValueError):
                ev.score(run, ["template"], ev.EVAL)
            # Local rubric, when supplied, must match the frozen checksum.
            (corpus / "rubric.md").write_text("incompatible", encoding="utf-8")
            with self.assertRaises(ValueError):
                ev.frozen_corpus(corpus)

    def test_recorded_guard_is_reproducible_and_runs_without_network(self):
        saved = ev.EVAL / "runs" / "release-check"
        corpus = ev.EVAL / "holdout-v2"
        with patch("socket.socket.connect", side_effect=AssertionError("Unexpected network connection")):
            one = ev.rescore_guard(saved, corpus)
            two = ev.rescore_guard(saved, corpus)
        self.assertEqual(one, two)
        self.assertEqual(one["new_model_calls"], 0)
        self.assertEqual(len(one["decisions"]), 12)
        self.assertEqual(one["source"]["predictions_sha256"], ev.digest(saved / "live.jsonl"))
        self.assertNotIn("actually_attempted", one["metrics"])

    def test_recorded_guard_rejects_a_mismatched_originating_model(self):
        saved = ev.EVAL / "runs" / "release-check"
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            rows = ev.read_lines(saved / "live.jsonl")
            rows[0]["response"]["attempts_log"][-1]["reported_model"] = "other-model"
            prediction = out / "live.jsonl"
            prediction.write_text("".join(ev.canonical(r) + "\n" for r in rows), encoding="utf-8")
            seal = ev.read_json(saved / "live.manifest.json")
            seal["predictions_sha256"] = ev.digest(prediction)
            ev.write_json(out / "live.manifest.json", seal)
            with self.assertRaisesRegex(ValueError, "ответа указанной модели"):
                ev.rescore_guard(out, ev.EVAL / "holdout-v2")

    def test_score_rejects_modified_bytes(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            path = out / "template.jsonl"
            rows = self.predictions()
            for r in rows:
                r.update(gold_sha256=self.freeze["gold_sha256"], parser_sha256="example")
            path.write_text("".join(ev.canonical(r) + "\n" for r in rows), encoding="utf-8")
            seal = {"mode": "template", "predictions_sha256": ev.digest(path), "gold_sha256": self.freeze["gold_sha256"],
                    "rubric_sha256": self.freeze["rubric_sha256"], "corpus_version": self.freeze["version"],
                    "rows": len(rows), "parser_sha256": "example", "versions": {}}
            ev.write_json(out / "template.manifest.json", seal)
            self.assertEqual(ev.score(out, ["template"])["modes"]["template"]["exact_ready"]["n"], 6)
            with path.open("a", encoding="utf-8") as f:
                f.write("\n")
            with self.assertRaises(ValueError):
                ev.score(out, ["template"])


if __name__ == "__main__":
    unittest.main()
