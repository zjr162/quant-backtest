from copy import deepcopy
import unittest

from quant_backtest.comparison import compare_runs


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        day = dict(date="2015-06-01", candidates=["000001", "000002"],
                   requests=[dict(security="000001", filled=100, fee="5", price="9.99")],
                   positions={"000001": dict(total_amount=100, avg_cost="9.99")},
                   total_value="100000.00")
        self.left = dict(id="a", sample="stress", summary=dict(initial_cash="100000", days=2,
                         start=day["date"], end="2015-06-02"), days=[day, dict(day, date="2015-06-02")])
        self.right = deepcopy(self.left)
        self.right["id"] = "b"

    def test_first_per_stage_is_chronological_and_preserves_order(self):
        self.right["days"][0]["total_value"] = "100000.00000001"
        self.right["days"][1]["candidates"] = ["000002", "000001"]
        self.right["days"][1]["requests"] = []
        result = compare_runs(self.left, self.right)
        account, rank, order, fill = result["first"]
        self.assertEqual(fill["stage"], "fills")
        self.assertEqual(account["stage"], "account")
        self.assertEqual(str(account["closing_delta"]), "1E-8")
        self.assertEqual(rank["ordinal"], 1)
        self.assertEqual(rank["right_code"], "000002")
        self.assertEqual(order["left_code"], "000001")
        self.assertIsNone(order["right"])
        self.assertEqual(result["final_delta"], 0)
        self.assertEqual(result["differing_days"], 2)

    def test_unfilled_intent_does_not_shift_actual_fills(self):
        self.right["days"][1]["requests"] = [dict(security="000002", filled=0, status="below_lot"),
                                            *self.left["days"][1]["requests"]]
        result = compare_runs(self.left, self.right)
        self.assertIn("orders", result["counts"])
        self.assertNotIn("fills", result["counts"])

    def test_decimal_scale_and_position_diff(self):
        self.right["days"][0]["total_value"] = "100000"
        self.assertEqual(compare_runs(self.left, self.right)["first"], [])
        self.right["days"][1]["positions"] = {}
        diff, = compare_runs(self.left, self.right)["first"]
        self.assertEqual(diff["stage"], "positions")
        self.assertEqual(diff["left_code"], "000001")
        self.assertEqual(diff["left"]["total_amount"], 100)
        self.assertIsNone(diff["right"])

    def test_no_calendar_or_strategy_coercion(self):
        self.right["days"].reverse()
        with self.assertRaisesRegex(ValueError, "交易日"):
            compare_runs(self.left, self.right)
        self.right["sample"] = "demo"
        with self.assertRaisesRegex(ValueError, "合成"):
            compare_runs(self.left, self.right)
