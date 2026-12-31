/**
 * prediction-market-quant: zero-dependency math for prediction markets.
 *
 * Prices are share prices in dollars, strictly between 0 and 1. A share pays
 * 1.00 if its outcome wins, so a price is also the market-implied probability
 * before fees and margin.
 *
 * Works in Node.js (CommonJS) and in browsers (globalThis.PredictionMarketQuant).
 */
'use strict';

const VERSION = '0.1.0';

// ---------------------------------------------------------------------------
// Validation helpers
// ---------------------------------------------------------------------------

function finite(x) {
  if (typeof x === 'number') return Number.isFinite(x);
  if (typeof x === 'string' && x.trim() !== '') return Number.isFinite(Number(x));
  return false;
}

function price(x, name = 'price') {
  const v = Number(x);
  if (!finite(x) || !(v > 0 && v < 1)) {
    throw new RangeError(`${name} must be a number strictly between 0 and 1, got ${x}`);
  }
  return v;
}

function prob(x, name = 'probability') {
  const v = Number(x);
  if (!finite(x) || !(v >= 0 && v <= 1)) {
    throw new RangeError(`${name} must be a number between 0 and 1, got ${x}`);
  }
  return v;
}

function nonneg(x, name) {
  const v = Number(x);
  if (!finite(x) || v < 0) throw new RangeError(`${name} must be a non-negative number, got ${x}`);
  return v;
}

function positive(x, name) {
  const v = Number(x);
  if (!finite(x) || v <= 0) throw new RangeError(`${name} must be a positive number, got ${x}`);
  return v;
}

function priceList(xs, name = 'prices', minLen = 2) {
  if (!Array.isArray(xs)) throw new TypeError(`${name} must be an array`);
  if (xs.length < minLen) throw new RangeError(`${name} must contain at least ${minLen} prices`);
  return xs.map((x, i) => price(x, `${name}[${i}]`));
}

// ---------------------------------------------------------------------------
// Fees
// ---------------------------------------------------------------------------

/**
 * Taker fee for trading `shares` at `price`.
 * Polymarket documents fee = C * feeRate * p * (1 - p). The generalized form
 * C * feeRate * (p * (1 - p)) ** exponent matches it when exponent is 1.
 */
function polymarketTakerFee(shares, p, feeRate, exponent = 1) {
  shares = nonneg(shares, 'shares');
  p = price(p);
  feeRate = nonneg(feeRate, 'feeRate');
  exponent = nonneg(exponent, 'exponent');
  return shares * feeRate * Math.pow(p * (1 - p), exponent);
}

/**
 * All-in cost per share of a taker buy: fill = price + slippage, plus the
 * Polymarket-style taker fee, then a flat fee of flatFeePct percent.
 */
function effectiveBuyPrice(p, { feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0 } = {}) {
  p = price(p);
  slippage = nonneg(slippage, 'slippage');
  const fill = p + slippage;
  if (fill >= 1) throw new RangeError('price + slippage must be below 1');
  const fee = nonneg(feeRate, 'feeRate') * Math.pow(fill * (1 - fill), nonneg(exponent, 'exponent'));
  const out = (fill + fee) * (1 + nonneg(flatFeePct, 'flatFeePct') / 100);
  if (!Number.isFinite(out)) throw new RangeError('effective buy price overflowed to a non-finite value');
  return out;
}

function sellProceeds(bid, { feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0 } = {}) {
  const fill = bid - nonneg(slippage, 'slippage');
  if (fill <= 0) return -Infinity;
  const fee = nonneg(feeRate, 'feeRate') * Math.pow(fill * (1 - fill), nonneg(exponent, 'exponent'));
  return (fill - fee) * (1 - nonneg(flatFeePct, 'flatFeePct') / 100);
}

// ---------------------------------------------------------------------------
// Implied probability, overround, margin removal
// ---------------------------------------------------------------------------

function impliedProbabilities(prices) {
  return priceList(prices, 'prices', 1);
}

/** sum(prices) - 1. Positive means margin, negative means a buy-all gap. */
function overround(prices) {
  return priceList(prices, 'prices', 1).reduce((a, b) => a + b, 0) - 1;
}

/** Normalize prices so they sum to 1. */
function removeMarginProportional(prices) {
  const ps = priceList(prices, 'prices', 1);
  const s = ps.reduce((a, b) => a + b, 0);
  return ps.map((p) => p / s);
}

