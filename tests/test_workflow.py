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
