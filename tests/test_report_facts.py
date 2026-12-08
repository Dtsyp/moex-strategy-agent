import json
import unittest
from pathlib import Path

from moex_agent.explain import render_explanation, validate_explanation
from moex_agent.report_facts import DISCLAIMER, build_report_facts

ROOT = Path(__file__).resolve().parents[1]


class ReportFactsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT / "runs/demo/SBER-5.json").read_text(encoding="utf-8"))

    def test_summary_and_weak_spots_from_demo(self):
        facts = build_report_facts(self.report, bars=[
            {"date": "2024-02-15", "close": 100},
            {"date": "2024-02-16", "close": 104},
            {"date": "2024-02-19", "close": 96},
        ])
        self.assertEqual(facts["summary"]["closed_trades"], 4)
        self.assertGreater(facts["summary"]["lag_vs_buy_hold_pp"], 0)
        kinds = {spot["kind"] for spot in facts["weak_spots"]}
        self.assertIn("max_drawdown", kinds)
        self.assertIn("lag_vs_buy_hold", kinds)
        self.assertEqual(facts["disclaimer"], DISCLAIMER)
        self.assertEqual(len(facts["large_moves"]), 2)
        self.assertEqual(facts["large_moves"][0]["date"], "2024-02-19")

    def test_explanation_uses_only_known_numbers(self):
        facts = build_report_facts(self.report)
        explanation = render_explanation(facts, mode="template")
        self.assertEqual(explanation["mode"], "template_facts")
        self.assertTrue(explanation["validation"]["ok"], explanation["validation"])
        self.assertIn(DISCLAIMER, explanation["text"])
        self.assertIn("SBER", explanation["text"])
        self.assertIn("отстала от удержания", explanation["text"])

    def test_validation_catches_invented_number_and_causal_words(self):
        facts = build_report_facts(self.report)
        bad = "Доходность 99,9% из-за новостей. " + DISCLAIMER
        check = validate_explanation(bad, facts)
        self.assertFalse(check["ok"])
        self.assertTrue(any(item.startswith("unknown_number:") for item in check["problems"]))
        self.assertIn("causal_language", check["problems"])


if __name__ == "__main__":
    unittest.main()