function shinProbs(pis, beta, z) {
  if (z <= 0) return pis.map((pi) => pi / Math.sqrt(beta));
  return pis.map(
    (pi) => (Math.sqrt(z * z + (4 * (1 - z) * pi * pi) / beta) - z) / (2 * (1 - z)),
  );
}

/**
 * Shin (1993) margin removal. Returns { probabilities, z, iterations }.
 * Two outcomes use the closed form of Strumbelj (2014); more use bisection.
 */
function removeMarginShin(prices, { tol = 1e-12, maxIter = 200 } = {}) {
  tol = positive(tol, 'tol');
  if (!Number.isInteger(maxIter) || maxIter < 1) throw new RangeError('maxIter must be a positive integer');
  const pis = priceList(prices);
  const beta = pis.reduce((a, b) => a + b, 0);
  const n = pis.length;
  const norm = (ps) => {
    const s = ps.reduce((a, b) => a + b, 0);
    return ps.map((p) => p / s);
  };
  if (beta <= 1) return { probabilities: pis.map((p) => p / beta), z: 0, iterations: 0 };

  if (n === 2) {
    const diff = pis[0] - pis[1];
    let z = Math.abs(diff) < 1e-15 ? 0 : ((beta - 1) * (diff * diff - beta)) / (beta * (diff * diff - 1));
    z = Math.min(Math.max(z, 0), 1 - 1e-12);
    return { probabilities: norm(shinProbs(pis, beta, z)), z, iterations: 0 };
  }

  let lo = 0;
  let hi = 1 - 1e-12;
  let it = 0;
  for (it = 1; it <= maxIter; it++) {
    const mid = 0.5 * (lo + hi);
    const s = shinProbs(pis, beta, mid).reduce((a, b) => a + b, 0);
    if (s > 1) lo = mid;
    else hi = mid;
    if (hi - lo < tol) break;
  }
  const z = 0.5 * (lo + hi);
  return { probabilities: norm(shinProbs(pis, beta, z)), z, iterations: it };
}

// ---------------------------------------------------------------------------
// Kelly sizing
// ---------------------------------------------------------------------------

function binaryGrowth(f, p, c) {
  if (f <= 0) return 0;
  const win = 1 + (f * (1 - c)) / c;
  const lose = 1 - f;
  let g = p * Math.log(win);
  if (lose > 0) g += (1 - p) * Math.log(lose);
  else if (1 - p > 0) return -Infinity;
  return g;
}

/**
 * Full and fractional Kelly stake for buying one side of a binary market.
 * f* = (p - c) / (1 - c) with all-in cost c. fraction = 0.25 is quarter Kelly.
 */
function kellyBinary({ price: p, probability, bankroll = 1, fraction = 1, feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0 }) {
  const c = effectiveBuyPrice(p, { feeRate, exponent, slippage, flatFeePct });
  const pr = prob(probability);
  bankroll = positive(bankroll, 'bankroll');
  fraction = nonneg(fraction, 'fraction');
  const full = c < 1 ? (pr - c) / (1 - c) : -1;
  const applied = full > 0 ? Math.min(1, fraction * full) : 0;
  const stake = bankroll * applied;
  const shares = stake / c;
  return {
    effectivePrice: c,
    edge: pr - c,
    evPerDollar: pr / c - 1,
    netOdds: (1 - c) / c,
    fullKelly: Math.max(0, full),
    appliedKelly: applied,
    stake,
    shares,
    profitIfWin: shares * (1 - c),
    expectedProfit: shares * (pr - c),
    growthRate: binaryGrowth(applied, pr, c),
  };
}

function multiWealth(f, costs, j) {
  return 1 - f.reduce((a, b) => a + b, 0) + f[j] / costs[j];
}

function multiGrowth(f, costs, probs) {
  let g = 0;
  for (let j = 0; j < probs.length; j++) {
    if (probs[j] <= 0) continue;
    const w = multiWealth(f, costs, j);
    if (w <= 0) return -Infinity;
    g += probs[j] * Math.log(w);
  }
  return g;
}

const GOLDEN = (Math.sqrt(5) - 1) / 2;

