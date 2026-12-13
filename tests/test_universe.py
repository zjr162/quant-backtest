from datetime import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import duckdb

from quant_backtest.data import read_csv_rows
from quant_backtest.universe import build_universe


class UniverseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calendar = self.root / "calendar.csv"
        self.records = self.root / "input.csv"
        self.out = self.root / "output"
        self.days = ["2012-12-31", "2013-01-04", "2013-01-07", "2013-01-08", "2013-01-09"]
        self.calendar.write_text("date,expected_count\n" + "".join(day+",1\n" for day in self.days))

    def build(self, rows, mode="snapshots"):
        header = "date,symbol,available_at" + (",action" if mode == "events" else "")
        self.records.write_text("\n".join([header, *rows]), encoding="utf-8")
        return build_universe(self.calendar, self.records, self.out, "fixture", mode, time(9, 35))

    def test_reentry_and_annual_union_round_trip(self):
        rows = [f"{d},{s},{d} 09:35" for d, s in zip(self.days, ["001", "002", "001", "002", "002"])]
        self.build(rows)
        annual = {(r["year"], r["symbol"]): r for r in read_csv_rows(self.out / "annual.csv", {"year"})}
        self.assertEqual(annual["2012", "001"]["additions"], "0")
        self.assertEqual(annual["2013", "001"]["removals"], "2")
        self.assertEqual(annual["2013", "002"]["additions"], "2")
        rebuilt = self.root / "rebuilt"
        build_universe(self.calendar, self.out / "changes.csv", rebuilt, "fixture", "events", time(9, 35))
        with duckdb.connect() as db:
            for folder in (self.out, rebuilt):
                actual = db.read_parquet(str(folder / "members.parquet")).order("date").fetchall()
                self.assertEqual([s for _, s in actual], ["001", "002", "001", "002", "002"])

    def test_first_session_exit_has_zero_active_days(self):
        self.build(["2012-12-31,A,2012-12-30 16:00,initial",
                    "2013-01-04,A,2013-01-03 16:00,remove",
                    "2013-01-04,B,2013-01-03 16:00,add"], "events")
        annual = list(read_csv_rows(self.out / "annual.csv", {"symbol"}))
        self.assertEqual((annual[1]["symbol"], annual[1]["removals"], annual[1]["active_days"]), ("A", "1", "0"))
        self.assertEqual(annual[2]["active_days"], "4")

    def test_rejects_incomplete_or_unavailable_snapshots(self):
        first = "2012-12-31,A,2012-12-31 09:35"
        for rows, message in [
            ([first], "Missing membership"),
            ([first, first], "duplicate"),
            ([first, first.replace(",A,", ",B,")], "Membership count"),
            ([first+":01"], "Unavailable"),
            ([first+"+08:00"], "Unavailable"),
            (["2013-01-01,A,2012-12-31 09:35"], "Unexpected"),
        ]:
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, message):
                self.build(rows)
            self.assertFalse(self.out.exists())

    def test_invalid_event_transitions(self):
        for event in ("A,2013-01-04 09:00,add", "B,2013-01-04 09:00,remove"):
            with self.assertRaisesRegex(ValueError, "Invalid membership transition"):
                self.build(["2012-12-31,A,2012-12-31 09:00,initial", "2013-01-04,"+event], "events")
            self.assertFalse(self.out.exists())
