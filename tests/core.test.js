'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const q = require('../js/index.js');
const scanner = require('../js/scanner.js');

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) <= eps, `${a} != ${b}`);

test('taker fee matches the published Polymarket fee table', () => {
  near(q.polymarketTakerFee(100, 0.5, 0.05), 1.25);
  near(q.polymarketTakerFee(100, 0.1, 0.05), 0.45);
  near(q.polymarketTakerFee(100, 0.9, 0.01), 0.09);
});

test('effective buy price adds fee, slippage and flat fee', () => {
  near(q.effectiveBuyPrice(0.5, { feeRate: 0.05 }), 0.5125);
  near(q.effectiveBuyPrice(0.5, { slippage: 0.01 }), 0.51);
  near(q.effectiveBuyPrice(0.5, { flatFeePct: 2 }), 0.51);
  assert.throws(() => q.effectiveBuyPrice(1), RangeError);
  assert.throws(() => q.effectiveBuyPrice(0), RangeError);
});

test('overround and proportional margin removal', () => {
  near(q.overround([0.5, 0.3, 0.25]), 0.05);
  near(q.overround([0.48, 0.49]), -0.03);
  const p = q.removeMarginProportional([0.5, 0.3, 0.25]);
  near(p[0], 0.5 / 1.05);
  near(p.reduce((a, b) => a + b, 0), 1);
});

test('Shin removal matches reference values', () => {
  const r = q.removeMarginShin([1 / 2.6, 1 / 2.4, 1 / 4.3]);
  [0.37299406, 0.40477941, 0.22222653].forEach((want, i) => near(r.probabilities[i], want, 1e-7));
  const two = q.removeMarginShin([0.55, 0.5]);
  near(two.probabilities[0] + two.probabilities[1], 1);
  assert.ok(two.z > 0);
  assert.ok(two.probabilities[0] > q.removeMarginProportional([0.55, 0.5])[0]);
});

test('binary Kelly known value and fractional Kelly', () => {
  const r = q.kellyBinary({ price: 0.5, probability: 0.6, bankroll: 1000 });
  near(r.fullKelly, 0.2);
  near(r.stake, 200);
  near(r.shares, 400);
  near(q.kellyBinary({ price: 0.5, probability: 0.6, bankroll: 1000, fraction: 0.25 }).stake, 50);
  assert.equal(q.kellyBinary({ price: 0.5, probability: 0.4 }).stake, 0);
  assert.ok(q.kellyBinary({ price: 0.5, probability: 0.6, feeRate: 0.05 }).fullKelly < 0.2);
});

test('multi-outcome Kelly reduces to binary Kelly', () => {
  const r = q.kellyMulti({ prices: [0.5, 0.5], probabilities: [0.6, 0.4] });
  near(r.legs[0].fullKelly, 0.2, 1e-6);
  near(r.legs[1].fullKelly, 0, 1e-6);
});

test('multi-outcome Kelly known case and fractional scaling', () => {
  const r = q.kellyMulti({ prices: [0.4, 0.35, 0.3], probabilities: [0.5, 0.3, 0.2] });
  [0.18, 0.02, 0].forEach((want, i) => near(r.legs[i].fullKelly, want, 1e-5));
  const half = q.kellyMulti({ prices: [0.5, 0.5], probabilities: [0.6, 0.4], bankroll: 1000, fraction: 0.5 });
  near(half.legs[0].stake, 100, 1e-4);
});

test('multi-outcome Kelly buys every outcome when prices sum below 1', () => {
  const prices = [0.45, 0.27, 0.18];
  const r = q.kellyMulti({ prices, probabilities: [0.5, 0.3, 0.2] });
  const f = r.legs.map((l) => l.fullKelly);
  near(f.reduce((a, b) => a + b, 0), 1, 1e-5);
  prices.forEach((p, i) => near(f[i], p / 0.9, 1e-4));
});

test('multi-outcome Kelly validates inputs', () => {
  assert.throws(() => q.kellyMulti({ prices: [0.5, 0.4], probabilities: [0.5, 0.6] }), RangeError);
  assert.throws(() => q.kellyMulti({ prices: [0.5, 0.5], probabilities: [0.5] }), RangeError);
});

