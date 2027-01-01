import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from prediction_market_quant import core as c  # noqa: E402


class FeesTest(unittest.TestCase):
    def test_matches_published_fee_table(self):
        # Polymarket docs fee table: 100 shares, taker rate 0.05 -> $1.25 at $0.50, $0.45 at $0.10
        self.assertAlmostEqual(c.polymarket_taker_fee(100, 0.50, 0.05), 1.25)
        self.assertAlmostEqual(c.polymarket_taker_fee(100, 0.10, 0.05), 0.45)
        self.assertAlmostEqual(c.polymarket_taker_fee(100, 0.90, 0.01), 0.09)

    def test_effective_price(self):
        self.assertAlmostEqual(c.effective_buy_price(0.50, fee_rate=0.05), 0.5125)
        self.assertAlmostEqual(c.effective_buy_price(0.50, slippage=0.01), 0.51)
        self.assertAlmostEqual(c.effective_buy_price(0.50, flat_fee_pct=2), 0.51)

    def test_rejects_bad_prices(self):
        for bad in (0, 1, -0.2, 1.5, float("nan")):
            with self.assertRaises(ValueError):
                c.effective_buy_price(bad)
        with self.assertRaises(ValueError):
            c.effective_buy_price(0.995, slippage=0.01)


class MarginTest(unittest.TestCase):
    def test_overround_and_proportional(self):
        self.assertAlmostEqual(c.overround([0.5, 0.3, 0.25]), 0.05)
        self.assertAlmostEqual(c.overround([0.48, 0.49]), -0.03)
        got = [round(p, 6) for p in c.remove_margin_proportional([0.5, 0.3, 0.25])]
        self.assertEqual(got, [0.47619, 0.285714, 0.238095])

    def test_shin_matches_reference_values(self):
        # Reference output of the `shin` Python package for decimal odds 2.6, 2.4, 4.3
        res = c.remove_margin_shin([1 / 2.6, 1 / 2.4, 1 / 4.3])
        for got, want in zip(res["probabilities"], [0.37299406, 0.40477941, 0.22222653]):
            self.assertAlmostEqual(got, want, places=7)
        self.assertAlmostEqual(sum(res["probabilities"]), 1.0)

    def test_shin_two_outcomes(self):
        res = c.remove_margin_shin([0.55, 0.50])
        self.assertAlmostEqual(sum(res["probabilities"]), 1.0)
        self.assertGreater(res["z"], 0)
        prop = c.remove_margin_proportional([0.55, 0.50])
        self.assertGreater(res["probabilities"][0], prop[0])

    def test_shin_without_margin(self):
        res = c.remove_margin_shin([0.48, 0.49])
        self.assertEqual(res["z"], 0.0)
        self.assertAlmostEqual(res["probabilities"][0], 0.48 / 0.97)


