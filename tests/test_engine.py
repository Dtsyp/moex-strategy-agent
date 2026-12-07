import json
import unittest
from pathlib import Path

from moex_agent.engine import calculate


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.case = json.loads((Path(__file__).parent / "fixtures" / "gap.json").read_text())
        self.bars = self.case["bars"]
        self.rule = self.case["rule"]

    def run_case(self, **changes):
        inputs = {k: self.case[k] for k in ("bars", "rule", "cash", "fee", "slippage")}
        return calculate(**(inputs | changes))

    def test_hand_computed_gap_across_weekend(self):
        result = self.run_case()
        strategy, hold = result["strategy"], result["buy_hold"]
        for name, leg in result.items():
            self.assertEqual([p["equity"] for p in leg["equity"]],
                             self.case["expected"][name + "_equity"])
        self.assertEqual([(f["signal_date"], f["fill_date"], f["side"], f["price"], f["qty"])
                          for f in strategy["fills"]],
                         [("2024-02-02", "2024-02-05", "buy", 125, 8),
                          ("2024-02-05", "2024-02-06", "sell", 100, 8)])
        self.assertEqual((strategy["closed_trades"], strategy["open_qty"]), (1, 0))
        self.assertEqual((strategy["return_pct"], strategy["max_drawdown_pct"]), (-20, 24))
        self.assertEqual((strategy["peak_date"], strategy["trough_date"], strategy["recovery_date"]),
                         ("initial", "2024-02-05", None))
        self.assertEqual((hold["closed_trades"], hold["open_qty"], hold["return_pct"]), (0, 10, 3))
        self.assertAlmostEqual(hold["annualized_return_pct"], (1.03 ** (365.25 / 5) - 1) * 100)
        self.assertAlmostEqual(hold["max_drawdown_pct"], (1 - 950 / 1100) * 100)
        self.assertIsNone(hold["fills"][0]["signal_date"])

    def test_costs_at_same_open_on_both_sides(self):
        self.bars[3]["open"] = self.bars[4]["open"] = 100
        f, s = 0.01, 0.02
        leg = self.run_case(fee=f, slippage=s)["strategy"]
        self.assertEqual([(t["side"], t["price"]) for t in leg["fills"]],
                         [("buy", 102), ("sell", 98)])
        for trade in leg["fills"]:
            self.assertAlmostEqual(trade["commission"], trade["qty"] * trade["price"] * f)
        self.assertAlmostEqual(leg["equity"][-1]["cash"] / 1000, (1-f)*(1-s)/((1+s)*(1+f)))

    def test_equality_while_holding_exits_on_next_open(self):
        closes = [0.1, 0.2, 0.3, 0.3, 0.4]
        for bar, close in zip(self.bars, closes):
            bar["close"] = close
        result = self.run_case()["strategy"]
        self.assertEqual([(t["side"], t["fill_date"]) for t in result["fills"]],
                         [("buy", "2024-02-02"), ("sell", "2024-02-06")])

    def test_open_position_is_marked_without_terminal_sale(self):
        self.rule["to"] = "2024-02-05"
        leg = self.run_case()["strategy"]
        self.assertEqual(len(leg["fills"]), 1)
        self.assertEqual((leg["closed_trades"], leg["open_qty"], leg["equity"][-1]["equity"]),
                         (0, 8, 760))

    def test_first_session_starts_in_cash_and_zero_horizon_is_undefined(self):
        self.rule["to"] = self.rule["from"]
        leg = self.run_case()["strategy"]
        self.assertEqual(leg["fills"], [])
        self.assertIsNone(leg["annualized_return_pct"])
        self.assertEqual((leg["peak_date"], leg["trough_date"], leg["recovery_date"]),
                         (None, None, None))

    def test_first_recovery_after_deepest_trough(self):
        self.bars[1]["close"] = 70
        self.bars[2]["close"] = 100
        leg = self.run_case()["buy_hold"]
        self.assertEqual((leg["peak_date"], leg["trough_date"], leg["recovery_date"]),
                         ("initial", "2024-02-01", "2024-02-02"))

    def test_reject_short_warmup_and_bad_input(self):
        for args in [{"bars": self.bars[1:]}, {"bars": self.bars[::-1]}, {"fee": -0.001},
                     {"slippage": 1}, {"cash": "NaN"}, {"cash": 0},
                     {"rule": self.rule | {"window": True}},
                     {"bars": [self.bars[0] | {"secid": "GAZP"}, *self.bars[1:]]}]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.run_case(**args)
