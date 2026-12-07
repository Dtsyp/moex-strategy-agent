import copy
import json
import unittest

from moex_agent.compare import compare
from moex_agent.reference import calculate


def bars(prices):
    return [{"date": f"2024-02-{i+1:02d}", "open": o, "close": c}
            for i, (o, c) in enumerate(prices)]


GAP = bars([(100, 100), (100, 90), (95, 110), (125, 95), (100, 103)])
RULE = {"symbol": "SBER", "window": 2, "from": "2024-02-02", "to": "2024-02-05"}


class ReferenceTests(unittest.TestCase):
    def test_gap_and_benchmark(self):
        result = calculate(GAP, RULE, 1000, 0, 0)
        strategy, hold = result["strategy"], result["buy_hold"]
        self.assertEqual([p["equity"] for p in strategy["equity"]], [1000, 1000, 1000, 760, 800])
        self.assertEqual([p["equity"] for p in hold["equity"]], [1000, 900, 1100, 950, 1030])
        self.assertEqual([f["qty"] for f in strategy["fills"]], [8, 8])
        self.assertEqual((strategy["peak_date"], strategy["trough_date"]), ("initial", "2024-02-04"))
        self.assertIsNone(strategy["recovery_date"])
        self.assertAlmostEqual(strategy["max_drawdown_pct"], 24)
        self.assertEqual(hold["closed_trades"], 0)
        self.assertEqual(hold["open_qty"], 10)
        self.assertAlmostEqual(hold["max_drawdown_pct"], 100 * 150 / 1100)

    def test_round_trip_costs_and_equality_while_long(self):
        # Close above the preceding one triggers entry, equality while held triggers exit.
        series = bars([(100, 90), (100, 100), (100, 100), (100, 100)])
        leg = calculate(series, RULE, 1000, 0.002, 0.003)["strategy"]
        self.assertEqual([t["side"] for t in leg["fills"]], ["buy", "sell"])
        self.assertEqual(leg["closed_trades"], 1)
        self.assertEqual(leg["open_qty"], 0)
        self.assertAlmostEqual(leg["equity"][-1]["cash"], 1000 * .997 * .998 / (1.003 * 1.002))
        self.assertGreater(min(t["commission"] for t in leg["fills"]), 0)

    def test_no_extrapolation_on_single_session(self):
        result = calculate(GAP, dict(RULE, to=RULE["from"]), 1000, 0, 0)
        self.assertIsNone(result["strategy"]["annualized_return_pct"])
        self.assertIsNone(result["strategy"]["peak_date"])
        self.assertEqual(result["strategy"]["fills"], [])
        self.assertIsNone(result["buy_hold"]["fills"][0]["signal_date"])

    def test_open_position_and_recovery(self):
        series = bars([(100, 99), (100, 100), (100, 90), (110, 110)])
        result = calculate(series, dict(RULE, to="2024-02-03"), 1000, 0, 0)
        self.assertEqual(result["strategy"]["open_qty"], 10)
        self.assertEqual(result["strategy"]["closed_trades"], 0)
        hold = calculate(series, RULE, 1000, 0, 0)["buy_hold"]
        self.assertEqual(hold["recovery_date"], "2024-02-04")

    def test_warmup_and_invalid_values(self):
        for series in [GAP[1:], [dict(GAP[0], close=float("nan")), *GAP[1:]], GAP[::-1]]:
            with self.assertRaises(ValueError):
                calculate(series, RULE)


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.ref = calculate(GAP, RULE, 1000, 0, 0)
        self.main = copy.deepcopy(self.ref)

    def test_identical(self):
        self.assertEqual(compare(self.main, self.ref)["status"], "passed")

    def test_negative_control_shift_fill_to_signal_close(self):
        trade = self.main["strategy"]["fills"][0]
        trade.update(fill_date=trade["signal_date"], price=110.0)
        diff = compare(self.main, self.ref)
        self.assertEqual(diff["status"], "failed")
        self.assertEqual(diff["first_difference"]["path"], "strategy.fills[0].fill_date")
        self.assertEqual(diff["first_difference"]["date"], "2024-02-03")

    def test_tolerance_around_cent(self):
        point = self.main["strategy"]["equity"][-1]
        point["equity"] += .009
        self.assertEqual(compare(self.main, self.ref)["status"], "passed")
        point["equity"] += .002
        self.assertEqual(compare(self.main, self.ref)["status"], "failed")

    def test_nan_fails_with_json_safe_diagnostic(self):
        self.main["buy_hold"]["fills"][0]["commission"] = float("nan")
        diff = compare(self.main, self.ref)
        self.assertEqual(diff["status"], "failed")
        json.dumps(diff, allow_nan=False)

    def test_missing_numeric_required_on_both_sides(self):
        del self.main["strategy"]["return_pct"]
        self.assertEqual(compare(self.main, self.main)["status"], "failed")

    def test_missing_row_and_earliest_difference_across_books(self):
        self.main["strategy"]["fills"].pop()
        self.main["buy_hold"]["equity"][1]["qty"] += .01
        diff = compare(self.main, self.ref)
        self.assertEqual(diff["first_difference"]["date"], "2024-02-02")
        self.assertGreaterEqual(diff["difference_count"], 2)
