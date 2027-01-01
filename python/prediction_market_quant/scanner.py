"""Read-only scanner for live Polymarket markets using the public Gamma API.

No API key, wallet or signing is involved. The scanner only reads market data
and reports:

* certainty candidates: outcomes whose best ask is inside a high-price band and
  that resolve within a chosen window, ranked by fee-adjusted annualized yield;
* mispricings: neg-risk events (exactly one outcome wins) where buying every
  YES at the best ask costs less than 1.00, or selling every YES at the best
  bid returns more than 1.00, after taker fees.

Gamma reports ``bestBid`` and ``bestAsk`` for the YES token. The NO ask is
taken as ``1 - bestBid`` and the NO bid as ``1 - bestAsk``, which holds because
YES and NO books are complements. Candidates are indicative: always check the
order book depth and the resolution rules before acting.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import math
import urllib.parse
import urllib.request
from typing import Dict, Iterable, List, Optional

from .core import certainty_yield, effective_buy_price, multi_outcome_arbitrage

GAMMA_EVENTS_URL = "https://gamma-api.polymarket.com/events"
USER_AGENT = "prediction-market-quant/0.1 (+https://github.com/StaRKCrypto/prediction-market-quant)"


def _reject_json_constant(value: str):
    raise ValueError(f"Non-finite JSON constant not allowed: {value}")


def _get_json(url: str, timeout: float = 30.0):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return json.loads(data.decode("utf-8"), parse_constant=_reject_json_constant)


def fetch_events(max_events: int = 500, page_size: int = 100, base_url: str = GAMMA_EVENTS_URL) -> List[dict]:
    """Fetch active, open events ordered by 24h volume."""
    if isinstance(max_events, bool) or not isinstance(max_events, int) or max_events < 0:
        raise ValueError("max_events must be a non-negative integer")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError("page_size must be a positive integer")
    events: List[dict] = []
    offset = 0
    while len(events) < max_events:
        limit = min(page_size, max_events - len(events))
        query = urllib.parse.urlencode({
            "active": "true",
            "closed": "false",
            "limit": limit,
            "offset": offset,
            "order": "volume24hr",
            "ascending": "false",
        })
        page = _get_json(f"{base_url}?{query}")
        if not isinstance(page, list) or not page:
            break
        events.extend(page)
        if len(page) < limit:
            break
        offset += len(page)
    return events[:max_events]


def _json_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value, parse_constant=_reject_json_constant)
            return parsed if isinstance(parsed, list) else []
        except ValueError:
            return []
    return []


def _num(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _parse_time(value) -> Optional[dt.datetime]:
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    if len(s) == 10:
        s += "T00:00:00+00:00"
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t


def fee_params(market: dict) -> Dict[str, float]:
    """Return ``{"fee_rate", "exponent"}`` from a Gamma market's fee schedule."""
    if market.get("feesEnabled") is False:
        return {"fee_rate": 0.0, "exponent": 1.0}
    sched = market.get("feeSchedule") or {}
    rate = _num(sched.get("rate")) if isinstance(sched, dict) else None
    exponent = _num(sched.get("exponent")) if isinstance(sched, dict) else None
    return {
        "fee_rate": rate if rate is not None and rate >= 0.0 else 0.0,
        "exponent": exponent if exponent is not None and exponent >= 0.0 else 1.0,
    }


def _tradable(market: dict) -> bool:
    return bool(market.get("active")) and not market.get("closed") and market.get("acceptingOrders", True) is not False




def yes_quote(market: dict) -> Dict[str, Optional[float]]:
    """YES best bid/ask and the complementary NO ask/bid for a Gamma market."""
    bid = _num(market.get("bestBid"))
    ask = _num(market.get("bestAsk"))
    bid = bid if bid is not None and 0.0 < bid < 1.0 else None
    ask = ask if ask is not None and 0.0 < ask < 1.0 else None
    return {
        "yes_bid": bid,
        "yes_ask": ask,
        "no_ask": (1.0 - bid) if bid is not None else None,
        "no_bid": (1.0 - ask) if ask is not None else None,
    }


