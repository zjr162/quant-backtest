import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from quant_backtest.reference import inspect_reference


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "reference.jsonl"
        self.source = Path(tmp.name) / "v0.py"
        self.source.write_bytes(b"# source\n")
        self.day = "2012-01-04"
        self.header = dict(type="run", schema_version=1, expected_days=[self.day],
                           source_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.row = dict(type="day", date=self.day, requests=[{}, {}], orders=[{}], trades=[{}],
                        trade_at=self.day + " 09:35:00", input_errors={})
        self.end = dict(type="end", days_written=1, last_day=self.day)

    def write_rows(self, *rows):
        self.path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8-sig")

    def test_counts_and_optional_source_validation(self):
        self.write_rows(self.header, self.row, self.end)
        result = inspect_reference(self.path, self.source)
        self.assertEqual((result["days"], result["requests"], result["orders"], result["trades"]), (1, 2, 1, 1))
        self.assertEqual(result["input_gaps"], {})
        self.assertTrue(result["source_checked"])
        self.source.write_bytes(b"# changed\n")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            inspect_reference(self.path, self.source)

    def test_rejects_incomplete_duplicate_out_of_order_and_extra_records(self):
        for rows in [(self.header, self.row), (self.header, self.end),
                     (self.header, self.row, self.row, self.end),
                     (self.header, dict(self.row, date="2012-01-05"), self.end),
                     (self.header, self.row, self.end, self.end)]:
            with self.subTest(rows=rows):
                self.write_rows(*rows)
                with self.assertRaises(ValueError):
                    inspect_reference(self.path)

    def test_reports_partial_data_and_absent_callback(self):
        self.write_rows(self.header, dict(self.row, trade_at=None, input_errors={"daily_bars": "unavailable"}), self.end)
        gaps = inspect_reference(self.path)["input_gaps"][self.day]
        self.assertEqual(gaps["daily_bars"], "unavailable")
        self.assertIn("trade_at", gaps)
