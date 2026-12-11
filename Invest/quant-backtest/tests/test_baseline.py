import unittest
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from quant_backtest.data import create_snapshot
from quant_backtest.engine import Settings, backtest, fees


DAYS = [date(2024, 1, number) for number in (2, 3, 4, 5, 8)]


def bar(i, opening=10, close=10, previous=10, **fields):
    day = DAYS[i]
    return {
        "date": day, "symbol": "sh.600000", "open": opening, "high": max(opening, close),
        "low": min(opening, close), "close": close, "preclose": previous, "volume": 10000,
        "amount": 10000 * close, "is_trading": True, "is_st": False, "lower_limit": 8, "upper_limit": 12,
        "available_at": datetime.combine(day, time(18)), **fields,
    }


class BacktestTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = Settings("sh.600000", DAYS[0], DAYS[-1], fast=1, slow=2,
                                 cash=Decimal("1005"), exposure=Decimal(1), slippage_bps=Decimal(0))

    def snapshot(self, bars, name="data", sessions=DAYS):
        data = self.root / name
        create_snapshot(data, sessions, bars, {"name": "test"})
        return data

    def test_order_waits_for_next_open_and_cash_matches(self):
        data = self.snapshot([bar(0), bar(1), bar(2, close=11), bar(3, opening=11, close=11, previous=11),
                              bar(4, opening=11, close=11, previous=11)])
        summary, equity, orders = backtest(data, self.settings, signal=lambda history, _: history.decision_at.date() == DAYS[0])
        self.assertEqual([(o["signal_date"], o["date"], o["filled"]) for o in orders],
                         [(DAYS[0], DAYS[1], 100), (DAYS[1], DAYS[2], -100)])
        self.assertEqual(equity[0]["shares"], 0)
        self.assertEqual(equity[1]["cash"], Decimal("0"))
        self.assertEqual(summary["total_fees"], Decimal("10.50"))
        self.assertEqual(summary["final_equity"], Decimal("994.50"))

    def test_late_close_does_not_enter_strategy_history(self):
        late = datetime.combine(DAYS[2], time(8))
        data = self.snapshot([bar(0), bar(1, close=11, available_at=late), bar(2, opening=11, close=11, previous=11),
                              bar(3, opening=11, close=11, previous=11), bar(4, opening=11, close=11, previous=11)])
        observations = []

        def observe(history, settings):
            observations.append(history.closes(settings.symbol, 10))

        _, _, orders = backtest(data, self.settings, signal=observe)
        self.assertEqual(observations[1], [(DAYS[0], Decimal("10"))])
        self.assertIn((DAYS[1], Decimal("11")), observations[2])
        self.assertEqual(orders, [])

    def test_changed_future_does_not_change_past_orders_or_equity(self):
        prior = [bar(0), bar(1, close=11), bar(2, opening=10, close=10, previous=11)]
        base = self.snapshot(prior + [bar(3), bar(4)])
        altered = self.snapshot(prior + [bar(3, opening=9, close=9), bar(4, close=8, previous=9)], "alternate")
        settings = replace(self.settings, cash=Decimal("1200"))
        _, base_equity, base_orders = backtest(base, settings)
        _, alt_equity, alt_orders = backtest(altered, settings)
        self.assertTrue(base_orders)
        self.assertEqual(base_equity[:3], alt_equity[:3])
        self.assertEqual([o for o in base_orders if o["date"] <= DAYS[2]],
                         [o for o in alt_orders if o["date"] <= DAYS[2]])

    def test_next_open_checks_limits_halt_and_cash(self):
        data = self.snapshot([bar(0), bar(1, opening=12),
                              bar(2, is_trading=False, volume=0, amount=0), bar(3, opening=11), bar(4)])
        _, _, orders = backtest(data, self.settings, signal=lambda *_: True)
        self.assertEqual([o["status"] for o in orders],
                         ["buy_at_upper_limit", "suspended", "insufficient_cash", "filled"])
        self.assertEqual(orders[-1]["filled"], 100)

    def test_reference_change_while_holding_fails(self):
        data = self.snapshot([bar(0), bar(1), bar(2, previous=9), bar(3), bar(4)])
        with self.assertRaisesRegex(ValueError, "changed previous-close reference"):
            backtest(data, self.settings, signal=lambda *_: True)

    def test_duplicate_snapshot_does_not_publish(self):
        with self.assertRaisesRegex(ValueError, "Duplicate daily bar"):
            self.snapshot([bar(0), bar(0)])
        self.assertFalse((self.root / "data").exists())

    def test_stamp_duty_is_effective_on_historical_date(self):
        amount = Decimal("10000")
        self.assertEqual(fees(amount, False, date(2023, 8, 25), self.settings), Decimal("15"))
        self.assertEqual(fees(amount, False, date(2023, 8, 28), self.settings), Decimal("10"))
        self.assertEqual(fees(amount, True, date(2023, 8, 28), self.settings), Decimal("5"))
