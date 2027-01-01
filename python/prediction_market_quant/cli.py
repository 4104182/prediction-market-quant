"""Command-line interface for prediction-market-quant."""
from __future__ import annotations

import argparse
import json
import math
import sys
from typing import List, Optional

from . import core


def _floats(text: str) -> List[float]:
    parts = text.replace(",", " ").split()
    if not parts:
        raise ValueError("expected at least one finite number")
    values: List[float] = []
    for part in parts:
        val = float(part)
        if not math.isfinite(val):
            raise ValueError(f"expected finite number, got {part!r}")
        values.append(val)
    return values


def _json_ready(obj):
    """JSON has no infinity: print null for unbounded values, as the JavaScript CLI does."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_ready(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_ready(v) for v in obj]
    return obj


def _print(obj, as_json: bool) -> None:
    if as_json:
        print(json.dumps(_json_ready(obj), indent=2, default=str, allow_nan=False))
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, float):
                print(f"{k:28s} {v:.6g}")
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                print(f"{k}:")
                for i, row in enumerate(v):
                    print("  " + "  ".join(f"{kk}={vv:.6g}" if isinstance(vv, float) else f"{kk}={vv}" for kk, vv in row.items()))
            elif isinstance(v, list):
                print(f"{k:28s} " + ", ".join(f"{x:.6g}" if isinstance(x, float) else str(x) for x in v))
            else:
                print(f"{k:28s} {v}")
    else:
        print(obj)


def _fee_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--fee-rate", type=float, default=0.0, help="Polymarket-style taker fee rate, e.g. 0.05 (default 0)")
    p.add_argument("--exponent", type=float, default=1.0, help="fee exponent (default 1)")
    p.add_argument("--slippage", type=float, default=0.0, help="price slippage per share, e.g. 0.005 (default 0)")
    p.add_argument("--flat-fee-pct", type=float, default=0.0, help="flat fee as percent of cost (default 0)")
    p.add_argument("--json", action="store_true", help="print JSON")


def _fees(a) -> dict:
    return {"fee_rate": a.fee_rate, "exponent": a.exponent, "slippage": a.slippage, "flat_fee_pct": a.flat_fee_pct}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pmq",
        description="Prediction market math: Kelly sizing, margin removal, arbitrage checks, certainty yield, EV and calibration.",
    )
    parser.add_argument("--version", action="version", version=f"prediction-market-quant {core.__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("kelly", help="Kelly stake for one side of a binary market")
    p.add_argument("--price", type=float, required=True, help="price of the side you buy, 0-1")
    p.add_argument("--prob", type=float, required=True, help="your probability that side wins, 0-1")
    p.add_argument("--bankroll", type=float, default=1.0)
    p.add_argument("--fraction", type=float, default=1.0, help="Kelly multiplier, e.g. 0.25 for quarter Kelly")
    _fee_args(p)

    p = sub.add_parser("kelly-multi", help="Kelly portfolio across mutually exclusive outcomes")
    p.add_argument("--prices", required=True, help="YES prices, comma separated, e.g. 0.40,0.35,0.30")
    p.add_argument("--probs", required=True, help="your probabilities, comma separated, summing to 1")
    p.add_argument("--bankroll", type=float, default=1.0)
    p.add_argument("--fraction", type=float, default=1.0)
    _fee_args(p)

    p = sub.add_parser("margin", help="implied probabilities, overround and margin removal")
    p.add_argument("--prices", required=True, help="outcome prices, comma separated")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("arb", help="binary YES/NO arbitrage check")
    p.add_argument("--yes-ask", type=float, required=True)
    p.add_argument("--no-ask", type=float, required=True)
    p.add_argument("--yes-bid", type=float)
    p.add_argument("--no-bid", type=float)
    p.add_argument("--stake", type=float, default=1.0)
    _fee_args(p)

    p = sub.add_parser("dutch", help="multi-outcome (dutch book) arbitrage check")
    p.add_argument("--yes-asks", required=True, help="YES asks, comma separated")
    p.add_argument("--no-asks", help="NO asks, comma separated")
    p.add_argument("--yes-bids", help="YES bids, comma separated")
    p.add_argument("--stake", type=float, default=1.0)
    _fee_args(p)

    p = sub.add_parser("certainty", help="annualized yield of holding a near-certain outcome to resolution")
    p.add_argument("--price", type=float, required=True, help="entry ask price")
    p.add_argument("--days", type=float, required=True, help="days until resolution")
    _fee_args(p)

    p = sub.add_parser("ev", help="expected value and break-even win rate")
    p.add_argument("--price", type=float, required=True)
    p.add_argument("--prob", type=float, required=True)
    p.add_argument("--shares", type=float, default=1.0)
    _fee_args(p)

    p = sub.add_parser("score", help="Brier score and log loss of forecasts")
    p.add_argument("--predictions", required=True, help="forecast probabilities, comma separated")
    p.add_argument("--outcomes", required=True, help="resolved outcomes 0/1, comma separated")
    p.add_argument("--bins", type=int, default=10)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("scan", help="read-only scan of live Polymarket markets (public Gamma API, no key)")
    p.add_argument("--mode", choices=["certainty", "mispricing", "both"], default="both")
    p.add_argument("--events", type=int, default=500, help="number of events to fetch, by 24h volume (default 500)")
    p.add_argument("--min-price", type=float, default=0.95)
    p.add_argument("--max-price", type=float, default=0.99)
    p.add_argument("--max-days", type=float, default=14.0)
    p.add_argument("--min-liquidity", type=float, default=1000.0)
    p.add_argument("--no-fees", action="store_true", help="ignore taker fees")
    p.add_argument("--top", type=int, default=15, help="rows to show per table (default 15)")
    p.add_argument("--json", action="store_true")
    return parser


def _pct(x: Optional[float], digits: int = 1) -> str:
    return "-" if x is None else f"{100 * x:.{digits}f}%"


def _scan(a) -> int:
    from . import scanner

    if isinstance(a.events, bool) or not isinstance(a.events, int) or a.events < 0:
        raise ValueError("--events must be a non-negative integer")
    if not math.isfinite(a.min_price) or not (0.0 <= a.min_price <= 1.0):
        raise ValueError("--min-price must be finite and in [0, 1]")
    if not math.isfinite(a.max_price) or not (0.0 <= a.max_price <= 1.0):
        raise ValueError("--max-price must be finite and in [0, 1]")
    if a.min_price > a.max_price:
        raise ValueError("--min-price must be <= --max-price")
    if not math.isfinite(a.max_days) or a.max_days <= 0.0:
        raise ValueError("--max-days must be finite and > 0")
    if not math.isfinite(a.min_liquidity) or a.min_liquidity < 0.0:
        raise ValueError("--min-liquidity must be finite and >= 0")
    if isinstance(a.top, bool) or not isinstance(a.top, int) or a.top < 0:
        raise ValueError("--top must be a non-negative integer")
    events = scanner.fetch_events(a.events)
    result = {"events_fetched": len(events)}
    if a.mode in ("certainty", "both"):
        result["certainty"] = scanner.certainty_candidates(
            events, min_price=a.min_price, max_price=a.max_price, max_days=a.max_days,
            min_liquidity=a.min_liquidity, use_fees=not a.no_fees,
        )
    if a.mode in ("mispricing", "both"):
        result["mispricing"] = scanner.mispricing_candidates(events, use_fees=not a.no_fees)
    if a.json:
        print(json.dumps(_json_ready(result), indent=2, allow_nan=False))
        return 0
    print(f"Fetched {len(events)} active Polymarket events (read-only, public Gamma API).")
    if "certainty" in result:
        rows = result["certainty"]
        print(f"\nCertainty candidates: ask {a.min_price}-{a.max_price}, ending within {a.max_days:g} days, "
              f"{'taker fees included' if not a.no_fees else 'fees ignored'} ({len(rows)} found)")
        print(f"{'side':<14}{'ask':>7}{'eff':>8}{'days':>7}{'net':>8}{'APR':>9}  market")
        for r in rows[: a.top]:
            name = r["question"] or ""
            if r.get("outcome"):
                name = f"{name} [{r['outcome']}]"
            print(f"{r['side'][:13]:<14}{r['ask']:>7.3f}{r['effective_price']:>8.4f}{r['days_to_end']:>7.2f}"
                  f"{_pct(r['net_return'], 2):>8}{_pct(r['simple_apr'], 0):>9}  {name[:70]}")
    if "mispricing" in result:
        rows = result["mispricing"]
        flagged = [r for r in rows if r["buy_all_yes_arbitrage"] or r.get("sell_all_yes_arbitrage")]
        print(f"\nNeg-risk events checked for dutch-book gaps: {len(rows)}; flagged after fees: {len(flagged)}")
        print(f"{'n':>3}{'sum ask':>9}{'eff ask':>9}{'sum bid':>9}  {'buy':<5}{'sell':<5} event")
        for r in rows[: a.top]:
            sb = f"{r['sum_yes_bids']:.3f}" if "sum_yes_bids" in r else "-"
            print(f"{r['outcomes']:>3}{r['sum_yes_asks']:>9.3f}{r['effective_sum_yes_asks']:>9.4f}{sb:>9}  "
                  f"{('YES' if r['buy_all_yes_arbitrage'] else '-'):<5}"
                  f"{('YES' if r.get('sell_all_yes_arbitrage') else '-'):<5} {(r['event'] or '')[:60]}")
    print("\nIndicative only: top-of-book prices, no depth check. Review resolution rules before acting.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.command == "kelly":
            _print(core.kelly_binary(a.price, a.prob, a.bankroll, a.fraction, **_fees(a)), a.json)
        elif a.command == "kelly-multi":
            _print(core.kelly_multi(_floats(a.prices), _floats(a.probs), a.bankroll, a.fraction, **_fees(a)), a.json)
        elif a.command == "margin":
            prices = _floats(a.prices)
            shin = core.remove_margin_shin(prices)
            _print({
                "implied": core.implied_probabilities(prices),
                "overround": core.overround(prices),
                "proportional": core.remove_margin_proportional(prices),
                "shin": shin["probabilities"],
                "shin_z": shin["z"],
            }, a.json)
        elif a.command == "arb":
            _print(core.binary_arbitrage(a.yes_ask, a.no_ask, a.stake, yes_bid=a.yes_bid, no_bid=a.no_bid, **_fees(a)), a.json)
        elif a.command == "dutch":
            _print(core.multi_outcome_arbitrage(
                _floats(a.yes_asks), a.stake,
                no_asks=_floats(a.no_asks) if a.no_asks is not None else None,
                yes_bids=_floats(a.yes_bids) if a.yes_bids is not None else None,
                **_fees(a)), a.json)
        elif a.command == "certainty":
            _print(core.certainty_yield(a.price, a.days, **_fees(a)), a.json)
        elif a.command == "ev":
            out = core.expected_value(a.price, a.prob, a.shares, **_fees(a))
            out["break_even_win_rate"] = core.break_even_win_rate(a.price, **_fees(a))
            _print(out, a.json)
        elif a.command == "score":
            preds, outs = _floats(a.predictions), _floats(a.outcomes)
            _print({
                "count": len(preds),
                "brier_score": core.brier_score(preds, outs),
                "log_loss": core.log_loss(preds, outs),
                "calibration": core.calibration_table(preds, outs, a.bins),
            }, a.json)
        elif a.command == "scan":
            return _scan(a)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"network error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