function goldenMax(fun, lo, hi, iters = 100) {
  if (hi <= lo) return lo;
  let a = lo;
  let b = hi;
  let x1 = b - GOLDEN * (b - a);
  let x2 = a + GOLDEN * (b - a);
  let f1 = fun(x1);
  let f2 = fun(x2);
  for (let k = 0; k < iters; k++) {
    if (f1 < f2) {
      a = x1; x1 = x2; f1 = f2;
      x2 = a + GOLDEN * (b - a); f2 = fun(x2);
    } else {
      b = x2; x2 = x1; f2 = f1;
      x1 = b - GOLDEN * (b - a); f1 = fun(x1);
    }
  }
  const best = 0.5 * (a + b);
  return [[fun(lo), lo], [fun(best), best], [fun(hi), hi]].reduce((m, x) => (x[0] > m[0] ? x : m))[1];
}

function kellyMultiSolve(costs, probs, tol, maxSweeps) {
  const n = costs.length;
  const f = new Array(n).fill(0);
  let sweeps = 0;
  let converged = false;
  for (sweeps = 1; sweeps <= maxSweeps; sweeps++) {
    const before = f.slice();
    for (let i = 0; i < n; i++) {
      const hi = Math.max(0, 1 - (f.reduce((a, b) => a + b, 0) - f[i]));
      f[i] = goldenMax((v) => {
        const ff = f.slice();
        ff[i] = v;
        return multiGrowth(ff, costs, probs);
      }, 0, hi);
    }
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const total = f[i] + f[j];
        if (total <= 0) continue;
        const v = goldenMax((x) => {
          const ff = f.slice();
          ff[i] = x;
          ff[j] = total - x;
          return multiGrowth(ff, costs, probs);
        }, 0, total);
        f[i] = v;
        f[j] = total - v;
      }
    }
    if (Math.max(...f.map((x, k) => Math.abs(x - before[k]))) < tol) {
      converged = true;
      break;
    }
  }
  return { f, sweeps, converged };
}

/**
 * Kelly portfolio for a mutually exclusive, exhaustive multi-outcome market.
 * Maximizes sum_j p_j log(W_j) with W_j = 1 - sum(f) + f_j / c_j and f_i >= 0.
 */
function kellyMulti({ prices, probabilities, bankroll = 1, fraction = 1, feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0, tol = 1e-7, maxIter = 300 }) {
  prices = priceList(prices);
  if (!Array.isArray(probabilities) || probabilities.length !== prices.length) {
    throw new RangeError('probabilities must have the same length as prices');
  }
  const probs = probabilities.map((p, i) => prob(p, `probabilities[${i}]`));
  if (Math.abs(probs.reduce((a, b) => a + b, 0) - 1) > 1e-6) {
    throw new RangeError('probabilities must sum to 1 for mutually exclusive outcomes');
  }
  bankroll = positive(bankroll, 'bankroll');
  fraction = nonneg(fraction, 'fraction');
  tol = positive(tol, 'tol');
  if (!Number.isInteger(maxIter) || maxIter < 1) throw new RangeError('maxIter must be a positive integer');
  const costs = prices.map((p) => effectiveBuyPrice(p, { feeRate, exponent, slippage, flatFeePct }));
  const solved = kellyMultiSolve(costs, probs, tol, maxIter);
  const f = solved.f.map((x) => (x > 1e-7 ? x : 0));
  const sumF = f.reduce((a, b) => a + b, 0);
  let scale = fraction;
  if (sumF * scale > 1) scale = 1 / sumF;
  const scaled = f.map((x) => scale * x);
  const legs = prices.map((p, i) => {
    const stake = bankroll * scaled[i];
    return {
      price: p,
      effectivePrice: costs[i],
      probability: probs[i],
      fullKelly: f[i],
      appliedKelly: scaled[i],
      stake,
      shares: stake / costs[i],
    };
  });
  const sumScaled = scaled.reduce((a, b) => a + b, 0);
  return {
    legs,
    totalStake: bankroll * sumScaled,
    cashReserved: bankroll * (1 - sumScaled),
    fullGrowthRate: multiGrowth(f, costs, probs),
    growthRate: multiGrowth(scaled, costs, probs),
    iterations: solved.sweeps,
    converged: solved.converged,
  };
}

// ---------------------------------------------------------------------------
// Arbitrage / mispricing
// ---------------------------------------------------------------------------

/**
 * Binary YES/NO gap check. Buying both sides is an arbitrage when the all-in
 * pair cost is below 1. With bids, selling a minted pair is an arbitrage when
 * proceeds exceed 1 after costs.
 */
