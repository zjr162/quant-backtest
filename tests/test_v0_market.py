import hashlib
import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from quant_backtest.v0_market import extract_market, run_market
from quant_backtest.audit import audit, rank_differences


class MarketRunTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.trace = root / "observer.jsonl"
        self.minutes = root / "minutes.csv"
        self.data = root / "data"
        self.out = root / "result"
        self.day = "2015-06-01"
        self.row = dict(type="day", date=self.day, previous_trade_date="2015-05-29",
                        selection_at=self.day+" 09:00:00", trade_at=self.day+" 09:35:00",
                        close_at=self.day+" 15:30:00", input_errors={},
                        universe=[["A", False, 3, 1], ["B", False, 1, 2], ["C", True, 0, 3], ["D", False, 1, 0]],
                        candidates=["C"], orders=[{"fake": 1}], requests=[], trades=[],
                        decision_quotes={s: dict(paused=False, low_limit=9, high_limit=11, last_price=11)
                                         for s in "AB"},
                        daily_bars=[dict(time=self.day, code=s, close=10) for s in "AB"])
        self.minutes.write_text("time,code,close\n2015-06-01 09:35:00,A,10\n2015-06-01 09:35:00,B,10\n")

    def extract(self):
        rows = [dict(type="run", schema_version=1, expected_days=[self.day], source_sha256="0"*64),
                self.row, dict(type="end", days_written=1, last_day=self.day)]
        self.trace.write_text("".join(json.dumps(r)+"\n" for r in rows))
        extract_market(self.trace, self.minutes, self.data)

    def test_uses_local_rank_and_minutes_after_removing_reference(self):
        self.extract()
        self.trace.unlink()
        self.minutes.unlink()
        summary = run_market(self.data, self.out, Decimal(30000))
        ledger = json.loads((self.out / "ledger.jsonl").read_text())
        self.assertEqual(ledger["candidates"], ["B", "A"])
        self.assertEqual(summary["fills"], 2)
        self.assertEqual(summary["closing_equity"], 29988)
        self.assertEqual(ledger["requests"][0]["security"], "B")

    def test_selected_session_starts_flat(self):
        second = "2015-06-02"
        row = json.loads(json.dumps(self.row).replace(self.day, second))
        row["previous_trade_date"] = self.day
        rows = [dict(type="run", schema_version=1, expected_days=[self.day, second], source_sha256="0"*64),
                self.row, row, dict(type="end", days_written=2, last_day=second)]
        self.trace.write_text("".join(json.dumps(r)+"\n" for r in rows))
        with self.minutes.open("a") as stream:
            stream.write("2015-06-02 09:35:00,A,10\n2015-06-02 09:35:00,B,10\n")
        extract_market(self.trace, self.minutes, self.data)
        summary = run_market(self.data, self.out, Decimal(30000), start=second, end=second)
        ledger = json.loads((self.out / "ledger.jsonl").read_text())
        self.assertEqual(ledger["date"], second)
        self.assertEqual(ledger["opening_shares"], {})
        self.assertEqual(summary["fills"], 2)
        self.assertEqual(summary["days"], 1)

    def test_audit_saved_ledger_with_ties_and_account_difference(self):
        for q in self.row["decision_quotes"].values():
            q["paused"] = True
        self.row["universe"][0][2] = 1
        self.row["candidates"] = ["B", "A"]
        self.extract()
        run_market(self.data, self.out, Decimal(30000))
        strategy = self.trace.parent / "strategy.py"
        strategy.write_bytes(b"# source")
        header, row, end = map(json.loads, self.trace.read_text().splitlines())
        initial = dict(available_cash=30000, total_value=30000, positions={})
        header.update(source_sha256=hashlib.sha256(strategy.read_bytes()).hexdigest(),
                      initial_account=initial, run_params=dict(frequency="day"))
        row.update(target_position_value=1000, before_trade=initial, orders=[],
                   close_account=dict(initial, positions_value=0, total_value=30001))

        def check():
            self.trace.write_text("".join(json.dumps(r)+"\n" for r in (header, row, end)))
            return audit(self.trace, strategy, self.data, self.out)

        report = check()
        self.assertEqual(report["tied"], 2)
        self.assertEqual(report["changed_sets"], 0)
        self.assertEqual(report["first"]["rank"]["closing_delta"], -1)
        self.assertEqual(report["first"]["account"]["field"], "total_value")
        row["close_account"]["total_value"] = 30000
        row["candidates"].reverse()
        self.assertTrue(check()["matched"])
        row["decision_quotes"]["A"]["paused"] = False
        self.assertEqual(check()["first"]["quote"]["field"], "paused")
        header["initial_account"] = dict(initial, total_value=40000)
        with self.assertRaisesRegex(ValueError, "初始资金"):
            check()
        header["initial_account"] = initial
        end["days_written"] = 2
        with self.assertRaisesRegex(ValueError, "End record"):
            check()

    def test_tie_rotating_across_120_requires_both_sources(self):
        prefix = [str(i) for i in range(118)]
        ref = dict(date=self.day, candidates=prefix + ["B", "C"],
                   universe=[[c, False, 30, 1] for c in "ABC"])
        local = dict(candidates=prefix + ["A", "B"])
        diff = list(rank_differences(local, ref, dict(A=30, B=30, C=30)))
        self.assertEqual([d["rank"] for d in diff], [119, 120])
        self.assertTrue(all(d["crosses_cutoff"] for d in diff))
        self.assertTrue(diff[0]["local_only"])
        self.assertTrue(diff[1]["reference_only"])
        changed = list(rank_differences(local, ref, dict(A=29, B=30, C=30)))
        self.assertFalse(changed[0]["tied"])
        self.assertEqual(changed[0]["local_cap"], 29)
        self.assertFalse(any(d["crosses_cutoff"] for d in changed))

    def test_rejects_corrupt_parquet(self):
        self.extract()
        (self.data / "market.parquet").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "checksum"):
            run_market(self.data, self.out, Decimal(30000))
        self.assertFalse(self.out.exists())

    def test_rejects_future_valuation_day(self):
        self.row["previous_trade_date"] = self.day
        with self.assertRaisesRegex(ValueError, "previous trading date"):
            self.extract()
        self.assertFalse(self.data.exists())

    def test_missing_decision_data_fails_even_when_cash_is_limited(self):
        del self.row["decision_quotes"]["A"]
        self.extract()
        with self.assertRaisesRegex(ValueError, "Missing decision data.*A"):
            run_market(self.data, self.out, Decimal(30000))
        self.assertFalse(self.out.exists())
