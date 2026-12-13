from decimal import Decimal
from datetime import date, time, timedelta
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from quant_backtest.market_import import import_market
from quant_backtest.v0_market import run_market
from quant_backtest.universe import build_universe
from quant_backtest.audit import audit
import duckdb

from quant_backtest.coverage import inspect_market, potential_exit_gaps
from quant_backtest.web import Workspace


class MarketImportTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.source = Path(root.name) / "market.jsonl.gz"
        self.out = Path(root.name) / "snapshot"
        days = ["2012-01-04", "2012-01-05"]
        prior = "2011-12-30"
        self.rows = [dict(schema="jq-market-1", previous=prior, sessions=days)]
        for i, day in enumerate(days):
            universe = [[str(k), bool(i and k == 0), min(k, 119), 1] for k in range(121)]
            quotes = [[code, False, 9, 11, 10, [
                [f"{day} 09:{m}:00", 10, 500] for m in range(31, 36)
            ]] for code, *_ in universe]
            self.rows.append(dict(day=day, previous=prior, universe=universe, quotes=quotes))
            prior = day
        self.rows.append(dict(complete=2))

    def load(self):
        with gzip.open(self.source, "wt", encoding="utf8") as stream:
            for row in self.rows:
                stream.write(json.dumps(row) + "\n")
        return import_market(self.source, self.out)

    def split(self):
        files = []
        for row in self.rows[1:-1]:
            path = self.source.parent / (row["day"] + ".gz")
            header = dict(self.rows[0], previous=row["previous"], sessions=[row["day"]])
            with gzip.open(path, "wt", encoding="utf8") as stream:
                for record in (header, row, {"complete": 1}):
                    stream.write(json.dumps(record) + "\n")
            files.append(path)
        return files

    def test_partition_rejects_gap_overlap_and_missing_prior_candidate(self):
        first, second = self.split()
        for a, b in [(first, first), (second, first)]:
            with self.assertRaisesRegex(ValueError, "分区不连续"):
                import_market(a, self.out, parts=[b])
        self.rows[2]["previous"] = "2012-01-03"
        first, second = self.split()
        with self.assertRaisesRegex(ValueError, "分区不连续"):
            import_market(first, self.out, parts=[second])
        self.rows[2]["previous"] = "2012-01-04"
        self.rows[2]["quotes"].pop(0)
        first, second = self.split()
        with self.assertRaisesRegex(ValueError, "历史候选"):
            import_market(first, self.out, parts=[second])
        self.assertFalse(self.out.exists())

    def test_external_calendar_detects_self_consistent_gap(self):
        calendar = self.source.parent / "calendar.csv"
        calendar.write_text("date\n2012-01-04\n2012-01-05\n2012-01-06\n")
        first, second = self.split()
        with self.assertRaisesRegex(ValueError, "2012-01-06"):
            import_market(first, self.out, parts=[second], calendar=calendar)
        self.assertFalse(self.out.exists())
        calendar.write_text("date\n2012-01-04\n2012-01-05\n")
        report = import_market(first, self.out, parts=[second], calendar=calendar)
        self.assertEqual(report["partitions"], 2)
        manifest = json.loads((self.out / "manifest.json").read_bytes())
        self.assertEqual(len(manifest["calendar_sha256"]), 64)
        self.assertEqual(manifest["partitions"][1]["previous"], "2012-01-04")

    def test_exit_warning_carries_paused_and_limit_down_across_blocks(self):
        days = [(date(2015, 1, 1) + timedelta(days=i)).isoformat() for i in range(24)]
        with duckdb.connect() as db:
            db.execute("CREATE TABLE candidates (day DATE, code VARCHAR, rank INTEGER)")
            db.execute("CREATE TABLE market (day DATE, code VARCHAR, paused BOOLEAN, "
                       "last_price INTEGER, high_limit INTEGER, low_limit INTEGER)")
            db.executemany("INSERT INTO candidates VALUES (?, ?, 1)",
                           [(days[19], c) for c in "ABCD"] + [(days[22], "B")])
            db.executemany("INSERT INTO market VALUES (?, ?, ?, ?, 11, 9)", [
                (days[20], "A", True, None), (days[21], "A", False, 9),
                (days[20], "B", True, None), (days[21], "B", True, None),
                (days[20], "C", False, 10)])
            self.assertEqual(potential_exit_gaps(db, days), [
                dict(date=days[20], code="D", removed=days[20]),
                dict(date=days[22], code="A", removed=days[20]),
                dict(date=days[23], code="B", removed=days[23])])

    def test_coverage_calendar_and_candidate_counts(self):
        self.rows[1]["quotes"][0] = ["0", True, None, None, 10, []]
        self.load()
        calendar = self.source.parent / "calendar.csv"
        calendar.write_text("date\n2011-12-30\n2012-01-04\n2012-01-05\n")
        report = inspect_market(self.out, calendar=calendar)
        self.assertTrue(report["has_gaps"])
        before, current = report["annual"]
        self.assertEqual(before["missing_days"], ["2011-12-30"])
        self.assertEqual(before["sessions"], 0)
        self.assertEqual(current["candidates"], 240)
        self.assertEqual(current["paused"], 1)
        limited = inspect_market(self.out, calendar=calendar, universe=self.pool(), start="2012-01-04")
        self.assertFalse(limited["has_gaps"])
        self.assertEqual(limited["annual"][0]["candidates"], 2)
        self.assertEqual(limited["warnings"], [])

    def test_coverage_reports_unquoted_custom_member(self):
        for row in self.rows[1:-1]:
            row["universe"].append(["OUT", False, 10000, 1])
        self.load()
        self.assertFalse(inspect_market(self.out)["has_gaps"])
        report = inspect_market(self.out, universe=self.pool(first="OUT"))
        self.assertTrue(report["has_gaps"])
        self.assertEqual(report["quote_examples"][0],
                         dict(date="2012-01-04", rank=1, code="OUT", issue="missing_quote"))

    def test_import_run_and_sell_excluded_holding(self):
        report = self.load()
        self.assertEqual(report["volume_observations"], 242)
        result = self.out.parent / "run"
        run_market(self.out, result, Decimal(100000))
        first, second = map(json.loads, (result / "ledger.jsonl").read_text().splitlines())
        self.assertIn("0", first["positions"])
        self.assertNotIn("0", second["candidates"])
        self.assertLess(second["requests"][0]["filled"], 0)
        self.assertNotIn("0", second["positions"])

    def test_research_web_preflight_and_version_change(self):
        ws = Workspace(self.source.parent)
        self.out = ws.markets / "fixture"
        self.load()
        key, = ws.catalog()
        params = dict(sample=key, start="2012-01-04", end="2012-01-05", cash="100000")
        report = ws.run(params, inspect_only=True)
        self.assertEqual(report["annual"][0]["candidates"], 240)
        self.assertIn("公司行动", report["warnings"][-1])
        self.assertEqual(ws.history(), [])
        run = ws.run(params)
        self.assertEqual(run["research"], "fixture")
        self.assertEqual(run["summary"]["sha256"]["manifest"], report["sha256"]["manifest"])
        (self.out / "dividends.csv").write_text("date,symbol,net_per_share,reference_price,source\n")
        self.assertNotIn(key, ws.catalog())
        with self.assertRaises(ValueError):
            ws.run(params)
        self.assertEqual(ws.read(run["id"]), run)
        params["sample"], = ws.catalog()
        self.assertIn("dividends", ws.run(params)["summary"]["sha256"])

    def pool(self, first="0", cutoff=time(9), length=2):
        root = self.source.parent
        calendar = root / "calendar.csv"
        records = root / "members.csv"
        days = self.rows[0]["sessions"][:length]
        calendar.write_text("date\n" + "\n".join(days))
        records.write_text("date,symbol,available_at\n" + "".join(
            f"{d},{s},{d} 09:00\n" for d, s in zip(days, [first, "120"])))
        folder = root / "pool"
        build_universe(calendar, records, folder, "test", "snapshots", cutoff)
        return folder

    def test_pool_before_ranking_and_paused_exit(self):
        self.rows[2]["universe"][0][1] = False
        self.rows[2]["quotes"][0] = ["0", True, None, None, 10, []]
        self.load()
        result = self.out.parent / "result"
        summary = run_market(self.out, result, Decimal(100000), universe=self.pool())
        first, second = map(json.loads, (result / "ledger.jsonl").read_text().splitlines())
        self.assertEqual(first["candidates"], ["0"])
        self.assertEqual(second["candidates"], ["120"])
        self.assertEqual(second["blocked_exits"], {"0": "paused"})
        self.assertEqual(set(second["positions"]), {"0", "120"})
        self.assertEqual(summary["universe"]["member_days"], 2)
        with self.assertRaisesRegex(ValueError, "自定义股票池"):
            audit(None, None, self.out, result)

    def test_reject_late_pool(self):
        self.load()
        with self.assertRaisesRegex(ValueError, "09:00"):
            run_market(self.out, self.out.parent / "result", Decimal(100000),
                       universe=self.pool(cutoff=time(9, 35)))

    def test_pool_missing_session(self):
        self.load()
        with self.assertRaisesRegex(ValueError, "2012-01-05"):
            run_market(self.out, self.out.parent / "result", Decimal(100000), universe=self.pool(length=1))

    def test_pool_unknown_member(self):
        self.load()
        with self.assertRaisesRegex(ValueError, "2012-01-04 UNKNOWN"):
            run_market(self.out, self.out.parent / "result", Decimal(100000), universe=self.pool("UNKNOWN"))

    def test_pool_checksum(self):
        self.load()
        pool = self.pool()
        (pool / "members.parquet").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "哈希"):
            run_market(self.out, self.out.parent / "result", Decimal(100000), universe=pool)

    def test_listed_requires_quotes_even_outside_top_120(self):
        self.rows[0]["coverage"] = "listed"
        self.rows[1]["universe"][-1][2] = 5000
        self.rows[1]["quotes"].pop()
        with self.assertRaisesRegex(ValueError, "2012-01-04.*120"):
            self.load()

    def test_listed_pool_selects_beyond_global_cutoff(self):
        self.rows[0]["coverage"] = "listed"
        self.rows[1]["universe"][-1][2] = 5000
        self.load()
        result = self.out.parent / "result"
        run_market(self.out, result, Decimal(100000), universe=self.pool(first="120"))
        first = json.loads((result / "ledger.jsonl").read_text().splitlines()[0])
        self.assertEqual(first["candidates"], ["120"])
        self.assertIn("120", first["positions"])

    def test_exit_on_first_day_of_next_quote_block(self):
        first = self.rows[1]
        prior = self.rows[0]["previous"]
        sessions = []
        for i in range(23):
            day = (date(2012, 1, 4) + timedelta(days=i)).isoformat()
            item = json.loads(json.dumps(first).replace(first["day"], day))
            item["previous"] = prior
            sessions.append(item)
            prior = day
        sessions[-1]["universe"][0][1] = True
        self.rows[0]["sessions"] = [s["day"] for s in sessions]
        self.rows = [self.rows[0], *sessions, dict(complete=23)]
        self.load()
        result = self.out.parent / "result"
        run_market(self.out, result, Decimal(100000))
        last = json.loads((result / "ledger.jsonl").read_text().splitlines()[-1])
        self.assertNotIn("0", last["candidates"])
        self.assertEqual(last["requests"][0]["security"], "0")
        self.assertLess(last["requests"][0]["filled"], 0)

    def test_cross_year_resume_through_dividend_suspension_and_exit(self):
        days = ["2011-12-30", "2012-01-04", "2012-01-05"]
        prior = "2011-12-29"
        sessions = []
        for i, day in enumerate(days):
            row = json.loads(json.dumps(self.rows[1]).replace(self.rows[1]["day"], day))
            row["previous"] = prior
            row["universe"][0][1] = bool(i)
            sessions.append(row)
            prior = day
        sessions[1]["quotes"][0] = ["0", True, None, None, 9.9, []]
        self.rows[0].update(sessions=days, previous="2011-12-29")
        self.rows = [self.rows[0], *sessions, dict(complete=3)]
        self.load()
        base = self.out.parent
        div = base / "div.csv"
        div.write_text("date,symbol,net_per_share,reference_price,source,gross\n2012-01-04,0,0.08,9.90,fixture,0.10\n")
        factors = base / "factors.csv"
        factors.write_text("time,code,factor\n2011-12-30,0,99\n2012-01-04,0,100\n")
        def run(name, **kwargs):
            return run_market(self.out, base / name, Decimal(100000), div, factors, **kwargs)
        expected = run("whole")
        first_file, *parts = self.split()
        imported = base / "merged"
        import_market(first_file, imported, parts=parts)
        merged = run_market(imported, base / "merged-result", Decimal(100000), div, factors)
        self.assertEqual(expected["ledger_sha256"], merged["ledger_sha256"])
        run("dec", end=days[0])
        run("first", end=days[1], resume=base / "dec")
        actual = run("final", resume=base / "first")
        self.assertEqual(actual["resumed_through"], days[1])
        for key in ("ledger_sha256", "max_drawdown", "fees", "requests", "fills", "closing_equity"):
            self.assertEqual(actual[key], expected[key], key)
        first, second, third = map(json.loads, (base / "final/ledger.jsonl").read_text().splitlines())
        self.assertEqual(first["positions"]["0"]["closeable_amount"], 0)
        self.assertEqual(Decimal(second["dividends"]["0"]["cash"]), 24)
        self.assertEqual(second["blocked_exits"], {"0": "paused"})
        self.assertEqual(third["opening_sellable"]["0"], 300)
        self.assertEqual(third["requests"][0]["filled"], -300)

    def test_resume_rejects_wrong_inputs_and_modified_ledger(self):
        self.load()
        base = self.out.parent
        run_market(self.out, base / "prefix", Decimal(100000), end="2012-01-04")
        with self.assertRaisesRegex(ValueError, "本金"):
            run_market(self.out, base / "failed", Decimal(50000), resume=base / "prefix")
        (base / "prefix/ledger.jsonl").write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "哈希"):
            run_market(self.out, base / "failed", Decimal(100000), resume=base / "prefix")
        self.assertFalse((base / "failed").exists())

    def test_missing_excluded_security(self):
        self.rows[2]["quotes"].pop(0)
        with self.assertRaisesRegex(ValueError, "历史候选"):
            self.load()
        self.assertFalse(self.out.exists())

    def test_cutoff_tie_covered(self):
        self.rows[1]["quotes"].pop()
        with self.assertRaisesRegex(ValueError, "历史候选"):
            self.load()

    def test_future_minute(self):
        self.rows[1]["quotes"][0][-1][-1][0] = "2012-01-04 09:36:00"
        with self.assertRaisesRegex(ValueError, "五分钟"):
            self.load()
        self.assertFalse(self.out.exists())

    def test_truncated(self):
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "不完整"):
            self.load()
        self.assertFalse(self.out.exists())