test('binary arbitrage', () => {
  const r = q.binaryArbitrage({ yesAsk: 0.47, noAsk: 0.5, stake: 97 });
  assert.equal(r.isArbitrage, true);
  near(r.pairCost, 0.97);
  near(r.pairs, 100);
  near(r.netProfit, 3);
  assert.equal(q.binaryArbitrage({ yesAsk: 0.49, noAsk: 0.5, feeRate: 0.05 }).isArbitrage, false);
  assert.equal(q.binaryArbitrage({ yesAsk: 0.495, noAsk: 0.5, slippage: 0.01 }).isArbitrage, false);
  const s = q.binaryArbitrage({ yesAsk: 0.5, noAsk: 0.5, yesBid: 0.52, noBid: 0.51 });
  assert.equal(s.isSellArbitrage, true);
  near(s.effectiveSellProceeds, 1.03);
});

test('multi-outcome arbitrage', () => {
  const r = q.multiOutcomeArbitrage({ yesAsks: [0.3, 0.3, 0.35], stake: 95 });
  assert.equal(r.buyAllYesArbitrage, true);
  near(r.sumYesAsks, 0.95);
  near(r.buyAllYesProfit, 5);
  const no = q.multiOutcomeArbitrage({ yesAsks: [0.34, 0.34, 0.34], noAsks: [0.66, 0.66, 0.66] });
  assert.equal(no.buyAllNoArbitrage, true);
  near(no.buyAllNoRoi, 2 / 1.98 - 1);
  const sell = q.multiOutcomeArbitrage({ yesAsks: [0.4, 0.4, 0.3], yesBids: [0.38, 0.36, 0.29] });
  assert.equal(sell.sellAllYesArbitrage, true);
  near(sell.sumYesBids, 1.03);
});

test('certainty yield', () => {
  const r = q.certaintyYield({ entryPrice: 0.97, daysToResolution: 3 });
  near(r.netReturn, 0.03 / 0.97);
  near(r.simpleApr, ((0.03 / 0.97) * 365) / 3);
  near(r.compoundApy, Math.pow(1 / 0.97, 365 / 3) - 1);
  near(r.breakEvenWinRate, 0.97);
  assert.ok(q.certaintyYield({ entryPrice: 0.97, daysToResolution: 3, feeRate: 0.01 }).simpleApr < r.simpleApr);
  assert.throws(() => q.certaintyYield({ entryPrice: 0.97, daysToResolution: 0 }), RangeError);
});

test('expected value and break-even', () => {
  const r = q.expectedValue({ price: 0.5, probability: 0.55, shares: 100 });
  near(r.ev, 5);
  near(r.evPerDollar, 0.1);
  near(q.breakEvenWinRate({ price: 0.5 }), 0.5);
  near(q.breakEvenWinRate({ price: 0.5, feeRate: 0.05 }), 0.5125);
});

test('Brier score, log loss and calibration', () => {
  near(q.brierScore([0.8, 0.3, 0.5], [1, 0, 1]), (0.04 + 0.09 + 0.25) / 3);
  near(q.logLoss([0.5, 0.5], [1, 0]), Math.log(2));
  assert.ok(Number.isFinite(q.logLoss([1, 0], [0, 1])));
  const rows = q.calibrationTable([0.05, 0.15, 0.85, 0.95], [0, 0, 1, 1], 10);
  assert.equal(rows.length, 10);
  assert.equal(rows[8].count, 1);
  assert.throws(() => q.brierScore([0.5], [2]), RangeError);
  assert.throws(() => q.brierScore([0.5, 0.2], [1]), RangeError);
});

test('rejects booleans, whitespace, arrays and invalid logLoss eps', () => {
  for (const bad of [true, false, '   ', [], [0.5], null]) {
    assert.throws(() => q.brierScore([bad], [1]), RangeError);
    assert.throws(() => q.brierScore([0.5], [bad]), RangeError);
  }
  assert.throws(() => q.logLoss([0.5], [1], 0.5), RangeError);
  assert.throws(() => q.logLoss([0.5], [1], 1.5), RangeError);
});

