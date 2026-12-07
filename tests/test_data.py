import json
import math
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from moex_agent import data


def body(kind, columns, rows):
    return json.dumps({kind: {"columns": columns, "data": rows}}).encode()


class TestQuoteVerification(unittest.TestCase):
    def setUp(self):
        self.days = ["2024-01-31", "2024-02-01", "2024-02-02"]
        self.scope = {"warmup_from": self.days[0], "from": self.days[1],
                      "to": self.days[-1], "board": "TQBR", "windows": [2]}
        self.cc = ["begin", "end", "high", "close", "open", "low", "volume", "value"]
        self.hc = ["TRADEDATE", "SECID", "BOARDID", "TRADINGSESSION",
                   "HIGH", "CLOSE", "OPEN", "LOW", "VOLUME", "VALUE"]
        self.c = [[d+" 00:00:00", d+" 23:59:59", 103, 101, 100, 97, 200, 20110] for d in self.days]
        self.h = [[d, "SBER", "TQBR", 3, *c[2:]] for d, c in zip(self.days, self.c)]

    def norm(self):
        return data.normalize("SBER", body("candles", self.cc, self.c), body("history", self.hc, self.h),
                              self.days, self.scope)

    def test_sorted_and_duplicate(self):
        self.c.append(self.c[1][:])
        self.c.reverse()
        rows, report = self.norm()
        self.assertEqual(self.days, [r["date"] for r in rows])
        self.assertEqual(1, report["identical_duplicates"])

    def test_conflicting_duplicate(self):
        self.c += [deepcopy(self.c[1])]
        self.c[-1][4] = 99
        with self.assertRaisesRegex(ValueError, "Конфликт"):
            self.norm()

    def test_calendar_catches_missing_from_both_inputs(self):
        del self.c[1]
        del self.h[1]
        with self.assertRaisesRegex(ValueError, "календар"):
            self.norm()

    def test_history_crosscheck_and_wrong_security(self):
        self.h[1][5] = 100
        with self.assertRaisesRegex(ValueError, "history"):
            self.norm()
        self.h[1][1] = "GAZP"
        with self.assertRaisesRegex(ValueError, "бумага"):
            self.norm()

    def test_refuses_unusable_numbers(self):
        for idx, val in [(2, math.inf), (2, None), (2, True), (4, 0), (5, 102),
                         (6, -1), (6, math.nan), (7, -math.inf)]:
            with self.subTest(index=idx, value=val):
                old = self.c[1][idx]
                self.c[1][idx] = val
                with self.assertRaises(ValueError):
                    self.norm()
                self.c[1][idx] = old


class TestSnapshot(unittest.TestCase):
    def test_fixture_is_labeled_and_reproducible(self):
        for s in ("GAZP", "SBER"):
            rows, meta = data.load_bars(s, "fixture")
            self.assertEqual(meta["board"], "FIXTURE")
            self.assertEqual(rows[0]["secid"], s)
            self.assertEqual(len(rows), 61)

    def test_rejects_swapped_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp)
            manifest = data.read_json(data.DATA / "manifest.json")
            for s in ("SBER", "GAZP"):
                orig = data.DATA / manifest["fixtures"][s]["file"]
                data.atomic_write(dest / manifest["fixtures"][s]["file"], orig.read_bytes())
            (dest / "manifest.json").write_text(json.dumps(manifest))
            gazp = dest / manifest["fixtures"]["GAZP"]["file"]
            sber = dest / manifest["fixtures"]["SBER"]["file"]
            sber.write_bytes(gazp.read_bytes())
            with patch.object(data, "DATA", dest):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    data.load_bars("SBER", "fixture")
                manifest["fixtures"]["SBER"]["sha256"] = data.sha256(sber.read_bytes())
                (dest / "manifest.json").write_text(json.dumps(manifest))
                with self.assertRaisesRegex(ValueError, "SECID"):
                    data.load_bars("SBER", "fixture")

    def test_market_if_provisioned(self):
        if not (data.DATA / "raw/SBER-candles.json").is_file():
            self.skipTest("Требуется отдельно загруженный исторический срез")
        self.assertEqual(data.prepare(), data.prepare())
        for s in ("SBER", "GAZP"):
            rows, meta = data.load_bars(s)
            self.assertEqual(len(rows), 61)
            self.assertEqual(meta["warmup_sessions"], 21)
            self.assertEqual(meta["report_sessions"], 40)