class KellyTest(unittest.TestCase):
    def test_binary_known_value(self):
        # p = 0.6, price 0.5 -> f* = (0.6 - 0.5) / (1 - 0.5) = 0.2
        r = c.kelly_binary(0.5, 0.6, bankroll=1000)
        self.assertAlmostEqual(r["full_kelly"], 0.2)
        self.assertAlmostEqual(r["stake"], 200)
        self.assertAlmostEqual(r["shares"], 400)

    def test_fractional_and_no_edge(self):
        self.assertAlmostEqual(c.kelly_binary(0.5, 0.6, bankroll=1000, fraction=0.25)["stake"], 50)
        self.assertEqual(c.kelly_binary(0.5, 0.4)["stake"], 0)

    def test_fees_reduce_kelly(self):
        self.assertLess(c.kelly_binary(0.5, 0.6, fee_rate=0.05)["full_kelly"], 0.2)

    def test_multi_reduces_to_binary(self):
        r = c.kelly_multi([0.5, 0.5], [0.6, 0.4])
        self.assertAlmostEqual(r["legs"][0]["full_kelly"], 0.2, places=6)
        self.assertAlmostEqual(r["legs"][1]["full_kelly"], 0.0, places=6)

    def test_multi_known_case(self):
        r = c.kelly_multi([0.40, 0.35, 0.30], [0.5, 0.3, 0.2])
        fr = [leg["full_kelly"] for leg in r["legs"]]
        for got, want in zip(fr, [0.18, 0.02, 0.0]):
            self.assertAlmostEqual(got, want, places=5)

    def test_multi_is_growth_optimal(self):
        probs, prices = [0.5, 0.3, 0.2], [0.40, 0.35, 0.30]
        r = c.kelly_multi(prices, probs)
        f = [leg["full_kelly"] for leg in r["legs"]]
        best = c._multi_growth(f, prices, probs)
        rng = random.Random(7)
        for _ in range(3000):
            g = [rng.random() for _ in prices]
            s = sum(g)
            if s > 1:
                g = [x / s for x in g]
            self.assertLessEqual(c._multi_growth(g, prices, probs), best + 1e-9)

    def test_multi_arbitrage_invests_fully(self):
        prices = [0.45, 0.27, 0.18]
        r = c.kelly_multi(prices, [0.5, 0.3, 0.2])
        fr = [leg["full_kelly"] for leg in r["legs"]]
        self.assertAlmostEqual(sum(fr), 1.0, places=5)
        for got, p in zip(fr, prices):
            self.assertAlmostEqual(got, p / 0.9, places=4)

    def test_fractional_multi(self):
        r = c.kelly_multi([0.5, 0.5], [0.6, 0.4], bankroll=1000, fraction=0.5)
        self.assertAlmostEqual(r["legs"][0]["stake"], 100, places=4)

    def test_multi_validation(self):
        with self.assertRaises(ValueError):
            c.kelly_multi([0.5, 0.4], [0.5, 0.6])
        with self.assertRaises(ValueError):
            c.kelly_multi([0.5, 0.5], [0.5])


class ArbitrageTest(unittest.TestCase):
    def test_binary_gap(self):
        r = c.binary_arbitrage(0.47, 0.50, stake=97)
        self.assertTrue(r["is_arbitrage"])
        self.assertAlmostEqual(r["pair_cost"], 0.97)
        self.assertAlmostEqual(r["pairs"], 100)
        self.assertAlmostEqual(r["net_profit"], 3)

    def test_binary_costs_remove_gap(self):
        self.assertFalse(c.binary_arbitrage(0.49, 0.50, fee_rate=0.05)["is_arbitrage"])
        self.assertFalse(c.binary_arbitrage(0.495, 0.50, slippage=0.01)["is_arbitrage"])
        self.assertFalse(c.binary_arbitrage(0.52, 0.50)["is_arbitrage"])

    def test_binary_sell_side(self):
        r = c.binary_arbitrage(0.50, 0.50, yes_bid=0.52, no_bid=0.51)
        self.assertTrue(r["is_sell_arbitrage"])
        self.assertAlmostEqual(r["effective_sell_proceeds"], 1.03)

    def test_multi_buy_all_yes(self):
        r = c.multi_outcome_arbitrage([0.30, 0.30, 0.35], stake=95)
        self.assertTrue(r["buy_all_yes_arbitrage"])
        self.assertAlmostEqual(r["sum_yes_asks"], 0.95)
        self.assertAlmostEqual(r["buy_all_yes_profit"], 5)

    def test_multi_buy_all_no(self):
        r = c.multi_outcome_arbitrage([0.34, 0.34, 0.34], no_asks=[0.66, 0.66, 0.66])
        self.assertTrue(r["buy_all_no_arbitrage"])
        self.assertAlmostEqual(r["sum_no_asks"], 1.98)
        self.assertAlmostEqual(r["buy_all_no_roi"], 2 / 1.98 - 1)

    def test_multi_sell_all(self):
        r = c.multi_outcome_arbitrage([0.4, 0.4, 0.3], yes_bids=[0.38, 0.36, 0.29])
        self.assertTrue(r["sell_all_yes_arbitrage"])
        self.assertAlmostEqual(r["sum_yes_bids"], 1.03)


