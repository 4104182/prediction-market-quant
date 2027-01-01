/**
 * Read-only scanner for live Polymarket markets using the public Gamma API.
 * No API key, wallet or signing is involved.
 *
 * Gamma reports bestBid and bestAsk for the YES token. The NO ask is taken as
 * 1 - bestBid, which holds because YES and NO books are complements.
 */
'use strict';

const pmq = require('./index.js');

const GAMMA_EVENTS_URL = 'https://gamma-api.polymarket.com/events';
const USER_AGENT = 'prediction-market-quant/0.1 (+https://github.com/StaRKCrypto/prediction-market-quant)';

async function fetchEvents({ maxEvents = 500, pageSize = 100, baseUrl = GAMMA_EVENTS_URL, fetchImpl = fetch, timeoutMs = 30000 } = {}) {
  if (!Number.isInteger(maxEvents) || maxEvents < 0) throw new RangeError('maxEvents must be a non-negative integer');
  if (!Number.isInteger(pageSize) || pageSize < 1) throw new RangeError('pageSize must be a positive integer');
  if (typeof timeoutMs !== 'number' || !Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new RangeError('timeoutMs must be a positive finite number');
  }
  const events = [];
  let offset = 0;
  while (events.length < maxEvents) {
    const limit = Math.min(pageSize, maxEvents - events.length);
    const query = new URLSearchParams({
      active: 'true',
      closed: 'false',
      limit: String(limit),
      offset: String(offset),
      order: 'volume24hr',
      ascending: 'false',
    });
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(new Error(`Gamma API request timed out after ${timeoutMs}ms`)), timeoutMs);
    let page;
    try {
      const res = await fetchImpl(`${baseUrl}?${query}`, {
        headers: { 'User-Agent': USER_AGENT, 'Accept-Encoding': 'gzip' },
        signal: controller.signal,
      });
      if (!res.ok) throw new Error(`Gamma API returned HTTP ${res.status}`);
      page = await res.json();
    } finally {
      clearTimeout(timer);
    }
    if (!Array.isArray(page) || page.length === 0) break;
    events.push(...page);
    if (page.length < limit) break;
    offset += page.length;
  }
  return events.slice(0, maxEvents);
}

