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

class GuardLanguageTests(unittest.TestCase):
    def setUp(self):
        self.area = parser.scope()
        self.proposal = parser._rule("GAZP", 5, self.area)
        self.rule = "Дневное закрытие Газпрома выше SMA(5) — в позиции, в остальных случаях — в деньгах."

    def guard(self, text):
        return parser._guard_ready([text], self.proposal, self.area)

    def test_supported_date_formats_and_semantic_endpoint_order(self):
        for span in ["с 1.2.2024 по 31.03.2024", "01/02/2024 — 31/03/2024",
                     "2024-02-01 — 2024-03-31", "до 31 марта 2024, начиная с 1 февраля 2024",
                     "с 1 февраля по 31 марта 2024", "февраль и март 2024"]:
            with self.subTest(span=span):
                self.assertEqual(self.guard(self.rule + " Период " + span)["status"], "ready")

    def test_dates_and_units_cannot_supply_a_missing_window(self):
        text = self.rule.replace("SMA(5)", "SMA") + " С 01.02.2024 по 31.03.2024."
        self.assertIn("window", self.guard(text)["missing"])
        text += " Купи также 5 акций."
        self.assertNotEqual(self.guard(text)["status"], "ready")

    def test_invalid_extra_or_inverted_dates(self):
        for span in ["с 03.02.2024 по 31.03.2024", "31.03.2024 – 01.02.2024",
                     "с 31 марта по 1 февраля 2024", "с 01.02.2024 по 31.03.2024 и до 15.04.2024",
                     "с 31.02.2024 по 31.03.2024", "только за март 2024"]:
            with self.subTest(span=span):
                self.assertEqual(self.guard(self.rule + " Период " + span)["status"], "unsupported")

    def test_reordered_state_clauses_and_sma_notations(self):
        common = "Февраль и март 2024, GAZP. "
        for phrase in [
            "Если закрытие ниже или равно простой средней за пять дней, держать деньги. Если выше — в позиции.",
            "Держать бумагу, пока закрытие выше пятидневной простой средней. Иначе держать деньги.",
            "Выше SMA5 по закрытию — акции, иначе деньги.",
            "Закрытие выше SMA(5) — покупаю. Выхожу в деньги, если закрытие не выше.",
            "Если закрытие строго выше SMA-5 — в позиции, при равенстве и ниже — в деньгах.",
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(self.guard(common + phrase)["status"], "ready")

    def test_unknown_or_contradictory_qualifiers_stop_execution(self):
        text = self.rule + " За февраль и март 2024."
        for extra in [
            "Но если губернатор выступает.", "Только по четвергам.", "Кроме утренних сессий.",
            "Не покупай.", "Если объем удвоится.", "Акций должно быть 5.",
            "При равенстве держу акции.", "При этом выходи, если выше средней.",
        ]:
            with self.subTest(extra=extra):
                self.assertNotEqual(self.guard(text + " " + extra)["status"], "ready")

    def test_inverted_position_direction_in_both_word_orders(self):
        for phrase in ["При закрытии выше SMA(5) продаю, ниже или равно — в позиции.",
                       "Покупаю при закрытии ниже SMA(5), продаю при закрытии выше.",
                       "В позиции при закрытии не ниже SMA(5), иначе в деньгах."]:
            with self.subTest(phrase=phrase):
                self.assertNotEqual(self.guard("GAZP, за февраль и март 2024. " + phrase)["status"], "ready")

class ExecutionAndOperandsTests(unittest.TestCase):
    def setUp(self):
        self.area = parser.scope()
        self.proposal = parser._rule("SBER", 5, self.area)

    def guard(self, text):
        return parser._guard_ready([text], self.proposal, self.area)

    def test_fill_price_lag_size_and_cost_cannot_override_experiment(self):
        base = "За февраль и март 2024 держи Сбер, пока закрытие выше простой скользящей средней за 5 сессий, иначе деньги."
        for extra in ["Исполнение по закрытию.", "Продай по цене закрытия.", "Покупай на открытии дня.",
                      "Исполнение через две торговые сессии.", "Задержка исполнения один день.",
                      "Позиция на половину депозита.", "Размер позиции 5 акций.", "Комиссия нулевая.",
                      "Проскальзывание равно нулю.", "Торгуй по close."]:
            with self.subTest(extra=extra):
                self.assertNotEqual(self.guard(base + " " + extra)["status"], "ready")
        supported = " Сигнал по закрытию, исполнение на открытии следующей торговой сессии."
        self.assertEqual(self.guard(base + supported)["status"], "ready")

    def test_rejects_temporally_shifted_close(self):
        for price in ["предыдущее закрытие", "вчерашнее закрытие", "закрытие позавчера",
                      "previous CLOSE", "закрытие прошлой сессии"]:
            text = f"Февраль и март 2024. Держу Сбер, пока {price} выше SMA(5), иначе деньги."
            with self.subTest(price=price):
                self.assertNotEqual(self.guard(text)["status"], "ready")

    def test_swapping_operands_changes_relation(self):
        for comparison in ["SMA(5) выше цены закрытия", "закрытие < SMA(5)", "SMA(5) > CLOSE",
                           "SMA(5) не выше текущего закрытия", "закрытие цены > CLOSE"]:
            text = f"Февраль и март 2024. Держу Сбер, пока {comparison}, иначе деньги."
            with self.subTest(comparison=comparison):
                self.assertNotEqual(self.guard(text)["status"], "ready")
        for comparison in ["SMA(5) ниже цены закрытия", "закрытие > SMA(5)", "SMA(5) < CLOSE"]:
            text = f"Февраль и март 2024. Держу Сбер, пока {comparison}, иначе деньги."
            with self.subTest(comparison=comparison):
                self.assertEqual(self.guard(text)["status"], "ready")

    def test_opposite_subjects_across_two_explicit_clauses(self):
        prefix = "Февраль и март 2024, SBER. "
        for rule in ["Если SMA(5) < CLOSE — в позиции, если SMA(5) >= CLOSE — в деньгах.",
                     "Если CLOSE <= SMA(5) — в деньгах, если SMA(5) < CLOSE — в позиции.",
                     "Если SMA(5) не ниже цены закрытия — в деньгах, если SMA(5) ниже цены закрытия — в позиции."]:
            with self.subTest(rule=rule):
                self.assertEqual(self.guard(prefix + rule)["status"], "ready")

class CompleteInstructionTests(unittest.TestCase):
    def apply(self, history, symbol="GAZP"):
        raw = json.dumps(parser._rule(symbol, 5, parser.scope()))
        return parser.validate_recorded_provider(history, raw)

    def test_exact_aliases_and_unknown_names(self):
        common = "За февраль и март 2024 держи {}, пока закрытие выше SMA(5), иначе деньги."
        for name in ["Газпромнефть", "Газпромбанк", "Газпром нефть", "СберПреф", "SBERP", "GAZPP"]:
            symbol = "SBER" if "сбер" in name.casefold() or "SBER" in name else "GAZP"
            with self.subTest(name=name):
                self.assertNotEqual(self.apply([common.format(name)], symbol)["status"], "ready")
        for name, symbol in [("акции Газпрома", "GAZP"), ("акции Сбербанка", "SBER"), ("Сбер", "SBER")]:
            self.assertEqual(self.apply([common.format(name)], symbol)["status"], "ready")
        for name, symbol in [("по акциям Газпрома", "GAZP"), ("по Сбербанку", "SBER")]:
            text = f"Февраль и март 2024, {name}. Закрытие выше SMA(5) — в позиции, иначе деньги."
            self.assertEqual(self.apply([text], symbol)["status"], "ready")

    def test_unknown_observations_execution_and_supplementary_statements(self):
        base = "Февраль и март 2024, GAZP. "
        for phrase in [
            "Открытие выше SMA(5) по закрытиям — в позиции, иначе деньги.",
            "Закрытие выше SMA(5) по открытиям — в позиции, иначе деньги.",
            "Закрытие выше SMA(5) — в позиции, иначе деньги. Торговля на закрытии.",
            "Закрытие выше SMA(5) — в позиции, иначе деньги. График стратегии по дням.",
            "Закрытие выше SMA(5) — в позиции, иначе деньги. Торговые дни только через сессию.",
            "Цена закрытия выше SMA(5) — в позиции, иначе деньги. Начало интервала при закрытии.",
            "Закрытие отчёта выше SMA(5) — в позиции, иначе деньги.",
            "Закрытие выше SMA(5) от оборота — в позиции, иначе деньги.",
        ]:
            with self.subTest(phrase=phrase):
                self.assertNotEqual(self.apply([base + phrase])["status"], "ready")
        self.assertEqual(self.apply([base + "Пока закрытие выше SMA(5), открываю позицию, иначе деньги."])["status"], "ready")

    def test_raw_interface_reuses_live_path_and_exposes_invalid_rows(self):
        live = self.apply(HISTORY, "SBER")
        self.assertEqual(live["validated_provider"]["status"], "ready")
        self.assertEqual(live["status"], "ready")
        self.assertFalse(live["guard_applied"])
        self.assertEqual(len(live["prompt_hash"]), 64)
        for history, raw in [([], "{}"), (HISTORY, "oops"), (HISTORY, '{"status":"ready"}')]:
            self.assertEqual(parser.validate_recorded_provider(history, raw)["status"], "error")

    def test_equal_clarification_explains_reply_format(self):
        old = {"status": "clarify", "missing": ["on_equal"], "question": "В деньги?"}
        outcome = parser.validate_recorded_provider(HISTORY[:1], json.dumps(old))
        self.assertIn("Например", outcome["question"])
        text = "Февраль и март 2024, GAZP: если закрытие выше SMA(5), держу, если ниже, продаю."
        self.assertNotEqual(self.apply([text, "Да."])["status"], "ready")
        self.assertEqual(self.apply([text, "При равенстве — в деньги."])["status"], "ready")

class PeriodAndOutcomeTableTests(unittest.TestCase):
    def result(self, text, extra=None):
        history = [text] + ([extra] if extra else [])
        raw = json.dumps(parser._rule("SBER", 5, parser.scope()))
        return parser.validate_recorded_provider(history, raw)["status"]

    def test_out_of_order_or_ambiguous_named_months_stop_before_confirmation(self):
        rule = " Держи Сбер, пока закрытие выше SMA(5), иначе деньги."
        for period in ["Период март 2024 — февраль 2024.", "С февраля 2024 до марта 2024.",
                       "С февраля до марта 2024.", "С марта по февраль 2024.", "До февраля и марта 2024."]:
            with self.subTest(period=period):
                self.assertNotEqual(self.result(period + rule, "Окно средней — 5 торговых сессий."), "ready")
        for period in ["За февраль и март 2024.", "С февраля по март 2024 включительно.",
                       "С 01.02.2024 по 31.03.2024."]:
            self.assertEqual(self.result(period + rule), "ready")

    def test_contradictory_or_unbound_clauses_cannot_share_actions(self):
        prefix = "За февраль и март 2024, SBER. "
        for clauses in [
            "Если закрытие выше SMA(5) — в позиции. В позиции, если закрытие ниже SMA(5). При равенстве — в деньгах.",
            "Если закрытие выше SMA(5) — в позиции, в позиции, если закрытие ниже SMA(5). При равенстве — в деньгах.",
            "Закрытие выше SMA(5) — деньги. Закрытие ниже SMA(5) — в позиции. При равенстве — в деньгах.",
            "Если закрытие выше SMA(5) — в позиции. Если ниже. При равенстве — в деньгах.",
            "Если закрытие выше SMA(5) — в позиции. Если ниже — деньги. При равенстве — в позиции.",
            "Если закрытие выше SMA(5) — в позиции. Если закрытие выше SMA(5) — в деньгах. Иначе деньги.",
        ]:
            with self.subTest(clauses=clauses):
                self.assertNotEqual(self.result(prefix + clauses), "ready")

    def test_full_table_can_be_written_with_actions_first_or_with_a_default_branch(self):
        prefix = "За февраль и март 2024, SBER. "
        for clauses in [
            "В позиции, если закрытие выше SMA(5). В деньгах, если ниже. В деньгах при равенстве.",
            "Если закрытие выше SMA(5) — в позиции. Иначе деньги.",
            "Если закрытие не выше SMA(5) — в деньгах, иначе в позиции.",
        ]:
            with self.subTest(clauses=clauses):
                self.assertEqual(self.result(prefix + clauses), "ready")

    def test_all_three_state_assignments_with_word_order_and_clause_separators(self):
        from itertools import permutations, product

        comparisons = {"H": "закрытие выше SMA(5)", "L": "закрытие ниже SMA(5)", "E": "при равенстве"}
        positions = {"S": "в позиции", "C": "в деньгах"}
        for order in permutations("LHE"):
            for sides in product("CS", repeat=3):
                is_strategy = dict(zip(order, sides)) == {"L": "C", "H": "S", "E": "C"}
                for reversed_clause in product([False, True], repeat=3):
                    claims = []
                    for relation, side, action_first in zip(order, sides, reversed_clause):
                        price, action = comparisons[relation], positions[side]
                        claims.append(f"{action}, если {price}" if action_first else f"{price} — {action}")
                    for separator in (". ", "; ", ", "):
                        text = "Февраль и март 2024, SBER. " + separator.join(claims) + "."
                        with self.subTest(text=text):
                            self.assertEqual(self.result(text) == "ready", is_strategy)

    def test_comparison_symbols_agree_with_three_scalar_outcomes(self):
        import operator
        from itertools import product
        symbols = {"<": operator.lt, "<=": operator.le, "==": operator.eq,
                   ">=": operator.ge, ">": operator.gt}
        actions = {"S": "в позиции", "C": "в деньгах"}
        # Independent oracle: evaluate the user's comparison itself at -1, 0,
        # and 1 relative to an SMA of 0, including both operand orders.
        prefix = "Февраль и март 2024, SBER. "
        for first_op, next_op, reverse_first, reverse_next, first_action in product(
                symbols, symbols, [False, True], [False, True], actions):
            second_action = "C" if first_action == "S" else "S"
            rows, claims = [], []
            for op, rev, action in [(first_op, reverse_first, first_action), (next_op, reverse_next, second_action)]:
                lhs, rhs = ("SMA(5)", "CLOSE") if rev else ("CLOSE", "SMA(5)")
                claims.append(f"Если {lhs} {op} {rhs} — {actions[action]}.")
                rows.append({v: action for v in (-1, 0, 1)
                             if (symbols[op](0, v) if rev else symbols[op](v, 0))})
            exact = all({row[v] for row in rows if v in row} == {("S" if v > 0 else "C")}
                        for v in (-1, 0, 1))
            text = prefix + " ".join(claims)
            with self.subTest(text=text):
                self.assertEqual(self.result(text) == "ready", exact)

    def test_unconsumed_or_additional_period_is_rejected(self):
        rule = " Держи Сбер, пока закрытие выше SMA(5), иначе деньги."
        for period in [
            "Март 2024 — февраль 2024. С 01.02.2024 по 31.03.2024.",
            "С 01.02.2024 по 31.03.2024. С февраля до марта 2024.",
            "За февраль и март 2024. С 01.02.2024 по 31.03.2024.",
            "За февраль и март 2024. За февраль и март 2024.",
            "С 01.02.2024 по 31.03.2024. До 31.03.2024.",
        ]:
            with self.subTest(period=period):
                self.assertNotEqual(self.result(period + rule), "ready")

    def test_multiple_comparisons_cannot_implicitly_become_union(self):
        prefix = "Февраль и март 2024, SBER. Если закрытие выше SMA(5) — в позиции. "
        for assertion in [
            "Если закрытие ниже SMA(5) и закрытие не выше SMA(5) — в деньгах.",
            "Если закрытие ниже SMA(5) и закрытие равно SMA(5) — в деньгах.",
            "В деньгах, если CLOSE < SMA(5) и SMA(5) >= CLOSE.",
        ]:
            with self.subTest(assertion=assertion):
                self.assertNotEqual(self.result(prefix + assertion), "ready")
