import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from moex_agent import parser

HISTORY = ["За февраль и март 2024 держи Сбер, пока закрытие выше простой скользящей средней, иначе деньги.",
           "Окно средней — 5 торговых сессий."]


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.area = parser.scope()
        self.ready = parser._rule("SBER", 5, self.area)

    def test_template_clarification_then_exact_rule(self):
        self.assertEqual(parser.parse(HISTORY[:1], "template")["missing"], ["window"])
        self.assertEqual(parser.parse(HISTORY, "template")["rule"], self.ready["rule"])

    def test_template_abstains_on_extra_qualifier(self):
        self.assertEqual(parser.parse([HISTORY[0] + " Продай через три дня."], "template")["status"], "abstain")

    def test_schema_rejects_types_extra_keys_and_unsupported_ticker(self):
        for difference in ({"window": 5.0}, {"symbol": "LKOH"}, {"action": "execute"}):
            with self.subTest(difference=difference), self.assertRaises(ValueError):
                parser.validate({"status": "ready", "rule": {**self.ready["rule"], **difference}}, self.area)

    def test_live_guard_does_not_promote_unsupported_or_invent_window(self):
        with patch.dict("os.environ", {"MOEX_LLM_BASE_URL": "http://localhost/v1"}), \
                patch.object(parser, "_remote", return_value=(json.dumps(self.ready), "model")):
            response = parser.parse(HISTORY[:1], "live")
            self.assertEqual(response["status"], "clarify")
            self.assertEqual(response["missing"], ["window"])
            self.assertEqual(response["validated_provider"], self.ready)
            self.assertTrue(response["guard_applied"])
            self.assertEqual(parser.parse(HISTORY, "live")["rule"], self.ready["rule"])

    def test_guard_rejects_explicit_unsupported_cases(self):
        for extra, reason in [("Используй EMA.", "indicator"), ("Ещё и шорт.", "short"),
                              ("Только на пересечении.", "crossing"), ("И ещё GAZP.", "multiple_symbols"),
                              ("Добавь LKOH.", "symbol"), ("Начни 3 февраля.", "period")]:
            with self.subTest(extra=extra):
                result = parser._guard_ready(HISTORY + [extra], self.ready, self.area)
                self.assertEqual(result, {"status": "unsupported", "reason": reason})
        missing_equal = [HISTORY[0].replace(", иначе деньги", ", при закрытии ниже продавай"), HISTORY[1]]
        self.assertIn("on_equal", parser._guard_ready(missing_equal, self.ready, self.area)["missing"])

    def test_retry_then_success_records_raw_attempts(self):
        with patch.dict("os.environ", {"MOEX_LLM_BASE_URL": "http://localhost/v1"}), \
                patch.object(parser, "_remote", side_effect=[("bad json", "model"),
                             (json.dumps(self.ready), "model")]):
            response = parser.parse(HISTORY, "live")
            self.assertEqual(response["status"], "ready")
            self.assertEqual(response["attempts"], 2)
            self.assertEqual(response["attempts_log"][0]["raw"], "bad json")

    def test_permanent_failure_is_not_retried_and_transient_error_is_bounded(self):
        exceptions = [(HTTPError("http://local", 401, "Denied", {}, None), 1),
                      (URLError("timed out"), 2)]
        for exc, attempts in exceptions:
            with self.subTest(attempts=attempts), \
                    patch.dict("os.environ", {"MOEX_LLM_BASE_URL": "http://localhost/v1"}), \
                    patch.object(parser, "_remote", side_effect=exc):
                response = parser.parse(HISTORY, "live")
                self.assertEqual(response["status"], "error")
                self.assertEqual(response["attempts"], attempts)

    def test_exact_replay_and_edited_text(self):
        with patch.dict("os.environ", {"MOEX_LLM_MODEL": parser.DEFAULT_MODEL}):
            for example in ("demo-sber", "demo-gazp"):
                turns = json.loads((parser.ROOT / "examples" / f"{example}.json").read_text(encoding="utf8"))["history"]
                self.assertEqual(parser.parse(turns[:1], "replay")["status"], "clarify")
                self.assertEqual(parser.parse(turns, "replay")["status"], "ready")
                altered = [turns[0] + " "] + turns[1:]
                self.assertEqual(parser.parse(altered, "replay")["status"], "error")

    def test_empty_or_excessive_input_never_calls_provider(self):
        for invalid in ([], [""], ["x" * 16001], 1, [None]):
            self.assertEqual(parser.parse(invalid, "live")["attempts"], 0)