def certainty_candidates(
    events: Iterable[dict],
    now: Optional[dt.datetime] = None,
    min_price: float = 0.95,
    max_price: float = 0.99,
    max_days: float = 14.0,
    min_liquidity: float = 1000.0,
    use_fees: bool = True,
) -> List[dict]:
    """Find near-certain outcomes and compute their fee-adjusted annualized yield."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out: List[dict] = []
    for event in events:
        for m in event.get("markets") or []:
            if not _tradable(m):
                continue
            end = _parse_time(m.get("endDate")) or _parse_time(event.get("endDate"))
            if end is None:
                continue
            days = (end - now).total_seconds() / 86400.0
            if days <= 0.0 or days > max_days:
                continue
            raw_liquidity = _num(m.get("liquidity"))
            raw_liquidity_num = _num(m.get("liquidityNum"))
            liquidity = raw_liquidity if raw_liquidity is not None else (raw_liquidity_num if raw_liquidity_num is not None else 0.0)
            if liquidity < min_liquidity:
                continue
            q = yes_quote(m)
            outcomes = _json_list(m.get("outcomes")) or ["Yes", "No"]
            fees = fee_params(m) if use_fees else {"fee_rate": 0.0, "exponent": 1.0}
            for side, ask in (("yes", q["yes_ask"]), ("no", q["no_ask"])):
                if ask is None or not (min_price <= ask <= max_price):
                    continue
                label = outcomes[0] if side == "yes" else outcomes[1] if len(outcomes) > 1 else "No"
                y = certainty_yield(ask, days, fee_rate=fees["fee_rate"], exponent=fees["exponent"])
                out.append({
                    "event": event.get("title"),
                    "question": m.get("question"),
                    "outcome": m.get("groupItemTitle") or None,
                    "side": str(label),
                    "ask": round(ask, 4),
                    "effective_price": round(y["effective_price"], 5),
                    "fee_rate": fees["fee_rate"],
                    "days_to_end": round(days, 3),
                    "end": end.isoformat(),
                    "net_return": y["net_return"],
                    "simple_apr": y["simple_apr"],
                    "break_even_win_rate": y["break_even_win_rate"],
                    "liquidity": liquidity,
                    "url": f"https://polymarket.com/market/{m.get('slug')}" if m.get("slug") else None,
                })
    out.sort(key=lambda r: r["simple_apr"], reverse=True)
    return out


def mispricing_candidates(events: Iterable[dict], use_fees: bool = True, min_outcomes: int = 3) -> List[dict]:
    """Check neg-risk events for buy-all-YES and sell-all-YES gaps after taker fees."""
    if isinstance(min_outcomes, bool) or not isinstance(min_outcomes, int) or min_outcomes < 2:
        raise ValueError("min_outcomes must be an integer >= 2")
    out: List[dict] = []
    for event in events:
        if not event.get("negRisk"):
            continue
        all_markets = event.get("markets") or []
        # Every outcome that can still win must be tradable. Placeholder outcomes (listed
        # but not active) can be activated later, and a paused book (acceptingOrders false)
        # cannot be bought. Skip such events rather than report a gap that is not executable.
        if any(not m.get("closed") and not _tradable(m) for m in all_markets):
            continue
        markets = [m for m in all_markets if _tradable(m)]
        if len(markets) < min_outcomes:
            continue
        quotes = [yes_quote(m) for m in markets]
        if any(q["yes_ask"] is None for q in quotes):
            continue
        asks = [q["yes_ask"] for q in quotes]
        fees = fee_params(markets[0]) if use_fees else {"fee_rate": 0.0, "exponent": 1.0}
        bids = [q["yes_bid"] for q in quotes]
        res = multi_outcome_arbitrage(
            asks,
            fee_rate=fees["fee_rate"],
            exponent=fees["exponent"],
            yes_bids=bids if all(b is not None for b in bids) else None,
        )
        row = {
            "event": event.get("title"),
            "outcomes": len(markets),
            "sum_yes_asks": round(res["sum_yes_asks"], 4),
            "effective_sum_yes_asks": round(res["effective_sum_yes_asks"], 5),
            "buy_all_yes_arbitrage": res["buy_all_yes_arbitrage"],
            "buy_all_yes_roi": res["buy_all_yes_roi"],
            "fee_rate": fees["fee_rate"],
            "url": f"https://polymarket.com/event/{event.get('slug')}" if event.get("slug") else None,
        }
        if "sum_yes_bids" in res:
            row["sum_yes_bids"] = round(res["sum_yes_bids"], 4)
            row["sell_all_yes_arbitrage"] = res["sell_all_yes_arbitrage"]
            row["sell_all_yes_roi"] = res["sell_all_yes_roi"]
        out.append(row)
    out.sort(key=lambda r: r["effective_sum_yes_asks"])
    return out