// Scanner with fixture data (no network)
const NOW = new Date('2026-12-24T00:00:00Z');
function market(question, bid, ask, end, extra = {}) {
  return Object.assign({
    question, bestBid: bid, bestAsk: ask, endDate: end, active: true, closed: false, acceptingOrders: true,
    liquidity: '5000', outcomes: '["Yes", "No"]', slug: 'x', feesEnabled: true, feeSchedule: { rate: 0.01, exponent: 1 },
  }, extra);
}
const EVENTS = [
  { title: 'Binary', slug: 'binary', negRisk: false, markets: [
    market('Near certain yes', 0.965, 0.97, '2026-12-27T00:00:00Z'),
    market('Near certain no', 0.02, 0.025, '2026-12-26T00:00:00Z'),
    market('Coin flip', 0.49, 0.51, '2026-12-26T00:00:00Z'),
    market('Too far out', 0.965, 0.97, '2027-03-01T00:00:00Z'),
    market('Illiquid', 0.965, 0.97, '2026-12-26T00:00:00Z', { liquidity: '10' }),
    market('Already ended', 0.965, 0.97, '2026-12-20T00:00:00Z'),
  ] },
  { title: 'Gap event', slug: 'gap', negRisk: true, markets: [
    market('A', 0.29, 0.3, '2026-12-30T00:00:00Z'),
    market('B', 0.29, 0.3, '2026-12-30T00:00:00Z'),
    market('C', 0.33, 0.35, '2026-12-30T00:00:00Z'),
  ] },
  { title: 'Placeholder event', slug: 'ph', negRisk: true, markets: [
    market('A', 0.29, 0.3, '2026-12-30T00:00:00Z'),
    market('B', 0.29, 0.3, '2026-12-30T00:00:00Z'),
    market('Person C', 0, 0.01, '2026-12-30T00:00:00Z', { active: false }),
  ] },
  { title: 'Fair event', slug: 'fair', negRisk: true, markets: [
    market('A', 0.39, 0.4, '2026-12-30T00:00:00Z'),
    market('B', 0.34, 0.35, '2026-12-30T00:00:00Z'),
    market('C', 0.26, 0.27, '2026-12-30T00:00:00Z'),
    market('Old loser', null, null, '2026-12-30T00:00:00Z', { closed: true }),
  ] },
  // C can still win, but its book is paused: A, B and D alone do not cover the event.
  { title: 'Paused event', slug: 'paused', negRisk: true, markets: [
    market('A', 0.29, 0.3, '2026-12-30T00:00:00Z'),
    market('B', 0.24, 0.25, '2026-12-30T00:00:00Z'),
    market('C', 0.29, 0.3, '2026-12-30T00:00:00Z', { acceptingOrders: false }),
    market('D', 0.14, 0.15, '2026-12-30T00:00:00Z'),
  ] },
];

test('scanner certainty filters and values', () => {
  const rows = scanner.certaintyCandidates(EVENTS, { now: NOW });
  assert.deepEqual(rows.map((r) => `${r.question}|${r.side}`).sort(), ['Near certain no|No', 'Near certain yes|Yes']);
  const yes = rows.find((r) => r.side === 'Yes');
  near(yes.daysToEnd, 3);
  const eff = 0.97 + 0.01 * 0.97 * 0.03;
  near(yes.effectivePrice, eff, 1e-5);
  near(yes.simpleApr, ((1 - eff) / eff) * 365 / 3, 1e-6);
  near(rows.find((r) => r.side === 'No').ask, 0.98);
});

test('scanner mispricing flags gaps and skips placeholder events', () => {
  const rows = scanner.mispricingCandidates(EVENTS);
  const titles = rows.map((r) => r.event);
  assert.ok(titles.includes('Gap event'));
  assert.ok(!titles.includes('Placeholder event'));
  assert.ok(!titles.includes('Paused event'));
  assert.equal(rows[0].event, 'Gap event');
  assert.equal(rows.find((r) => r.event === 'Gap event').buyAllYesArbitrage, true);
  const fair = rows.find((r) => r.event === 'Fair event');
  assert.equal(fair.outcomes, 3);
  assert.equal(fair.buyAllYesArbitrage, false);
});

test('CLI runs every command', async () => {
  const { execFileSync } = require('node:child_process');
  const run = (...args) => execFileSync(process.execPath, ['js/cli.js', ...args, '--json'], { encoding: 'utf8' });
  const k = JSON.parse(run('kelly', '--price', '0.5', '--prob', '0.6', '--bankroll', '1000'));
  near(k.stake, 200);
  for (const args of [
    ['kelly-multi', '--prices', '0.40,0.35,0.30', '--probs', '0.5,0.3,0.2'],
    ['margin', '--prices', '0.5,0.3,0.25'],
    ['arb', '--yes-ask', '0.47', '--no-ask', '0.50'],
    ['dutch', '--yes-asks', '0.3,0.3,0.35'],
    ['certainty', '--price', '0.97', '--days', '3'],
    ['ev', '--price', '0.5', '--prob', '0.55'],
    ['score', '--predictions', '0.8,0.3', '--outcomes', '1,0'],
  ]) JSON.parse(run(...args));
});