function binaryArbitrage({ yesAsk, noAsk, stake = 1, feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0, yesBid, noBid }) {
  yesAsk = price(yesAsk, 'yesAsk');
  noAsk = price(noAsk, 'noAsk');
  stake = positive(stake, 'stake');
  const opts = { feeRate, exponent, slippage, flatFeePct };
  const cy = effectiveBuyPrice(yesAsk, opts);
  const cn = effectiveBuyPrice(noAsk, opts);
  const pair = yesAsk + noAsk;
  const eff = cy + cn;
  const pairs = stake / eff;
  const out = {
    pairCost: pair,
    effectivePairCost: eff,
    overround: pair - 1,
    isArbitrage: eff < 1,
    pairs,
    yesAllocation: pairs * cy,
    noAllocation: pairs * cn,
    guaranteedPayout: pairs,
    netProfit: pairs - stake,
    roi: pairs / stake - 1,
    fairYesProbability: yesAsk / pair,
    fairNoProbability: noAsk / pair,
  };
  const hasYesBid = yesBid !== undefined && yesBid !== null;
  const hasNoBid = noBid !== undefined && noBid !== null;
  if (hasYesBid !== hasNoBid) {
    throw new RangeError('yesBid and noBid must both be provided together');
  }
  if (hasYesBid) {
    const yb = price(yesBid, 'yesBid');
    const nb = price(noBid, 'noBid');
    const proceeds = sellProceeds(yb, opts) + sellProceeds(nb, opts);
    out.sellPairProceeds = yb + nb;
    out.effectiveSellProceeds = proceeds;
    out.isSellArbitrage = proceeds > 1;
    out.sellRoi = proceeds - 1;
  }
  return out;
}

/**
 * Dutch-book checks for an event where exactly one of n outcomes wins.
 * Buy all YES pays 1; buy all NO pays n - 1; sell all YES is profitable when
 * bid proceeds exceed 1.
 */
function multiOutcomeArbitrage({ yesAsks, stake = 1, feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0, noAsks, yesBids }) {
  const asks = priceList(yesAsks, 'yesAsks');
  stake = positive(stake, 'stake');
  const opts = { feeRate, exponent, slippage, flatFeePct };
  const n = asks.length;
  const eff = asks.map((a) => effectiveBuyPrice(a, opts));
  const cost = asks.reduce((a, b) => a + b, 0);
  const effCost = eff.reduce((a, b) => a + b, 0);
  const sets = stake / effCost;
  const out = {
    outcomes: n,
    sumYesAsks: cost,
    effectiveSumYesAsks: effCost,
    overround: cost - 1,
    buyAllYesArbitrage: effCost < 1,
    sets,
    buyAllYesProfit: sets - stake,
    buyAllYesRoi: sets / stake - 1,
    legAllocations: eff.map((e) => sets * e),
    proportionalProbabilities: removeMarginProportional(asks),
  };
  if (noAsks !== undefined && noAsks !== null) {
    const nas = priceList(noAsks, 'noAsks');
    if (nas.length !== n) throw new RangeError('noAsks must have the same length as yesAsks');
    const noEff = nas.reduce((s, a) => s + effectiveBuyPrice(a, opts), 0);
    out.sumNoAsks = nas.reduce((a, b) => a + b, 0);
    out.effectiveSumNoAsks = noEff;
    out.buyAllNoArbitrage = noEff < n - 1;
    out.buyAllNoRoi = (n - 1) / noEff - 1;
  }
  if (yesBids !== undefined && yesBids !== null) {
    const bids = priceList(yesBids, 'yesBids');
    if (bids.length !== n) throw new RangeError('yesBids must have the same length as yesAsks');
    const proceeds = bids.reduce((s, b) => s + sellProceeds(b, opts), 0);
    out.sumYesBids = bids.reduce((a, b) => a + b, 0);
    out.effectiveSellAllProceeds = proceeds;
    out.sellAllYesArbitrage = proceeds > 1;
    out.sellAllYesRoi = proceeds - 1;
  }
  return out;
}

// ---------------------------------------------------------------------------
// Certainty yield
// ---------------------------------------------------------------------------

/**
 * Holding return and annualized yield of buying a near-certain outcome.
 * r = (1 - c) / c; simple APR = r * 365 / days; APY = (1 + r) ** (365 / days) - 1.
 */
