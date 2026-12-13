from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from quant_backtest.v0_replay import Account, load_dividends, load_factors, replay_reference
from quant_backtest.dividends import prepare_dividends


class ReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "trace.jsonl"
        self.csv = root / "bars.csv"
        self.out = root / "result"
        self.day = "2012-01-04"
        self.initial = dict(available_cash=30000, total_value=30000, positions={})
        self.header = dict(type="run", schema_version=1, source_sha256="a"*64,
                           expected_days=[self.day], initial_account=self.initial, run_params=dict(frequency="day"))
        self.end = dict(type="end", days_written=1, last_day=self.day)
        self.quote = dict(paused=False, last_price=11, low_limit=9, high_limit=11)
        self.row = dict(type="day", date=self.day, input_errors={}, trade_at=self.day+" 09:35:00",
                        requests=[], orders=[], trades=[], target_position_value=1000,
                        before_trade=self.initial, close_account=dict(self.initial, positions_value=0),
                        daily_bars=[dict(code="A", close=10)], decision_quotes={"A": self.quote},
                        candidates=["A"])
        self.write_trace()

    def write_trace(self):
        self.path.write_text("".join(json.dumps(r)+"\n" for r in (self.header, self.row, self.end)),
                             encoding="utf-8")

    def bars(self, *rows):
        self.csv.write_text("time,code,close\n"+"".join(self.day+" "+r+"\n" for r in rows), encoding="utf-8")

    def test_only_exact_minute_is_used_and_price_drives_order(self):
        self.bars("09:34:00,A,11", "09:35:00,A,10", "09:36:00,A,11")
        result = replay_reference(self.path, out=self.out, minute_bars=self.csv)
        self.assertEqual(result["first_difference"]["field"], "last_price")
        self.assertEqual(result["first_difference"]["closing_equity_difference"], -6)
        ledger = json.loads((self.out / "ledger.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(ledger["requests"][0]["filled"], 100)
        self.assertEqual(ledger["positions"]["A"]["closeable_amount"], 0)

    def test_missing_and_duplicate_bar_do_not_publish(self):
        for rows in [("09:36:00,A,11",), ("09:35:00,A,11",)*2]:
            self.bars(*rows)
            with self.assertRaises(ValueError):
                replay_reference(self.path, out=self.out, minute_bars=self.csv)
            self.assertFalse(self.out.exists())

    def test_zero_volume_needs_all_five_minutes(self):
        self.quote["last_price"] = 10
        self.write_trace()
        for start, count in [(31, 1), (32, 0)]:
            self.csv.write_text("time,code,close,volume\n" + "".join(
                f"{self.day} 09:{minute}:00,A,10,0\n" for minute in range(start, 36)))
            result = replay_reference(self.path, minute_bars=self.csv)
            self.assertEqual(result["canceled_no_volume"], count)
            self.assertEqual(result["fills"], 1-count)
            self.assertEqual(result["closing_cash"], 30000 if count else 28994)

    def test_net_dividend_and_ex_price_apply_before_exit(self):
        account = Account(self.initial)
        quote = dict(self.quote, last_price=10)
        event = dict(net_per_share=Decimal("0.08"), reference_price=Decimal("9.90"), source="fixture")
        first = account.session(date(2012, 1, 4), ["A"], {"A": quote}, {"A": 10}, {"A": event})
        self.assertEqual(first["dividends"], {})
        second = account.session(date(2012, 1, 5), [], {"A": quote}, {}, {"A": event})
        self.assertEqual(second["starting_cash"], 29002)
        self.assertEqual(second["dividends"]["A"]["valuation_change"], -10)
        self.assertEqual(second["target_position_value"], Decimal(29992)/30)
        self.assertEqual(second["positions"], {})

    def test_adjacent_factors_affect_sizing_only_and_require_both_dates(self):
        def funded_account():
            account = Account(self.initial)
            account.session(date(2012, 1, 4), ["A"], {"A": dict(self.quote, last_price=10)},
                            {"A": Decimal("21.21")})
            return account

        self.csv.write_text("time,code,factor\n2012-01-04,A,2.456\n2012-01-05,A,2.461\n2012-01-06,A,99\n")
        factors = load_factors(self.csv)
        event = dict(net_per_share=Decimal("0.04"), reference_price=Decimal("21.16"), source="fixture")
        arguments = (date(2012, 1, 5), [], {"A": dict(paused=True)}, {"A": 20}, {"A": event})
        actual = funded_account().session(*arguments, factors=factors, previous=self.day)
        baseline = funded_account().session(*arguments)
        self.assertEqual(actual["dividends"]["A"]["opening_mark"], Decimal("21.17"))
        self.assertEqual(actual["starting_cash"], 28998)
        self.assertEqual(actual["total_value"], baseline["total_value"])
        self.assertAlmostEqual((actual["target_position_value"] - baseline["target_position_value"]) * 30, 1)
        del factors[self.day, "A"]
        with self.assertRaisesRegex(ValueError, "Missing dividend adjustment factor"):
            funded_account().session(*arguments, factors=factors, previous=self.day)

    def test_duplicate_dividend_cannot_double_credit(self):
        path = self.path.with_name("cash.csv")
        path.write_text("date,symbol,net_per_share,reference_price,source\n"
                        + "2012-01-04,A,0.08,9.90,fixture\n"*2)
        with self.assertRaisesRegex(ValueError, "duplicate dividend"):
            replay_reference(self.path, dividends=path, out=self.out)
        self.assertFalse(self.out.exists())

    def test_stock_and_cash_distribution_before_trading_and_odd_lot_exit(self):
        account = Account(self.initial)
        quote = dict(self.quote, last_price=10)
        account.session(date(2012, 1, 4), ["A"], {"A": quote}, {"A": 10})
        event = dict(net_per_share=Decimal("0.08"), gross=Decimal("0.1"),
                     bonus_per_share=Decimal("0.2"), conversion_per_share=Decimal("0.3"),
                     reference_price=Decimal("6.60"))
        result = account.session(date(2012, 1, 5), [], {"A": dict(paused=True)}, {"A": 7}, {"A": event})
        credit = result["dividends"]["A"]
        self.assertEqual((credit["bonus_shares"], credit["conversion_shares"]), (20, 30))
        self.assertEqual(credit["valuation_change"], -10)
        self.assertEqual(result["starting_cash"], 29002)
        self.assertEqual(result["opening_cost"]["A"], Decimal("9.91") * 100 / 150)
        self.assertEqual(result["positions"]["A"]["closeable_amount"], 150)
        self.assertEqual(result["total_value"], 30052)
        exit_day = account.session(date(2012, 1, 6), [], {"A": quote}, {})
        self.assertEqual(exit_day["requests"][0]["filled"], -150)
        self.assertFalse(account.avg_cost)

    def test_pure_conversion_and_failed_session_retry(self):
        account = Account(self.initial)
        quote = dict(self.quote, last_price=10)
        account.session(date(2012, 1, 4), ["A"], {"A": quote}, {"A": 10})
        event = dict(net_per_share=0, gross=0, conversion_per_share=Decimal("0.1"),
                     reference_price=Decimal("9.09"))
        with self.assertRaises(KeyError):
            account.session(date(2012, 1, 5), ["A"], {"A": quote}, {}, {"A": event})
        self.assertEqual(account.shares["A"], 100)
        self.assertEqual(account.avg_cost["A"], Decimal("10.01"))
        result = account.session(date(2012, 1, 5), [], {"A": quote}, {}, {"A": event})
        self.assertEqual(result["starting_cash"], 28994)
        self.assertEqual(result["opening_sellable"]["A"], 110)
        self.assertEqual(result["requests"][0]["filled"], -110)

    def test_fractional_allocation_fails_without_mutating_balances(self):
        account = Account(self.initial)
        account.shares["A"] = 101
        event = dict(net_per_share=1, bonus_per_share=Decimal("0.1"), reference_price=9)
        with self.assertRaisesRegex(ValueError, "Fractional"):
            account.session(date(2012, 1, 5), [], {}, {}, {"A": event})
        self.assertEqual(account.cash, 30000)
        self.assertEqual(account.shares["A"], 101)

    def test_full_audit_retains_first_difference_and_continues(self):
        next_day = "2012-01-05"
        self.header["expected_days"].append(next_day)
        first = dict(self.row, target_position_value=999)
        second = dict(self.row, date=next_day, trade_at=next_day+" 09:35:00",
                      before_trade=dict(self.initial, available_cash=100))
        rows = (self.header, first, second, dict(self.end, days_written=2, last_day=next_day))
        self.path.write_text("".join(json.dumps(r)+"\n" for r in rows), encoding="utf-8")
        self.assertEqual(replay_reference(self.path)["days"], 1)
        result = replay_reference(self.path, audit_all=True, out=self.out)
        self.assertFalse(result["matched"])
        self.assertEqual(result["first_difference"]["date"], self.day)
        self.assertEqual(result["divergent_days"], 2)
        self.assertEqual(result["difference_counts"], {"cash_before_trading": 1, "target_position_value": 1})
        self.assertEqual(result["closing_cash"], 30000)

    def test_offline_distribution_checks_record_date_and_held_shares(self):
        symbol = "000001.XSHE"
        self.row.update(candidates=[symbol], decision_quotes={symbol: self.quote}, previous_trade_date="2011-12-30")
        self.write_trace()
        raw = self.path.with_name("raw")
        raw.mkdir()
        event = dict(code="sz.000001", dividOperateDate=self.day, dividPlanDate="2011-12-22",
                     dividPayDate=self.day, dividRegistDate="2011-12-30", dividCashPsBeforeTax="0.05",
                     dividStocksPs="", dividReserveToStockPs="", bars=[dict(date=self.day, preclose="9.95")])
        for key, change in [("cash", {}), ("stock", {"dividStocksPs": "0.1"}),
                            ("early", {"dividRegistDate": "2011-12-29"}),
                            ("late", {"dividPlanDate": self.day})]:
            with self.subTest(key=key):
                (raw / f"{symbol}.json").write_text(json.dumps([dict(event, **change)]))
                out = self.out / key
                summary = prepare_dividends(self.path, out, "0.8", raw)
                self.assertEqual(summary["unsupported"], int(bool(change)))
                actions = load_dividends(out / "dividends.csv", [self.day])[self.day]
                if not change:
                    self.assertEqual(actions[symbol]["net_per_share"], Decimal("0.04"))
                    self.assertEqual(actions[symbol]["reference_price"], Decimal("9.95"))
                    continue
                account = Account(self.initial)
                account.shares[symbol] = 100
                with self.assertRaisesRegex(ValueError, "Unsupported action.*000001"):
                    account.session(date.fromisoformat(self.day), [], {}, {}, actions)

    def test_tied_ranks_reported_even_when_all_trading_blocked(self):
        self.row.update(candidates=["B", "A"], universe=[["B", False, 1, 2], ["A", False, 1, 2],
                                                        ["C", True, 0, 1], ["D", False, 0, -1]])
        self.row["decision_quotes"]["B"] = dict(paused=True)
        self.write_trace()
        result = replay_reference(self.path, rank_locally=True)
        self.assertFalse(result["matched"])
        self.assertTrue(result["execution_matched"])
        self.assertEqual(result["first_difference"]["rank"], 1)
        self.assertEqual(result["first_difference"]["local"], "A")

    def test_shared_cash_and_next_day_exit(self):
        account = Account(self.initial)
        codes = [str(i) for i in range(31)]
        quotes = {c: dict(self.quote, last_price=10) for c in codes}
        closes = dict.fromkeys(codes, 10)
        first = account.session(date(2012, 1, 4), codes, quotes, closes)
        self.assertEqual(list(first["positions"]), codes[:29])
        self.assertEqual(first["available_cash"], 826)
        quotes["0"]["paused"] = True
        second = account.session(date(2012, 1, 5), [], quotes, closes)
        self.assertEqual(second["positions"]["0"]["closeable_amount"], 100)
        self.assertEqual(second["requests"][0]["filled"], -100)
        self.assertEqual(second["requests"][0]["fee"], Decimal("5.999"))
        self.assertEqual(second["blocked_exits"], {"0": "paused"})

    def test_overnight_share_change_is_detected_before_trading(self):
        self.row["before_trade"] = dict(self.initial, positions={"A": dict(total_amount=200, closeable_amount=100)})
        self.write_trace()
        result = replay_reference(self.path)
        self.assertEqual(result["first_difference"]["field"], "before_trade.total_amount")
        self.assertEqual(result["first_difference"]["reference"], 200)

    def test_blocked_exits_survive_and_cash_break_skips_trim(self):
        account = Account(self.initial)
        account.cash = Decimal(20)
        account.shares = {"A": 100, "B": 100, "C": 200}
        quotes = {"A": self.quote, "B": dict(self.quote, last_price=9), "C": dict(self.quote, last_price=10)}
        result = account.session(date(2012, 1, 5), ["C"], quotes, dict.fromkeys(quotes, 10))
        self.assertEqual(result["blocked_exits"], {"A": "upper_limit", "B": "lower_limit"})
        self.assertEqual(result["skipped_trims"], ["C"])
        self.assertEqual(result["requests"], [])
        self.assertEqual(set(result["positions"]), set(quotes))