test('scanner rejects bool, whitespace, array, object and non-finite numbers', () => {
  const { yesQuote, feeParams } = require('../js/scanner.js');
  for (const bad of [true, false, '   ', '\t\n', [], [0.5], {}, NaN, Infinity, -Infinity]) {
    assert.deepEqual(yesQuote({ bestBid: bad, bestAsk: bad }), { yesBid: null, yesAsk: null, noAsk: null });
    assert.deepEqual(feeParams({ feeSchedule: { rate: bad, exponent: bad } }), { feeRate: 0, exponent: 1 });
  }
  assert.deepEqual(yesQuote({ bestBid: ' 0.4 ', bestAsk: ' 0.6 ' }), { yesBid: 0.4, yesAsk: 0.6, noAsk: 0.6 });
  assert.deepEqual(feeParams({ feeSchedule: { rate: '0.02', exponent: '2' } }), { feeRate: 0.02, exponent: 2 });
});

test('CLI rejects missing, blank, whitespace and non-finite numeric options', () => {
  const { spawnSync } = require('node:child_process');
  const run = (...args) => spawnSync(process.execPath, ['js/cli.js', ...args, '--json'], { encoding: 'utf8' });
  const cases = [
    ['kelly', '--price', '0.5', '--prob', '0.6', '--bankroll'],
    ['kelly', '--price', '0.5', '--prob', '0.6', '--bankroll', ''],
    ['kelly', '--price', '0.5', '--prob', '0.6', '--bankroll', '   '],
    ['kelly', '--price', '0.5', '--prob', '0.6', '--bankroll', 'NaN'],
    ['kelly', '--price', '0.5', '--prob', '0.6', '--bankroll', 'Infinity'],
    ['kelly', '--price', '--prob', '0.6'],
    ['margin', '--prices', ''],
    ['margin', '--prices', '   '],
    ['margin', '--prices', ','],
    ['margin', '--prices', '0.5,Infinity'],
    ['dutch', '--yes-asks', '0.3,0.3,0.35', '--no-asks', ''],
    ['dutch', '--yes-asks', '0.3,0.3,0.35', '--no-asks'],
    ['arb', '--yes-ask', '0.47', '--no-ask', '0.50', '--yes-bid', '   '],
  ];
  for (const args of cases) {
    const res = run(...args);
    assert.equal(res.status, 2, `expected exit 2 for ${args.join(' ')}, got ${res.status} (stdout=${res.stdout})`);
    assert.match(res.stderr, /error:/, `expected error message for ${args.join(' ')}`);
  }
});

test('removeMarginShin and kellyMulti validate tol and maxIter', () => {
  const mod = require('../js/index.js');
  for (const badTol of [0, -1e-6, NaN, Infinity, true, false, '']) {
    assert.throws(() => mod.removeMarginShin([0.55, 0.35, 0.25], { tol: badTol }), RangeError);
    assert.throws(() => mod.kellyMulti({ prices: [0.4, 0.35, 0.3], probabilities: [0.5, 0.3, 0.2], tol: badTol }), RangeError);
  }
  for (const badIter of [0, -5, 1.5, NaN, Infinity, true, false, '10']) {
    assert.throws(() => mod.removeMarginShin([0.55, 0.35, 0.25], { maxIter: badIter }), RangeError);
    assert.throws(() => mod.kellyMulti({ prices: [0.4, 0.35, 0.3], probabilities: [0.5, 0.3, 0.2], maxIter: badIter }), RangeError);
  }
});

test('js scanner guards negative feeSchedule values and fetchEvents limits', async () => {
  assert.deepEqual(
    scanner.feeParams({ feeSchedule: { rate: -0.02, exponent: -1 } }),
    { feeRate: 0, exponent: 1 },
  );
  assert.deepEqual(
    scanner.feeParams({ feeSchedule: { rate: '0.02', exponent: '2' } }),
    { feeRate: 0.02, exponent: 2 },
  );
  for (const badMax of [-1, true, false, 1.5]) {
    await assert.rejects(() => scanner.fetchEvents({ maxEvents: badMax }), RangeError);
  }
  for (const badPage of [0, -10, true, false, 2.5]) {
    await assert.rejects(() => scanner.fetchEvents({ maxEvents: 10, pageSize: badPage }), RangeError);
  }
});