function certaintyYield({ entryPrice, daysToResolution, feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0 }) {
  const c = effectiveBuyPrice(entryPrice, { feeRate, exponent, slippage, flatFeePct });
  const days = positive(daysToResolution, 'daysToResolution');
  const r = (1 - c) / c;
  return {
    effectivePrice: c,
    grossReturn: (1 - Number(entryPrice)) / Number(entryPrice),
    netReturn: r,
    simpleApr: (r * 365) / days,
    compoundApy: Math.pow(1 + r, 365 / days) - 1,
    breakEvenWinRate: c,
    lossesPerWin: c < 1 ? c / (1 - c) : Infinity,
  };
}

// ---------------------------------------------------------------------------
// Expected value and calibration
// ---------------------------------------------------------------------------

/** EV = shares * (p - c) with all-in cost c. */
function expectedValue({ price: p, probability, shares = 1, feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0 }) {
  const c = effectiveBuyPrice(p, { feeRate, exponent, slippage, flatFeePct });
  const pr = prob(probability);
  shares = nonneg(shares, 'shares');
  return { effectivePrice: c, edge: pr - c, ev: shares * (pr - c), evPerDollar: pr / c - 1, cost: shares * c };
}

/** Win rate at which buying and holding to resolution breaks even. */
function breakEvenWinRate({ price: p, feeRate = 0, exponent = 1, slippage = 0, flatFeePct = 0 }) {
  return effectiveBuyPrice(p, { feeRate, exponent, slippage, flatFeePct });
}

function checkForecasts(predictions, outcomes) {
  if (!Array.isArray(predictions) || !Array.isArray(outcomes)) throw new TypeError('predictions and outcomes must be arrays');
  const ps = predictions.map((p, i) => prob(p, `predictions[${i}]`));
  const os = outcomes.map((o, i) => {
    if (!finite(o) || (Number(o) !== 0 && Number(o) !== 1)) {
      throw new RangeError(`outcomes[${i}] must be 0 or 1, got ${o}`);
    }
    return Number(o);
  });
  if (ps.length !== os.length) throw new RangeError('predictions and outcomes must have the same length');
  if (!ps.length) throw new RangeError('predictions must not be empty');
  return [ps, os];
}

/** Mean squared error of probabilistic forecasts. Lower is better. */
function brierScore(predictions, outcomes) {
  const [ps, os] = checkForecasts(predictions, outcomes);
  return ps.reduce((s, p, i) => s + (p - os[i]) ** 2, 0) / ps.length;
}

/** Binary cross-entropy, with predictions clipped to [eps, 1 - eps]. */
function logLoss(predictions, outcomes, eps = 1e-15) {
  const [ps, os] = checkForecasts(predictions, outcomes);
  eps = positive(eps, 'eps');
  if (eps >= 0.5) throw new RangeError(`eps must be strictly less than 0.5, got ${eps}`);
  let total = 0;
  ps.forEach((p, i) => {
    const q = Math.min(Math.max(p, eps), 1 - eps);
    total += -(os[i] * Math.log(q) + (1 - os[i]) * Math.log(1 - q));
  });
  return total / ps.length;
}

/** Equal-width reliability bins: mean forecast vs observed frequency. */
function calibrationTable(predictions, outcomes, bins = 10) {
  const [ps, os] = checkForecasts(predictions, outcomes);
  if (!Number.isInteger(bins) || bins < 1) throw new RangeError('bins must be a positive integer');
  const groups = Array.from({ length: bins }, () => []);
  ps.forEach((p, i) => groups[Math.min(bins - 1, Math.floor(p * bins))].push([p, os[i]]));
  return groups.map((g, i) => {
    const row = { binLow: i / bins, binHigh: (i + 1) / bins, count: g.length };
    if (g.length) {
      row.meanForecast = g.reduce((s, x) => s + x[0], 0) / g.length;
      row.observedFrequency = g.reduce((s, x) => s + x[1], 0) / g.length;
    }
    return row;
  });
}

const api = {
  VERSION,
  polymarketTakerFee,
  effectiveBuyPrice,
  impliedProbabilities,
  overround,
  removeMarginProportional,
  removeMarginShin,
  kellyBinary,
  kellyMulti,
  binaryArbitrage,
  multiOutcomeArbitrage,
  certaintyYield,
  expectedValue,
  breakEvenWinRate,
  brierScore,
  logLoss,
  calibrationTable,
};

if (typeof module !== 'undefined' && module.exports) module.exports = api;
if (typeof globalThis !== 'undefined') globalThis.PredictionMarketQuant = api;