function jsonList(value) {
  if (Array.isArray(value)) return value;
  if (typeof value === 'string' && value.trim()) {
    try {
      const parsed = JSON.parse(value);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }
  return [];
}

function num(value) {
  if (typeof value === 'boolean' || value === null || value === undefined || value === '') return null;
  if (typeof value === 'number') return Number.isFinite(value) ? value : null;
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const x = Number(trimmed);
  return Number.isFinite(x) ? x : null;
}

function parseTime(value) {
  if (!value || typeof value !== 'string') return null;
  let s = value.trim();
  if (!s) return null;
  const dateMatch = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  if (dateMatch) {
    const [, y, m, d] = dateMatch.map(Number);
    const check = new Date(Date.UTC(y, m - 1, d));
    if (check.getUTCFullYear() !== y || check.getUTCMonth() !== m - 1 || check.getUTCDate() !== d) return null;
  }
  if (s.length === 10) s += 'T00:00:00Z';
  if (!/([Zz]|[+-]\d\d:?\d\d)$/.test(s)) s += 'Z';
  const t = new Date(s);
  return Number.isNaN(t.getTime()) ? null : t;
}

function feeParams(market) {
  if (market.feesEnabled === false) return { feeRate: 0, exponent: 1 };
  const sched = market.feeSchedule || {};
  const rate = num(sched.rate);
  const exponent = num(sched.exponent);
  return {
    feeRate: rate !== null && rate >= 0 ? rate : 0,
    exponent: exponent !== null && exponent >= 0 ? exponent : 1,
  };
}

function tradable(m) {
  return Boolean(m.active) && !m.closed && m.acceptingOrders !== false;
}

function yesQuote(m) {
  let bid = num(m.bestBid);
  let ask = num(m.bestAsk);
  bid = bid !== null && bid > 0 && bid < 1 ? bid : null;
  ask = ask !== null && ask > 0 && ask < 1 ? ask : null;
  return { yesBid: bid, yesAsk: ask, noAsk: bid !== null ? 1 - bid : null };
}

const round = (x, d) => (x === null || x === undefined ? x : Number(x.toFixed(d)));

function certaintyCandidates(events, { now = new Date(), minPrice = 0.95, maxPrice = 0.99, maxDays = 14, minLiquidity = 1000, useFees = true } = {}) {
  const out = [];
  for (const event of events) {
    for (const m of event.markets || []) {
      if (!tradable(m)) continue;
      const end = parseTime(m.endDate) || parseTime(event.endDate);
      if (!end) continue;
      const days = (end - now) / 86400000;
      if (days <= 0 || days > maxDays) continue;
      const rawLiquidity = num(m.liquidity);
      const rawLiquidityNum = num(m.liquidityNum);
      const liquidity = rawLiquidity !== null ? rawLiquidity : (rawLiquidityNum !== null ? rawLiquidityNum : 0);
      if (liquidity < minLiquidity) continue;
      const q = yesQuote(m);
      const outcomes = jsonList(m.outcomes);
      const fees = useFees ? feeParams(m) : { feeRate: 0, exponent: 1 };
      for (const [side, ask] of [['yes', q.yesAsk], ['no', q.noAsk]]) {
        if (ask === null || ask < minPrice || ask > maxPrice) continue;
        const label = side === 'yes' ? outcomes[0] || 'Yes' : outcomes[1] || 'No';
        const y = pmq.certaintyYield({ entryPrice: ask, daysToResolution: days, feeRate: fees.feeRate, exponent: fees.exponent });
        out.push({
          event: event.title,
          question: m.question,
          outcome: m.groupItemTitle || null,
          side: String(label),
          ask: round(ask, 4),
          effectivePrice: round(y.effectivePrice, 5),
          feeRate: fees.feeRate,
          daysToEnd: round(days, 3),
          end: end.toISOString(),
          netReturn: y.netReturn,
          simpleApr: y.simpleApr,
          breakEvenWinRate: y.breakEvenWinRate,
          liquidity,
          url: m.slug ? `https://polymarket.com/market/${m.slug}` : null,
        });
      }
    }
  }
  out.sort((a, b) => b.simpleApr - a.simpleApr);
  return out;
}

function mispricingCandidates(events, { useFees = true, minOutcomes = 3 } = {}) {
  if (!Number.isInteger(minOutcomes) || minOutcomes < 2) {
    throw new RangeError('minOutcomes must be an integer >= 2');
  }
  const out = [];
  for (const event of events) {
    if (!event.negRisk) continue;
    const all = event.markets || [];
    // Every outcome that can still win must be tradable. Placeholder outcomes (listed but
    // not active) may be activated later, and a paused book (acceptingOrders false) cannot
    // be bought. Skip rather than report a non-executable gap.
    if (all.some((m) => !m.closed && !tradable(m))) continue;
    const markets = all.filter(tradable);
    if (markets.length < minOutcomes) continue;
    const quotes = markets.map(yesQuote);
    if (quotes.some((q) => q.yesAsk === null)) continue;
    const asks = quotes.map((q) => q.yesAsk);
    const bids = quotes.map((q) => q.yesBid);
    const fees = useFees ? feeParams(markets[0]) : { feeRate: 0, exponent: 1 };
    const res = pmq.multiOutcomeArbitrage({
      yesAsks: asks,
      feeRate: fees.feeRate,
      exponent: fees.exponent,
      yesBids: bids.every((b) => b !== null) ? bids : undefined,
    });
    const row = {
      event: event.title,
      outcomes: markets.length,
      sumYesAsks: round(res.sumYesAsks, 4),
      effectiveSumYesAsks: round(res.effectiveSumYesAsks, 5),
      buyAllYesArbitrage: res.buyAllYesArbitrage,
      buyAllYesRoi: res.buyAllYesRoi,
      feeRate: fees.feeRate,
      url: event.slug ? `https://polymarket.com/event/${event.slug}` : null,
    };
    if (res.sumYesBids !== undefined) {
      row.sumYesBids = round(res.sumYesBids, 4);
      row.sellAllYesArbitrage = res.sellAllYesArbitrage;
      row.sellAllYesRoi = res.sellAllYesRoi;
    }
    out.push(row);
  }
  out.sort((a, b) => a.effectiveSumYesAsks - b.effectiveSumYesAsks);
  return out;
}

module.exports = { GAMMA_EVENTS_URL, fetchEvents, jsonList, parseTime, feeParams, yesQuote, certaintyCandidates, mispricingCandidates };