test('scanner respects explicit zero liquidity and binaryArbitrage rejects single bid', () => {
  const zeroLiqEvent = {
    title: 'Zero liquidity event',
    markets: [{
      question: 'Explicit zero liq',
      active: true,
      closed: false,
      endDate: '2026-12-27T00:00:00Z',
      liquidity: '0',
      liquidityNum: 5000,
      bestBid: 0.02,
      bestAsk: 0.97,
      outcomes: '["Yes","No"]',
    }],
  };
  assert.deepEqual(scanner.certaintyCandidates([zeroLiqEvent], { now: NOW, minLiquidity: 100 }), []);
  assert.throws(() => q.binaryArbitrage({ yesAsk: 0.47, noAsk: 0.50, yesBid: 0.46 }), RangeError);
  assert.throws(() => q.binaryArbitrage({ yesAsk: 0.47, noAsk: 0.50, noBid: 0.49 }), RangeError);
});

test('parseTime, jsonList and scan CLI validate edge cases', () => {
  const { spawnSync } = require('node:child_process');
  assert.equal(scanner.parseTime('2026-12-27T00:00:00z').toISOString(), '2026-12-27T00:00:00.000Z');
  assert.equal(scanner.parseTime('   '), null);
  assert.equal(scanner.parseTime('2026-02-31'), null);
  assert.equal(scanner.parseTime('2026-02-31T12:00:00Z'), null);
  assert.deepEqual(scanner.jsonList('   '), []);
  assert.deepEqual(scanner.jsonList('{"a":1}'), []);
  assert.deepEqual(scanner.jsonList('not-json'), []);
  assert.deepEqual(scanner.jsonList('["Yes","No"]'), ['Yes', 'No']);

  const run = (...args) => spawnSync(process.execPath, ['js/cli.js', ...args, '--json'], { encoding: 'utf8' });
  const badScanCases = [
    ['scan', '--mode'],
    ['scan', '--mode', 'invalid'],
    ['scan', '--events', '-1'],
    ['scan', '--events', '1.5'],
    ['scan', '--min-price', '-0.1'],
    ['scan', '--max-price', '1.1'],
    ['scan', '--min-price', '0.99', '--max-price', '0.95'],
    ['scan', '--max-days', '0'],
    ['scan', '--max-days', '-2'],
    ['scan', '--min-liquidity', '-10'],
    ['scan', '--top', '-1'],
    ['scan', '--top', '2.5'],
  ];
  for (const args of badScanCases) {
    const res = run(...args);
    assert.equal(res.status, 2, `expected exit 2 for ${args.join(' ')}, got ${res.status} (stderr=${res.stderr})`);
    assert.match(res.stderr, /error:/, `expected error message for ${args.join(' ')}`);
  }
});

test('effectiveBuyPrice rejects overflow to Infinity preventing NaN downstream', () => {
  assert.throws(() => q.effectiveBuyPrice(0.5, { feeRate: 1e308, flatFeePct: 1e308 }), RangeError);
  assert.throws(() => q.certaintyYield({ entryPrice: 0.5, daysToResolution: 30, feeRate: 1e308, flatFeePct: 1e308 }), RangeError);
  assert.throws(() => q.kellyBinary({ price: 0.5, probability: 0.8, feeRate: 1e308, flatFeePct: 1e308 }), RangeError);
  const cy = q.certaintyYield({ entryPrice: 0.001, daysToResolution: 0.01 });
  assert.equal(cy.compoundApy, Infinity);
});

test('mispricingCandidates validates minOutcomes >= 2 integer', () => {
  for (const bad of [0, 1, -2, 2.5, true, false, '3']) {
    assert.throws(() => scanner.mispricingCandidates([], { minOutcomes: bad }), RangeError);
  }
});

test('kellyMulti zeros sub-1e-7 dust matching Python', () => {
  const out = q.kellyMulti({ prices: [0.5, 0.5], probabilities: [0.50000001, 0.49999999] });
  for (const leg of out.legs) {
    assert.equal(leg.fullKelly, 0);
    assert.equal(leg.appliedKelly, 0);
  }
});
