import datetime as dt
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from prediction_market_quant import cli, scanner  # noqa: E402

NOW = dt.datetime(2026, 12, 24, 0, 0, tzinfo=dt.timezone.utc)


def market(question, bid, ask, end, **kw):
    m = {
        "question": question, "bestBid": bid, "bestAsk": ask, "endDate": end,
        "active": True, "closed": False, "acceptingOrders": True, "liquidity": "5000",
        "outcomes": '["Yes", "No"]', "slug": question.lower().replace(" ", "-"),
        "feesEnabled": True, "feeSchedule": {"rate": 0.01, "exponent": 1},
    }
    m.update(kw)
    return m


EVENTS = [
    {"title": "Binary", "slug": "binary", "negRisk": False, "markets": [
        market("Near certain yes", 0.965, 0.97, "2026-12-27T00:00:00Z"),
        market("Near certain no", 0.02, 0.025, "2026-12-26T00:00:00Z"),
        market("Coin flip", 0.49, 0.51, "2026-12-26T00:00:00Z"),
        market("Too far out", 0.965, 0.97, "2027-03-01T00:00:00Z"),
        market("Illiquid", 0.965, 0.97, "2026-12-26T00:00:00Z", liquidity="10"),
        market("Already ended", 0.965, 0.97, "2026-12-20T00:00:00Z"),
    ]},
    {"title": "Gap event", "slug": "gap", "negRisk": True, "markets": [
        market("A", 0.29, 0.30, "2026-12-30T00:00:00Z"),
        market("B", 0.29, 0.30, "2026-12-30T00:00:00Z"),
        market("C", 0.33, 0.35, "2026-12-30T00:00:00Z"),
    ]},
    {"title": "Placeholder event", "slug": "ph", "negRisk": True, "markets": [
        market("A", 0.29, 0.30, "2026-12-30T00:00:00Z"),
        market("B", 0.29, 0.30, "2026-12-30T00:00:00Z"),
        market("Person C", 0.0, 0.01, "2026-12-30T00:00:00Z", active=False),
    ]},
    {"title": "Fair event", "slug": "fair", "negRisk": True, "markets": [
        market("A", 0.39, 0.40, "2026-12-30T00:00:00Z"),
        market("B", 0.34, 0.35, "2026-12-30T00:00:00Z"),
        market("C", 0.26, 0.27, "2026-12-30T00:00:00Z"),
        market("Old loser", None, None, "2026-12-30T00:00:00Z", closed=True),
    ]},
    # C can still win, but its book is paused: A, B and D alone do not cover the event.
    {"title": "Paused event", "slug": "paused", "negRisk": True, "markets": [
        market("A", 0.29, 0.30, "2026-12-30T00:00:00Z"),
        market("B", 0.24, 0.25, "2026-12-30T00:00:00Z"),
        market("C", 0.29, 0.30, "2026-12-30T00:00:00Z", acceptingOrders=False),
        market("D", 0.14, 0.15, "2026-12-30T00:00:00Z"),
    ]},
]


