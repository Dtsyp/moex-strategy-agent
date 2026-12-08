import json
import unittest
from pathlib import Path
from unittest.mock import patch

from moex_agent.explain import (
    render_explanation,
    render_llm_explanation,
    render_template_explanation,
    validate_explanation,
)
from moex_agent.report_facts import DISCLAIMER, build_report_facts

ROOT = Path(__file__).resolve().parents[1]


class ExplainGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads((ROOT / "runs/demo/SBER-5.json").read_text(encoding="utf-8"))
        cls.facts = build_report_facts(report)

    def test_template_passes_guard(self):
        result = render_template_explanation(self.facts)
        self.assertTrue(result["validation"]["ok"], result["validation"])
        self.assertFalse(result["fallback"])

    def test_rejects_hallucinated_return(self):
        text = "Стратегия дала 99,9% доходности. " + DISCLAIMER
        check = validate_explanation(text, self.facts)
        self.assertFalse(check["ok"])
        self.assertTrue(any(p.startswith("unknown_number:") for p in check["problems"]))

    def test_rejects_causal_and_advice(self):
        text = (
            f"Стратегия дала {self.facts['summary']['strategy_return_pct']}% "
            "из-за новостей, поэтому покупай. " + DISCLAIMER
        )
        # raw float may use dot; guard still catches causal/advice even if number format differs
        check = validate_explanation(text, self.facts)
        self.assertIn("causal_language", check["problems"])
        self.assertIn("investment_advice", check["problems"])

    def test_rejects_foreign_ticker_and_date(self):
        text = (
            "По GAZP 2020-01-01 всё было иначе. "
            f"Доходность {self.facts['summary']['strategy_return_pct']}. "
            + DISCLAIMER
        )
        check = validate_explanation(text, self.facts)
        self.assertIn("wrong_symbol:GAZP", check["problems"])
        self.assertIn("unknown_date:2020-01-01", check["problems"])

    def test_llm_fallback_on_bad_json_payload(self):
        bad = json.dumps({"text": "Доходность 77,7% из-за новостей. " + DISCLAIMER}, ensure_ascii=False)
        result = render_llm_explanation(self.facts, raw_text=bad)
        self.assertTrue(result["fallback"])
        self.assertEqual(result["mode"], "template_facts_fallback")
        self.assertEqual(result["fallback_reason"], "validation_failed")
        self.assertTrue(result["validation"]["ok"])
        self.assertIn("отстала от удержания", result["text"])

    def test_llm_accepts_clean_model_text(self):
        clean = render_template_explanation(self.facts)["text"]
        raw = json.dumps({"text": clean}, ensure_ascii=False)
        result = render_llm_explanation(self.facts, raw_text=raw)
        self.assertFalse(result["fallback"])
        self.assertEqual(result["mode"], "llm_facts")
        self.assertEqual(result["text"], clean)

    def test_live_mode_uses_remote_and_falls_back_on_error(self):
        with patch("moex_agent.explain._remote_explain", side_effect=RuntimeError("нет сети")):
            result = render_explanation(self.facts, mode="live")
        self.assertTrue(result["fallback"])
        self.assertEqual(result["fallback_reason"], "provider_or_schema")
        self.assertIn(DISCLAIMER, result["text"])


if __name__ == "__main__":
    unittest.main()
