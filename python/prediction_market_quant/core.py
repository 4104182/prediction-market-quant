"""prediction-market-quant: zero-dependency math for prediction markets.

Prices are share prices in dollars, strictly between 0 and 1. On Polymarket,
Kalshi and similar venues a share pays 1.00 if its outcome wins, so a price is
also the market-implied probability before fees and margin.

Only the Python standard library is used.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

__version__ = "0.1.0"

__all__ = [
    "polymarket_taker_fee",
    "effective_buy_price",
    "implied_probabilities",
    "overround",
    "remove_margin_proportional",
    "remove_margin_shin",
    "kelly_binary",
    "kelly_multi",
    "binary_arbitrage",
    "multi_outcome_arbitrage",
    "certainty_yield",
    "expected_value",
    "break_even_win_rate",
    "brier_score",
    "log_loss",
    "calibration_table",
]


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _finite(x) -> bool:
    if isinstance(x, bool):
        return False
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _price(x, name: str = "price") -> float:
    if not _finite(x) or not (0.0 < float(x) < 1.0):
        raise ValueError(f"{name} must be a number strictly between 0 and 1, got {x!r}")
    return float(x)


def _prob(x, name: str = "probability") -> float:
    if not _finite(x) or not (0.0 <= float(x) <= 1.0):
        raise ValueError(f"{name} must be a number between 0 and 1, got {x!r}")
    return float(x)


def _nonneg(x, name: str) -> float:
    if not _finite(x) or float(x) < 0.0:
        raise ValueError(f"{name} must be a non-negative number, got {x!r}")
    return float(x)


def _positive(x, name: str) -> float:
    if not _finite(x) or float(x) <= 0.0:
        raise ValueError(f"{name} must be a positive number, got {x!r}")
    return float(x)


def _price_list(xs: Sequence[float], name: str = "prices", min_len: int = 2) -> List[float]:
    if isinstance(xs, (str, bytes)):
        raise TypeError(f"{name} must be a sequence of numbers, not {type(xs).__name__}")
    xs = list(xs)
    if len(xs) < min_len:
        raise ValueError(f"{name} must contain at least {min_len} prices")
    return [_price(x, f"{name}[{i}]") for i, x in enumerate(xs)]


# ---------------------------------------------------------------------------
# Fees
# ---------------------------------------------------------------------------

def polymarket_taker_fee(shares: float, price: float, fee_rate: float, exponent: float = 1.0) -> float:
    """Taker fee in dollars for trading ``shares`` at ``price``.

    Polymarket documents ``fee = C * feeRate * p * (1 - p)``. Markets publish a
    ``feeSchedule`` with ``rate`` and ``exponent``; the generalized form used here
    is ``fee = C * feeRate * (p * (1 - p)) ** exponent``, which equals the
    documented formula when ``exponent`` is 1 (the value on current markets).
    Makers pay no fee.
    """
    shares = _nonneg(shares, "shares")
    price = _price(price)
    fee_rate = _nonneg(fee_rate, "fee_rate")
    exponent = _nonneg(exponent, "exponent")
    return shares * fee_rate * (price * (1.0 - price)) ** exponent


def effective_buy_price(
    price: float,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
) -> float:
    """All-in cost per share of a taker buy.

    ``price + slippage`` is the fill price. The Polymarket-style taker fee per
    share ``fee_rate * (p * (1 - p)) ** exponent`` is added, then a flat fee of
    ``flat_fee_pct`` percent of the fill-plus-fee amount.
    """
    price = _price(price)
    slippage = _nonneg(slippage, "slippage")
    fill = price + slippage
    if fill >= 1.0:
        raise ValueError("price + slippage must be below 1")
    fee_rate = _nonneg(fee_rate, "fee_rate")
    exponent = _nonneg(exponent, "exponent")
    flat_fee_pct = _nonneg(flat_fee_pct, "flat_fee_pct")
    fee = fee_rate * (fill * (1.0 - fill)) ** exponent
    out = (fill + fee) * (1.0 + flat_fee_pct / 100.0)
    if not math.isfinite(out):
        raise ValueError("effective buy price overflowed to a non-finite value")
    return out


def _sell_proceeds(bid: float, fee_rate: float, exponent: float, slippage: float, flat_fee_pct: float) -> float:
    fill = bid - _nonneg(slippage, "slippage")
    if fill <= 0.0:
        return float("-inf")
    fee = _nonneg(fee_rate, "fee_rate") * (fill * (1.0 - fill)) ** _nonneg(exponent, "exponent")
    return (fill - fee) * (1.0 - _nonneg(flat_fee_pct, "flat_fee_pct") / 100.0)


# ---------------------------------------------------------------------------
# Implied probability, overround, margin removal
# ---------------------------------------------------------------------------

def implied_probabilities(prices: Sequence[float]) -> List[float]:
    """Raw implied probabilities. For 1.00-payout contracts the share price is the implied probability."""
    return _price_list(prices, min_len=1)


def overround(prices: Sequence[float]) -> float:
    """Booksum minus 1: ``sum(prices) - 1``. Positive means margin, negative means a buy-all gap."""
    return sum(_price_list(prices, min_len=1)) - 1.0


def remove_margin_proportional(prices: Sequence[float]) -> List[float]:
    """Normalize prices so they sum to 1: ``p_i = price_i / sum(prices)``."""
    ps = _price_list(prices, min_len=1)
    s = sum(ps)
    return [p / s for p in ps]


def _shin_probs(pis: List[float], beta: float, z: float) -> List[float]:
    if z <= 0.0:
        return [pi / math.sqrt(beta) for pi in pis]
    return [
        (math.sqrt(z * z + 4.0 * (1.0 - z) * pi * pi / beta) - z) / (2.0 * (1.0 - z))
        for pi in pis
    ]


def remove_margin_shin(prices: Sequence[float], tol: float = 1e-12, max_iter: int = 200) -> Dict[str, object]:
    """Shin (1993) margin removal for mutually exclusive, exhaustive outcomes.

    Returns ``{"probabilities": [...], "z": z, "iterations": n}`` where ``z`` is
    the estimated share of insider volume. With two outcomes the closed form of
    Strumbelj (2014) is used. With more outcomes ``z`` is found by bisection on
    ``sum(p_i(z)) = 1``. If the prices sum to 1 or less there is no margin to
    remove and the result equals proportional normalization with ``z = 0``.

    ``p_i = (sqrt(z^2 + 4 (1 - z) pi_i^2 / B) - z) / (2 (1 - z))`` with ``B = sum(pi)``.
    """
    tol = _positive(tol, "tol")
    if isinstance(max_iter, bool) or not isinstance(max_iter, int) or max_iter < 1:
        raise ValueError("max_iter must be a positive integer")
    pis = _price_list(prices)
    beta = sum(pis)
    n = len(pis)
    if beta <= 1.0:
        return {"probabilities": [p / beta for p in pis], "z": 0.0, "iterations": 0}

    if n == 2:
        diff = pis[0] - pis[1]
        if abs(diff) < 1e-15:
            z = 0.0
        else:
            z = ((beta - 1.0) * (diff * diff - beta)) / (beta * (diff * diff - 1.0))
        z = min(max(z, 0.0), 1.0 - 1e-12)
        ps = _shin_probs(pis, beta, z)
        s = sum(ps)
        return {"probabilities": [p / s for p in ps], "z": z, "iterations": 0}

    lo, hi = 0.0, 1.0 - 1e-12
    it = 0
    for it in range(1, max_iter + 1):
        mid = 0.5 * (lo + hi)
        s = sum(_shin_probs(pis, beta, mid))
        if s > 1.0:
            lo = mid
        else:
            hi = mid
        if hi - lo < tol:
            break
    z = 0.5 * (lo + hi)
    ps = _shin_probs(pis, beta, z)
    s = sum(ps)
    return {"probabilities": [p / s for p in ps], "z": z, "iterations": it}


# ---------------------------------------------------------------------------
# Kelly sizing
# ---------------------------------------------------------------------------

def _binary_growth(f: float, p: float, c: float) -> float:
    if f <= 0.0:
        return 0.0
    win = 1.0 + f * (1.0 - c) / c
    lose = 1.0 - f
    g = p * math.log(win)
    if lose > 0.0:
        g += (1.0 - p) * math.log(lose)
    elif 1.0 - p > 0.0:
        return float("-inf")
    return g


def kelly_binary(
    price: float,
    probability: float,
    bankroll: float = 1.0,
    fraction: float = 1.0,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
) -> Dict[str, float]:
    """Full and fractional Kelly stake for buying one side of a binary market.

    ``price`` is the price of the side you buy (YES or NO) and ``probability`` is
    your estimate that this side wins. With all-in cost ``c`` per share,
    ``f* = (p - c) / (1 - c)``. The applied fraction is
    ``min(1, fraction * max(0, f*))``. ``fraction=0.25`` is quarter Kelly.
    """
    c = effective_buy_price(price, fee_rate, exponent, slippage, flat_fee_pct)
    p = _prob(probability)
    bankroll = _positive(bankroll, "bankroll")
    fraction = _nonneg(fraction, "fraction")
    full = (p - c) / (1.0 - c) if c < 1.0 else -1.0
    applied = min(1.0, fraction * full) if full > 0.0 else 0.0
    stake = bankroll * applied
    shares = stake / c
    return {
        "effective_price": c,
        "edge": p - c,
        "ev_per_dollar": p / c - 1.0,
        "net_odds": (1.0 - c) / c,
        "full_kelly": max(0.0, full),
        "applied_kelly": applied,
        "stake": stake,
        "shares": shares,
        "profit_if_win": shares * (1.0 - c),
        "expected_profit": shares * (p - c),
        "growth_rate": _binary_growth(applied, p, c),
    }


def _multi_wealth(f: List[float], costs: List[float], j: int) -> float:
    return 1.0 - sum(f) + f[j] / costs[j]


def _multi_growth(f: List[float], costs: List[float], probs: List[float]) -> float:
    g = 0.0
    for j, p in enumerate(probs):
        if p <= 0.0:
            continue
        w = _multi_wealth(f, costs, j)
        if w <= 0.0:
            return float("-inf")
        g += p * math.log(w)
    return g


def kelly_multi(
    prices: Sequence[float],
    probabilities: Sequence[float],
    bankroll: float = 1.0,
    fraction: float = 1.0,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
    tol: float = 1e-7,
    max_iter: int = 300,
) -> Dict[str, object]:
    """Kelly portfolio for a mutually exclusive, exhaustive multi-outcome market.

    You may buy YES shares of any outcome. Spending fraction ``f_i`` of the
    bankroll on outcome ``i`` at all-in cost ``c_i`` gives wealth
    ``W_j = 1 - sum(f) + f_j / c_j`` if outcome ``j`` wins. The Kelly portfolio
    maximizes ``sum_j p_j * log(W_j)`` subject to ``f_i >= 0``. The solver
    maximizes expected log wealth by coordinate search. ``fraction`` scales the
    resulting stakes (fractional Kelly).
    """
    prices = _price_list(prices)
    if isinstance(probabilities, (str, bytes)):
        raise TypeError(f"probabilities must be a sequence of numbers, not {type(probabilities).__name__}")
    probabilities = list(probabilities)
    if len(probabilities) != len(prices):
        raise ValueError("probabilities must have the same length as prices")
    probs = [_prob(p, f"probabilities[{i}]") for i, p in enumerate(probabilities)]
    if abs(sum(probs) - 1.0) > 1e-6:
        raise ValueError("probabilities must sum to 1 for mutually exclusive outcomes")
    bankroll = _positive(bankroll, "bankroll")
    fraction = _nonneg(fraction, "fraction")
    costs = [effective_buy_price(x, fee_rate, exponent, slippage, flat_fee_pct) for x in prices]

    tol = _positive(tol, "tol")
    if isinstance(max_iter, bool) or not isinstance(max_iter, int) or max_iter < 1:
        raise ValueError("max_iter must be a positive integer")
    f, sweeps, converged = _kelly_multi_solve(costs, probs, tol, max_iter)
    f = [x if x > 1e-7 else 0.0 for x in f]
    full_growth = _multi_growth(f, costs, probs)
    scale = fraction
    if sum(f) * scale > 1.0:
        scale = 1.0 / sum(f)
    scaled = [scale * x for x in f]
    legs = []
    for i in range(len(costs)):
        stake = bankroll * scaled[i]
        legs.append({
            "price": prices[i],
            "effective_price": costs[i],
            "probability": probs[i],
            "full_kelly": f[i],
            "applied_kelly": scaled[i],
            "stake": stake,
            "shares": stake / costs[i],
        })
    return {
        "legs": legs,
        "total_stake": bankroll * sum(scaled),
        "cash_reserved": bankroll * (1.0 - sum(scaled)),
        "full_growth_rate": full_growth,
        "growth_rate": _multi_growth(scaled, costs, probs),
        "iterations": sweeps,
        "converged": converged,
    }


_GOLDEN = (math.sqrt(5.0) - 1.0) / 2.0


def _golden_max(fun, lo: float, hi: float, iters: int = 100) -> float:
    """Maximize a unimodal function on [lo, hi] by golden-section search."""
    if hi <= lo:
        return lo
    a, b = lo, hi
    x1 = b - _GOLDEN * (b - a)
    x2 = a + _GOLDEN * (b - a)
    f1, f2 = fun(x1), fun(x2)
    for _ in range(iters):
        if f1 < f2:
            a, x1, f1 = x1, x2, f2
            x2 = a + _GOLDEN * (b - a)
            f2 = fun(x2)
        else:
            b, x2, f2 = x2, x1, f1
            x1 = b - _GOLDEN * (b - a)
            f1 = fun(x1)
    best = 0.5 * (a + b)
    # The maximum can sit on a boundary, which the interior search cannot reach exactly.
    return max(((fun(lo), lo), (fun(best), best), (fun(hi), hi)))[1]


def _kelly_multi_solve(costs: List[float], probs: List[float], tol: float, max_sweeps: int):
    """Maximize expected log wealth by coordinate search plus pairwise stake transfers.

    Each sweep first re-optimizes every leg on its own (which can move cash in or
    out), then re-splits the combined stake of every pair of legs. The pairwise
    step lets the search move along the fully-invested boundary sum(f) = 1, where
    single-leg moves cannot increase any leg.
    """
    n = len(costs)
    f = [0.0] * n
    sweeps = 0
    converged = False
    for sweeps in range(1, max_sweeps + 1):
        before = list(f)
        for i in range(n):
            hi = max(0.0, 1.0 - (sum(f) - f[i]))

            def obj_i(v, i=i):
                ff = list(f)
                ff[i] = v
                return _multi_growth(ff, costs, probs)

            f[i] = _golden_max(obj_i, 0.0, hi)
        for i in range(n):
            for j in range(i + 1, n):
                total = f[i] + f[j]
                if total <= 0.0:
                    continue

                def obj_ij(v, i=i, j=j, total=total):
                    ff = list(f)
                    ff[i] = v
                    ff[j] = total - v
                    return _multi_growth(ff, costs, probs)

                v = _golden_max(obj_ij, 0.0, total)
                f[i], f[j] = v, total - v
        if max(abs(a - b) for a, b in zip(f, before)) < tol:
            converged = True
            break
    return f, sweeps, converged


# ---------------------------------------------------------------------------
# Arbitrage / mispricing
# ---------------------------------------------------------------------------

def binary_arbitrage(
    yes_ask: float,
    no_ask: float,
    stake: float = 1.0,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
    yes_bid: Optional[float] = None,
    no_bid: Optional[float] = None,
) -> Dict[str, object]:
    """Check a binary market for a YES/NO pricing gap.

    Buy side: buying one YES and one NO costs ``yes_ask + no_ask`` plus fees and
    slippage and pays exactly 1.00, so it is an arbitrage when the all-in pair
    cost is below 1. Sell side (optional bids): minting a YES+NO pair costs 1.00
    and selling both pays ``yes_bid + no_bid``; profitable when that exceeds 1
    after costs.
    """
    yes_ask = _price(yes_ask, "yes_ask")
    no_ask = _price(no_ask, "no_ask")
    stake = _positive(stake, "stake")
    cy = effective_buy_price(yes_ask, fee_rate, exponent, slippage, flat_fee_pct)
    cn = effective_buy_price(no_ask, fee_rate, exponent, slippage, flat_fee_pct)
    pair = yes_ask + no_ask
    eff = cy + cn
    pairs = stake / eff
    out: Dict[str, object] = {
        "pair_cost": pair,
        "effective_pair_cost": eff,
        "overround": pair - 1.0,
        "is_arbitrage": eff < 1.0,
        "pairs": pairs,
        "yes_allocation": pairs * cy,
        "no_allocation": pairs * cn,
        "guaranteed_payout": pairs,
        "net_profit": pairs - stake,
        "roi": pairs / stake - 1.0,
        "fair_yes_probability": yes_ask / pair,
        "fair_no_probability": no_ask / pair,
    }
    if (yes_bid is None) != (no_bid is None):
        raise ValueError("yes_bid and no_bid must both be provided together")
    if yes_bid is not None and no_bid is not None:
        yb = _price(yes_bid, "yes_bid")
        nb = _price(no_bid, "no_bid")
        proceeds = _sell_proceeds(yb, fee_rate, exponent, slippage, flat_fee_pct) + \
            _sell_proceeds(nb, fee_rate, exponent, slippage, flat_fee_pct)
        out["sell_pair_proceeds"] = yb + nb
        out["effective_sell_proceeds"] = proceeds
        out["is_sell_arbitrage"] = proceeds > 1.0
        out["sell_roi"] = proceeds - 1.0
    return out


def multi_outcome_arbitrage(
    yes_asks: Sequence[float],
    stake: float = 1.0,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
    no_asks: Optional[Sequence[float]] = None,
    yes_bids: Optional[Sequence[float]] = None,
) -> Dict[str, object]:
    """Dutch-book checks for an event where exactly one of n outcomes wins.

    * Buy all YES: costs ``sum(yes_asks)`` and pays 1.00.
    * Buy all NO (needs ``no_asks``): costs ``sum(no_asks)`` and pays ``n - 1``.
    * Sell all YES (needs ``yes_bids``; on neg-risk events 1.00 converts into one
      share of every outcome): profitable when bid proceeds exceed 1.00.

    Fees and slippage are applied per leg.
    """
    asks = _price_list(yes_asks, "yes_asks")
    stake = _positive(stake, "stake")
    n = len(asks)
    eff = [effective_buy_price(a, fee_rate, exponent, slippage, flat_fee_pct) for a in asks]
    cost = sum(asks)
    eff_cost = sum(eff)
    sets = stake / eff_cost
    out: Dict[str, object] = {
        "outcomes": n,
        "sum_yes_asks": cost,
        "effective_sum_yes_asks": eff_cost,
        "overround": cost - 1.0,
        "buy_all_yes_arbitrage": eff_cost < 1.0,
        "sets": sets,
        "buy_all_yes_profit": sets - stake,
        "buy_all_yes_roi": sets / stake - 1.0,
        "leg_allocations": [sets * e for e in eff],
        "proportional_probabilities": remove_margin_proportional(asks),
    }
    if no_asks is not None:
        nas = _price_list(no_asks, "no_asks")
        if len(nas) != n:
            raise ValueError("no_asks must have the same length as yes_asks")
        no_eff = sum(effective_buy_price(a, fee_rate, exponent, slippage, flat_fee_pct) for a in nas)
        payout = float(n - 1)
        out["sum_no_asks"] = sum(nas)
        out["effective_sum_no_asks"] = no_eff
        out["buy_all_no_arbitrage"] = no_eff < payout
        out["buy_all_no_roi"] = payout / no_eff - 1.0
    if yes_bids is not None:
        bids = _price_list(yes_bids, "yes_bids")
        if len(bids) != n:
            raise ValueError("yes_bids must have the same length as yes_asks")
        proceeds = sum(_sell_proceeds(b, fee_rate, exponent, slippage, flat_fee_pct) for b in bids)
        out["sum_yes_bids"] = sum(bids)
        out["effective_sell_all_proceeds"] = proceeds
        out["sell_all_yes_arbitrage"] = proceeds > 1.0
        out["sell_all_yes_roi"] = proceeds - 1.0
    return out


# ---------------------------------------------------------------------------
# Certainty yield
# ---------------------------------------------------------------------------

def certainty_yield(
    entry_price: float,
    days_to_resolution: float,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
) -> Dict[str, float]:
    """Return and annualized yield of buying a near-certain outcome and holding to resolution.

    With all-in cost ``c`` per share, the holding return if the outcome wins is
    ``r = (1 - c) / c``. Simple APR is ``r * 365 / days``; the compounded APY is
    ``(1 + r) ** (365 / days) - 1``. The break-even win rate equals ``c``.
    """
    c = effective_buy_price(entry_price, fee_rate, exponent, slippage, flat_fee_pct)
    days = _positive(days_to_resolution, "days_to_resolution")
    r = (1.0 - c) / c
    gross = (1.0 - float(entry_price)) / float(entry_price)
    try:
        compound_apy = (1.0 + r) ** (365.0 / days) - 1.0
    except OverflowError:
        compound_apy = float("inf")
    return {
        "effective_price": c,
        "gross_return": gross,
        "net_return": r,
        "simple_apr": r * 365.0 / days,
        "compound_apy": compound_apy,
        "break_even_win_rate": c,
        "losses_per_win": c / (1.0 - c) if c < 1.0 else float("inf"),
    }


# ---------------------------------------------------------------------------
# Expected value and calibration
# ---------------------------------------------------------------------------

def expected_value(
    price: float,
    probability: float,
    shares: float = 1.0,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
) -> Dict[str, float]:
    """Expected value of buying ``shares`` at ``price`` if the true probability is ``probability``.

    ``EV = shares * (p - c)`` where ``c`` is the all-in cost per share.
    """
    c = effective_buy_price(price, fee_rate, exponent, slippage, flat_fee_pct)
    p = _prob(probability)
    shares = _nonneg(shares, "shares")
    return {
        "effective_price": c,
        "edge": p - c,
        "ev": shares * (p - c),
        "ev_per_dollar": p / c - 1.0,
        "cost": shares * c,
    }


def break_even_win_rate(
    price: float,
    fee_rate: float = 0.0,
    exponent: float = 1.0,
    slippage: float = 0.0,
    flat_fee_pct: float = 0.0,
) -> float:
    """Win rate at which buying and holding to resolution breaks even: the all-in cost per share."""
    return effective_buy_price(price, fee_rate, exponent, slippage, flat_fee_pct)


def _check_forecasts(predictions: Sequence[float], outcomes: Sequence[float]):
    if isinstance(predictions, (str, bytes)) or isinstance(outcomes, (str, bytes)):
        raise TypeError("predictions and outcomes must be sequences of numbers, not strings or bytes")
    ps = [_prob(p, f"predictions[{i}]") for i, p in enumerate(predictions)]
    os_: List[float] = []
    for i, o in enumerate(outcomes):
        if not _finite(o) or float(o) not in (0.0, 1.0):
            raise ValueError(f"outcomes[{i}] must be 0 or 1, got {o!r}")
        os_.append(float(o))
    if len(ps) != len(os_):
        raise ValueError("predictions and outcomes must have the same length")
    if not ps:
        raise ValueError("predictions must not be empty")
    return ps, os_


def brier_score(predictions: Sequence[float], outcomes: Sequence[int]) -> float:
    """Mean squared error of probabilistic forecasts: ``mean((p_i - o_i) ** 2)``. Lower is better."""
    ps, os_ = _check_forecasts(predictions, outcomes)
    return sum((p - o) ** 2 for p, o in zip(ps, os_)) / len(ps)


def log_loss(predictions: Sequence[float], outcomes: Sequence[int], eps: float = 1e-15) -> float:
    """Binary cross-entropy: ``-mean(o*log(p) + (1-o)*log(1-p))``, with p clipped to [eps, 1-eps]."""
    ps, os_ = _check_forecasts(predictions, outcomes)
    eps = _positive(eps, "eps")
    if eps >= 0.5:
        raise ValueError(f"eps must be strictly less than 0.5, got {eps!r}")
    total = 0.0
    for p, o in zip(ps, os_):
        q = min(max(p, eps), 1.0 - eps)
        total += -(o * math.log(q) + (1.0 - o) * math.log(1.0 - q))
    return total / len(ps)


def calibration_table(predictions: Sequence[float], outcomes: Sequence[int], bins: int = 10) -> List[Dict[str, float]]:
    """Group forecasts into equal-width probability bins and compare mean forecast with observed frequency."""
    ps, os_ = _check_forecasts(predictions, outcomes)
    if isinstance(bins, bool) or not isinstance(bins, int) or bins < 1:
        raise ValueError("bins must be a positive integer")
    groups: List[List[tuple]] = [[] for _ in range(bins)]
    for p, o in zip(ps, os_):
        idx = min(bins - 1, int(p * bins))
        groups[idx].append((p, o))
    table = []
    for i, g in enumerate(groups):
        row: Dict[str, float] = {"bin_low": i / bins, "bin_high": (i + 1) / bins, "count": len(g)}
        if g:
            row["mean_forecast"] = sum(p for p, _ in g) / len(g)
            row["observed_frequency"] = sum(o for _, o in g) / len(g)
        table.append(row)
    return table