class ScannerTest(unittest.TestCase):
    def test_paused_outcome_is_not_reported_as_a_gap(self):
        titles = [r["event"] for r in scanner.mispricing_candidates(EVENTS)]
        self.assertNotIn("Paused event", titles)
        self.assertIn("Fair event", titles)  # a closed outcome can no longer win

    def test_certainty_filters(self):
        rows = scanner.certainty_candidates(EVENTS, now=NOW)
        names = sorted((r["question"], r["side"]) for r in rows)
        self.assertEqual(names, [("Near certain no", "No"), ("Near certain yes", "Yes")])

    def test_certainty_values(self):
        row = next(r for r in scanner.certainty_candidates(EVENTS, now=NOW) if r["side"] == "Yes")
        self.assertEqual(row["ask"], 0.97)
        self.assertAlmostEqual(row["days_to_end"], 3.0)
        # fee per share = 0.01 * 0.97 * 0.03
        eff = 0.97 + 0.01 * 0.97 * 0.03
        self.assertAlmostEqual(row["effective_price"], eff, places=5)
        self.assertAlmostEqual(row["simple_apr"], (1 - eff) / eff * 365 / 3)
        no_fee = next(r for r in scanner.certainty_candidates(EVENTS, now=NOW, use_fees=False) if r["side"] == "Yes")
        self.assertGreater(no_fee["simple_apr"], row["simple_apr"])

    def test_no_side_uses_complement_of_yes_bid(self):
        row = next(r for r in scanner.certainty_candidates(EVENTS, now=NOW) if r["side"] == "No")
        self.assertAlmostEqual(row["ask"], 0.98)

    def test_mispricing(self):
        rows = scanner.mispricing_candidates(EVENTS)
        titles = [r["event"] for r in rows]
        self.assertIn("Gap event", titles)
        self.assertIn("Fair event", titles)
        self.assertNotIn("Placeholder event", titles)
        gap = next(r for r in rows if r["event"] == "Gap event")
        self.assertAlmostEqual(gap["sum_yes_asks"], 0.95)
        self.assertTrue(gap["buy_all_yes_arbitrage"])
        fair = next(r for r in rows if r["event"] == "Fair event")
        self.assertEqual(fair["outcomes"], 3)  # closed market excluded
        self.assertFalse(fair["buy_all_yes_arbitrage"])
        self.assertEqual(rows[0]["event"], "Gap event")

    def test_fee_params(self):
        self.assertEqual(scanner.fee_params({"feesEnabled": False, "feeSchedule": {"rate": 0.05}}), {"fee_rate": 0.0, "exponent": 1.0})
        self.assertEqual(scanner.fee_params({"feeSchedule": None}), {"fee_rate": 0.0, "exponent": 1.0})
        self.assertEqual(scanner.fee_params({"feesEnabled": True, "feeSchedule": {"rate": 0.05, "exponent": 1}})["fee_rate"], 0.05)

    def test_num_rejects_bool_and_nonfinite(self):
        for bad in (True, False, "NaN", "Infinity", "-Infinity", float("nan"), float("inf")):
            self.assertIsNone(scanner._num(bad))
        self.assertEqual(scanner.fee_params({"feesEnabled": True, "feeSchedule": {"rate": "NaN", "exponent": "Infinity"}}),
                         {"fee_rate": 0.0, "exponent": 1.0})
        ev = [{"title": "NaN liq", "slug": "nan-liq", "negRisk": False, "markets": [
            market("NaN liquidity", 0.965, 0.97, "2026-12-27T00:00:00Z", liquidity="NaN"),
        ]}]
        self.assertEqual(scanner.certainty_candidates(ev, now=NOW), [])


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(list(args))
        return code, buf.getvalue()

    def test_kelly_json(self):
        code, out = self.run_cli("kelly", "--price", "0.5", "--prob", "0.6", "--bankroll", "1000", "--json")
        self.assertEqual(code, 0)
        self.assertAlmostEqual(json.loads(out)["stake"], 200)

    def test_other_commands(self):
        for args in (
            ["kelly-multi", "--prices", "0.40,0.35,0.30", "--probs", "0.5,0.3,0.2"],
            ["margin", "--prices", "0.5,0.3,0.25"],
            ["arb", "--yes-ask", "0.47", "--no-ask", "0.50"],
            ["dutch", "--yes-asks", "0.3,0.3,0.35"],
            ["certainty", "--price", "0.97", "--days", "3"],
            ["ev", "--price", "0.5", "--prob", "0.55"],
            ["score", "--predictions", "0.8,0.3", "--outcomes", "1,0"],
        ):
            code, out = self.run_cli(*args, "--json")
            self.assertEqual(code, 0, args)
            json.loads(out)

    def test_bad_input_exit_code(self):
        err = io.StringIO()
        old = sys.stderr
        sys.stderr = err
        try:
            code = cli.main(["kelly", "--price", "1.5", "--prob", "0.6"])
        finally:
            sys.stderr = old
        self.assertEqual(code, 2)
        self.assertIn("error", err.getvalue())


