import json
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from moex_agent import workflow
from moex_agent.parser import parse


class ConfirmationTests(TestCase):
    def setUp(self):
        self.text = "За февраль и март 2024 держи SBER, пока закрытие выше SMA(5), иначе деньги."
        self.parsed = parse([self.text], "template")
        fixture = json.loads((workflow.ROOT / "tests/fixtures/gap.json").read_text())
        self.assertIn("bars", fixture)
        self.source = patch.object(workflow, "load_bars", return_value=(fixture["bars"], {"sha256": "sample-1"}))
        self.read = self.source.start()
        self.addCleanup(self.source.stop)
        self.card = workflow.make_proposal([self.text], "template", self.parsed)

    def test_edited_rule_settings_mode_and_history_expire_confirmation(self):
        for key, changed in (("history", ["другая фраза"]), ("parse_mode", "live"),
                             ("rule", {**self.card["rule"], "window": 2}),
                             ("settings", {**self.card["settings"], "fee": 0})):
            with self.subTest(key):
                copy = deepcopy(self.card)
                copy[key] = changed
                with self.assertRaisesRegex(ValueError, "Подтвердите"):
                    workflow.simulate(copy, self.card["confirmation_id"])

    def test_data_checked_again_at_execution(self):
        self.read.return_value = ([], {"sha256": "changed"})
        with self.assertRaisesRegex(ValueError, "Срез изменился"):
            workflow.simulate(self.card, self.card["confirmation_id"])

    def test_no_simulation_for_unready_or_outside_scope(self):
        for parsed in ({"status": "clarify"}, {"status": "unsupported"},
                       {**self.parsed, "rule": {**self.parsed["rule"], "symbol": "ZZ"}}):
            with self.assertRaises(ValueError):
                workflow.make_proposal([self.text], "template", parsed)

    def test_simulate_attaches_facts_and_explanation(self):
        demo = json.loads((workflow.ROOT / "runs/demo/SBER-5.json").read_text(encoding="utf-8"))
        primary = {"strategy": demo["strategy"], "buy_hold": demo["buy_hold"]}
        verification = {"status": "passed", "first_difference": None, "difference_count": 0, "tolerances": {}}
        with patch.object(workflow.engine, "calculate", return_value=primary), \
             patch.object(workflow.reference, "calculate", return_value=primary), \
             patch.object(workflow, "compare", return_value=verification):
            result = workflow.simulate(self.card, self.card["confirmation_id"])
        self.assertEqual(result["verification"]["status"], "passed")
        self.assertIn("report_facts", result)
        self.assertIn("explanation", result)
        self.assertEqual(result["report_facts"]["rule"]["symbol"], "SBER")
        self.assertTrue(result["explanation"]["validation"]["ok"], result["explanation"]["validation"])
        self.assertIn("Не является инвестиционной рекомендацией", result["explanation"]["text"])

    def test_cli_cannot_reuse_a_card_after_mode_change(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from moex_agent.cli import main
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "card.json"
            path.write_text(json.dumps({"status": "awaiting_confirmation", **self.card}), encoding="utf-8")
            args = ["--proposal", str(path), "--confirm", self.card["confirmation_id"]]
            with patch("moex_agent.cli.simulate", return_value={"verification":{"status":"passed"}}) as run:
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(main([*args, "--mode", "live"]), 1)
                self.assertEqual(json.loads(stdout.getvalue())["status"], "error")
                run.assert_not_called()
                with redirect_stdout(StringIO()):
                    self.assertEqual(main(args), 0)
                    self.assertEqual(main([*args, "--mode", "template"]), 0)
                self.assertEqual(run.call_count, 2)
