import json
import unittest
from datetime import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from quant_backtest.__main__ import demo
from quant_backtest.web import Handler, Workspace
from quant_backtest.universe import build_universe


class WebTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Workspace(Path(tmp.name))
        demo(self.ws.demo)
        self.data = dict(sample="demo", start="2024-01-02", end="2024-03-01",
                         cash="100000", fast=5, slow=20)

    def test_history_reopens_same_ledger(self):
        report = self.ws.run(self.data)
        saved = self.ws.read(report["id"])
        self.assertEqual(saved, report)
        self.assertEqual(saved["summary"]["days"], 44)
        self.assertEqual(saved["summary"]["closing_equity"], saved["days"][-1]["total_value"])
        self.assertEqual(saved["summary"]["fills"], 1)
        again = self.ws.run(self.data)
        self.assertNotEqual(report["id"], again["id"])
        self.assertEqual(report["days"], again["days"])
        self.assertEqual(len(self.ws.history()), 2)
        compared = self.ws.compare(dict(left=report["id"], right=again["id"]))
        self.assertEqual(compared["first"], [])
        self.assertEqual(compared["differing_days"], 0)
        self.assertEqual(compared["parameters"], [])

    def test_compare_rejects_self_unknown_id_and_different_calendar(self):
        first = self.ws.run(self.data)
        later = self.ws.run(dict(self.data, start="2024-01-03"))
        for key in (first["id"], "../demo", later["id"]):
            with self.assertRaises(ValueError):
                self.ws.compare(dict(left=first["id"], right=key))

    def test_compare_cash_and_execution(self):
        first = self.ws.run(self.data)
        other = self.ws.run(dict(self.data, cash="50000"))
        result = self.ws.compare(dict(left=first["id"], right=other["id"]))
        self.assertEqual(result["parameters"][0]["field"], "initial_cash")
        self.assertEqual(result["first"][0]["date"], "2024-01-02")
        self.assertEqual(result["first"][0]["closing_delta"], -50000)
        self.assertIn("orders", result["counts"])
        self.assertEqual(result["differing_days"], 44)

    def test_invalid_inputs_do_not_publish(self):
        for change in [dict(cash="NaN"), dict(cash="-1"), dict(cash="1.001"),
                       dict(start="2024-01-06"), dict(start="2024-02-01", end="2024-01-02"),
                       dict(sample="../demo"), dict(fast=20)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.ws.run(self.data | change)
        self.assertEqual(self.ws.history(), [])

    def test_pool_catalog_and_selection_guards(self):
        root = self.ws.demo.parent
        day = "2012-01-04"
        sample = self.ws.source / "market-jan"
        sample.mkdir(parents=True)
        (sample / "manifest.json").write_text(json.dumps({"sessions": [day]}))
        cal = root / "dates.csv"
        cal.write_text("date\n2012-01-05\n")
        records = root / "members.csv"
        records.write_text("date,symbol,available_at\n2012-01-05,A,2012-01-05 09:00\n")
        for name, cutoff in (("early", time(9)), ("late", time(9, 35))):
            build_universe(cal, records, self.ws.universes / name, name, "snapshots", cutoff)
        ids = {v["source"]: k for k, v in self.ws.pools().items()}
        data = dict(sample="jan", start=day, end=day, cash="100000")
        for key, message in [(ids["early"], "覆盖"), (ids["late"], "09:00"), ("../early", "不存在")]:
            with self.assertRaisesRegex(ValueError, message):
                self.ws.run(dict(data, pool=key))
        with self.assertRaisesRegex(ValueError, "不适用"):
            self.ws.run(dict(self.data, pool=ids["early"]))
        self.assertFalse(self.ws.history())

    def test_local_http_boundary(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.workspace = self.ws
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for method, path, headers, status in [
                    ("GET", "/", {}, 200),
                    ("GET", "/catalog", {}, 200),
                    ("GET", "/../README.md", {}, 404),
                    ("GET", "/catalog", {"Host": "example.org"}, 403),
                    ("POST", "/run", {"Origin": "https://example.org"}, 403),
                    ("POST", "/run", {"Content-Type": "text/plain"}, 400),
                    ("POST", "/run", {"Content-Type": "application/json"}, 200),
                ]:
                    conn = HTTPConnection(*server.server_address, timeout=5)
                    conn.request(method, path, json.dumps(self.data) if method == "POST" else None, headers)
                    reply = conn.getresponse()
                    self.assertEqual(reply.status, status)
                    reply.read()
                    conn.close()
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(len(self.ws.history()), 1)