class CertaintyTest(unittest.TestCase):
    def test_simple_apr(self):
        r = c.certainty_yield(0.97, 3)
        self.assertAlmostEqual(r["net_return"], 0.03 / 0.97)
        self.assertAlmostEqual(r["simple_apr"], (0.03 / 0.97) * 365 / 3)
        self.assertAlmostEqual(r["compound_apy"], (1 / 0.97) ** (365 / 3) - 1)
        self.assertAlmostEqual(r["break_even_win_rate"], 0.97)

    def test_fees_lower_yield(self):
        self.assertLess(c.certainty_yield(0.97, 3, fee_rate=0.01)["simple_apr"], c.certainty_yield(0.97, 3)["simple_apr"])

    def test_invalid_days(self):
        with self.assertRaises(ValueError):
            c.certainty_yield(0.97, 0)


class EvCalibrationTest(unittest.TestCase):
    def test_expected_value(self):
        r = c.expected_value(0.50, 0.55, shares=100)
        self.assertAlmostEqual(r["ev"], 5)
        self.assertAlmostEqual(r["ev_per_dollar"], 0.1)
        self.assertAlmostEqual(c.break_even_win_rate(0.50), 0.5)
        self.assertAlmostEqual(c.break_even_win_rate(0.50, fee_rate=0.05), 0.5125)

    def test_brier(self):
        self.assertAlmostEqual(c.brier_score([0.8, 0.3, 0.5], [1, 0, 1]), (0.04 + 0.09 + 0.25) / 3)
        self.assertEqual(c.brier_score([1, 0], [1, 0]), 0)

    def test_log_loss(self):
        self.assertAlmostEqual(c.log_loss([0.5, 0.5], [1, 0]), math.log(2))
        self.assertTrue(math.isfinite(c.log_loss([1.0, 0.0], [0, 1])))

    def test_calibration_table(self):
        rows = c.calibration_table([0.05, 0.15, 0.85, 0.95], [0, 0, 1, 1], bins=10)
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["count"], 1)
        self.assertAlmostEqual(rows[8]["observed_frequency"], 1.0)

    def test_validation(self):
        with self.assertRaises(ValueError):
            c.brier_score([0.5], [2])
        with self.assertRaises(ValueError):
            c.brier_score([0.5, 0.2], [1])

    def test_rejects_bool_and_invalid_log_loss_eps(self):
        for bad in (True, False):
            with self.assertRaises(ValueError):
                c.brier_score([bad], [1])
            with self.assertRaises(ValueError):
                c.brier_score([0.5], [bad])
            with self.assertRaises(ValueError):
                c.calibration_table([0.5], [1], bins=bad)
        with self.assertRaises(ValueError):
            c.log_loss([0.5], [1], eps=0.5)
        with self.assertRaises(ValueError):
            c.log_loss([0.5], [1], eps=1.5)


if __name__ == "__main__":
    unittest.main()