if __name__ == "__main__":
    unittest.main()


class TestScannerDefensiveBounds(unittest.TestCase):
    def test_fee_params_rejects_negative_rate_and_exponent(self):
        from prediction_market_quant import scanner as mod

        self.assertEqual(
            mod.fee_params({"feeSchedule": {"rate": -0.02, "exponent": -1}}),
            {"fee_rate": 0.0, "exponent": 1.0},
        )
        self.assertEqual(
            mod.fee_params({"feeSchedule": {"rate": "0.02", "exponent": "2"}}),
            {"fee_rate": 0.02, "exponent": 2.0},
        )

    def test_fetch_events_rejects_invalid_limits(self):
        from prediction_market_quant import scanner as mod

        for bad_max in (-1, True, False, 1.5):
            with self.subTest(max_events=bad_max):
                with self.assertRaises(ValueError):
                    mod.fetch_events(max_events=bad_max)
        for bad_page in (0, -10, True, False, 2.5):
            with self.subTest(page_size=bad_page):
                with self.assertRaises(ValueError):
                    mod.fetch_events(max_events=10, page_size=bad_page)


class TestScannerExplicitZeroLiquidity(unittest.TestCase):
    def test_explicit_zero_liquidity_does_not_fall_back_to_liquidity_num(self):
        event = {
            "title": "Zero liquidity event",
            "markets": [{
                "question": "Explicit zero liq",
                "active": True,
                "closed": False,
                "endDate": "2026-12-27T00:00:00Z",
                "liquidity": "0",
                "liquidityNum": 5000,
                "bestBid": 0.02,
                "bestAsk": 0.97,
                "outcomes": '["Yes","No"]',
            }],
        }
        self.assertEqual(scanner.certainty_candidates([event], now=NOW, min_liquidity=100.0), [])


class TestPass3ScannerAndScanCliBounds(unittest.TestCase):
    def test_parse_time_and_json_list_edge_cases(self):
        self.assertEqual(
            scanner._parse_time("2026-12-27T00:00:00z"),
            dt.datetime(2026, 12, 27, 0, 0, tzinfo=dt.timezone.utc),
        )
        self.assertIsNone(scanner._parse_time("   "))
        self.assertIsNone(scanner._parse_time("2026Z-12-27T00:00:00Z"))
        self.assertIsNone(scanner._parse_time("2026-02-31"))
        self.assertEqual(scanner._json_list("   "), [])
        self.assertEqual(scanner._json_list('{"a": 1}'), [])
        self.assertEqual(scanner._json_list("not-json"), [])
        self.assertEqual(scanner._json_list('["Yes", "No"]'), ["Yes", "No"])

    def test_scan_cli_rejects_invalid_bounds(self):
        cases = [
            ["scan", "--events", "-1"],
            ["scan", "--min-price", "-0.1"],
            ["scan", "--max-price", "1.1"],
            ["scan", "--min-price", "0.99", "--max-price", "0.95"],
            ["scan", "--min-price", "nan"],
            ["scan", "--max-days", "0"],
            ["scan", "--max-days", "-2"],
            ["scan", "--max-days", "inf"],
            ["scan", "--min-liquidity", "-10"],
            ["scan", "--min-liquidity", "nan"],
            ["scan", "--top", "-1"],
        ]
        for args in cases:
            with self.subTest(args=args):
                err = io.StringIO()
                old = sys.stderr
                sys.stderr = err
                try:
                    code = cli.main(args)
                finally:
                    sys.stderr = old
                self.assertEqual(code, 2, f"expected exit 2 for {args}, got {code}")
                self.assertIn("error:", err.getvalue())


class TestPass5MispricingMinOutcomesValidation(unittest.TestCase):
    def test_rejects_invalid_min_outcomes(self):
        for bad in (0, 1, -2, 2.5, True, False, "3"):
            with self.subTest(min_outcomes=bad):
                with self.assertRaises(ValueError):
                    scanner.mispricing_candidates([], min_outcomes=bad)