class TestCLIStrictArgs(unittest.TestCase):
    def test_rejects_blank_empty_and_non_finite_list_options(self):
        from prediction_market_quant import cli

        cases = [
            ["margin", "--prices", ""],
            ["margin", "--prices", "   "],
            ["margin", "--prices", ","],
            ["margin", "--prices", "0.5,nan"],
            ["margin", "--prices", "0.5,inf"],
            ["margin", "--prices", "0.5,-inf"],
            ["dutch", "--yes-asks", "0.3,0.3,0.35", "--no-asks", ""],
            ["dutch", "--yes-asks", "0.3,0.3,0.35", "--yes-bids", "   "],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code = cli.main(argv)
                self.assertEqual(code, 2)


class TestSolverBounds(unittest.TestCase):
    def test_remove_margin_shin_and_kelly_multi_validate_tol_and_max_iter(self):
        for bad_tol in (0, -1e-6, float("nan"), float("inf"), True, False, ""):
            with self.subTest(fn="shin", tol=bad_tol):
                with self.assertRaises(ValueError):
                    c.remove_margin_shin([0.55, 0.35, 0.25], tol=bad_tol)
            with self.subTest(fn="kelly_multi", tol=bad_tol):
                with self.assertRaises(ValueError):
                    c.kelly_multi([0.4, 0.35, 0.3], [0.5, 0.3, 0.2], tol=bad_tol)
        for bad_iter in (0, -5, 1.5, float("nan"), float("inf"), True, False, "10"):
            with self.subTest(fn="shin", max_iter=bad_iter):
                with self.assertRaises(ValueError):
                    c.remove_margin_shin([0.55, 0.35, 0.25], max_iter=bad_iter)
            with self.subTest(fn="kelly_multi", max_iter=bad_iter):
                with self.assertRaises(ValueError):
                    c.kelly_multi([0.4, 0.35, 0.3], [0.5, 0.3, 0.2], max_iter=bad_iter)


class TestBinaryArbitrageSingleBid(unittest.TestCase):
    def test_rejects_single_bid(self):
        with self.assertRaises(ValueError):
            c.binary_arbitrage(0.47, 0.50, yes_bid=0.46)
        with self.assertRaises(ValueError):
            c.binary_arbitrage(0.47, 0.50, no_bid=0.49)


class TestPass4CoreOverflowAndSequenceParity(unittest.TestCase):
    def test_certainty_yield_overflow_returns_inf_not_crash(self):
        out = c.certainty_yield(0.001, 0.01)
        self.assertTrue(math.isinf(out["compound_apy"]) and out["compound_apy"] > 0)

    def test_cli_json_prints_null_for_unbounded_values(self):
        import contextlib
        import io
        import json
        from prediction_market_quant import cli

        for argv, key in (
            (["certainty", "--price", "0.5", "--days", "0.3", "--json"], "compound_apy"),
            (["arb", "--yes-ask", "0.5", "--no-ask", "0.5", "--yes-bid", "0.01", "--no-bid", "0.4",
              "--slippage", "0.02", "--json"], "effective_sell_proceeds"),
        ):
            with self.subTest(argv=argv):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(argv), 0)
                self.assertIsNone(json.loads(out.getvalue())[key])

    def test_sequence_helpers_reject_strings_and_bytes(self):
        with self.assertRaises(TypeError):
            c.kelly_multi([0.4, 0.6], "10")
        with self.assertRaises(TypeError):
            c.kelly_multi([0.4, 0.6], b"10")
        with self.assertRaises(TypeError):
            c.brier_score([0.2, 0.8], "01")
        with self.assertRaises(TypeError):
            c.log_loss([0.2, 0.8], "01")
        with self.assertRaises(TypeError):
            c.calibration_table([0.2, 0.8], "01")
        with self.assertRaises(TypeError):
            c.implied_probabilities("0")

    def test_kelly_multi_accepts_generator_probabilities(self):
        out = c.kelly_multi([0.4, 0.6], (x for x in (0.5, 0.5)))
        self.assertEqual(len(out["legs"]), 2)

    def test_effective_buy_price_overflow_raises(self):
        with self.assertRaises(ValueError):
            c.effective_buy_price(0.5, fee_rate=1e308, flat_fee_pct=1e308)
        with self.assertRaises(ValueError):
            c.certainty_yield(0.5, 30, fee_rate=1e308, flat_fee_pct=1e308)
        with self.assertRaises(ValueError):
            c.kelly_binary(0.5, 0.8, fee_rate=1e308, flat_fee_pct=1e308)


class TestPass5KellyMultiDustParity(unittest.TestCase):
    def test_dust_threshold_matches_js_1e_7(self):
        # Edge ~1e-8 yields full_kelly ~2e-8, which is below default tol=1e-7 and must be zeroed like JS
        out = c.kelly_multi([0.5, 0.5], [0.50000001, 0.49999999])
        for leg in out["legs"]:
            self.assertEqual(leg["full_kelly"], 0.0)
            self.assertEqual(leg["applied_kelly"], 0.0)
