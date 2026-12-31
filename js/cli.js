#!/usr/bin/env node
/** Command-line interface: pmq <command> [options]. Run `pmq --help`. */
'use strict';

const pmq = require('./index.js');

const HELP = `pmq - prediction market math and a read-only Polymarket scanner

Usage: pmq <command> [options]

Commands:
  kelly        --price P --prob P [--bankroll B] [--fraction F] [fees]
  kelly-multi  --prices 0.40,0.35,0.30 --probs 0.5,0.3,0.2 [--bankroll B] [--fraction F] [fees]
  margin       --prices 0.50,0.30,0.25
  arb          --yes-ask P --no-ask P [--yes-bid P --no-bid P] [--stake S] [fees]
  dutch        --yes-asks 0.3,0.3,0.35 [--no-asks ...] [--yes-bids ...] [--stake S] [fees]
  certainty    --price P --days D [fees]
  ev           --price P --prob P [--shares N] [fees]
  score        --predictions 0.8,0.3 --outcomes 1,0 [--bins 10]
  scan         [--mode certainty|mispricing|both] [--events 500] [--min-price 0.95]
               [--max-price 0.99] [--max-days 14] [--min-liquidity 1000] [--no-fees] [--top 15]

Fee options: --fee-rate R (Polymarket-style taker fee, e.g. 0.05), --exponent E,
             --slippage S (price units), --flat-fee-pct P
Add --json to any command for JSON output.
`;

function parseArgs(argv) {
  const opts = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (next === undefined || next.startsWith('--')) opts[key] = true;
      else { opts[key] = next; i++; }
    } else opts._.push(a);
  }
  return opts;
}

function req(opts, key) {
  if (opts[key] === undefined || opts[key] === true) throw new RangeError(`missing --${key}`);
  return opts[key];
}

function numOpt(opts, key, dflt) {
  if (opts[key] === undefined) return dflt;
  const raw = opts[key];
  if (typeof raw !== 'string') throw new RangeError(`invalid --${key}: expected number`);
  const trimmed = raw.trim();
  if (!trimmed) throw new RangeError(`invalid --${key}: expected number`);
  const val = Number(trimmed);
  if (!Number.isFinite(val)) throw new RangeError(`invalid --${key}: expected finite number`);
  return val;
}

function floats(s, key) {
  if (typeof s !== 'string') throw new RangeError(`invalid --${key}: expected comma-separated numbers`);
  const parts = s.replace(/,/g, ' ').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) throw new RangeError(`invalid --${key}: expected at least one number`);
  return parts.map((part) => {
    const val = Number(part);
    if (!Number.isFinite(val)) throw new RangeError(`invalid --${key}: expected finite numbers`);
    return val;
  });
}
function fees(opts) {
  return {
    feeRate: numOpt(opts, 'fee-rate', 0),
    exponent: numOpt(opts, 'exponent', 1),
    slippage: numOpt(opts, 'slippage', 0),
    flatFeePct: numOpt(opts, 'flat-fee-pct', 0),
  };
}

function show(obj, asJson) {
  if (asJson) { console.log(JSON.stringify(obj, null, 2)); return; }
  for (const [k, v] of Object.entries(obj)) {
    if (typeof v === 'number') console.log(k.padEnd(28), Number(v.toPrecision(6)));
    else if (Array.isArray(v) && v.length && typeof v[0] === 'object') {
      console.log(`${k}:`);
      for (const row of v) {
        console.log('  ' + Object.entries(row).map(([kk, vv]) => `${kk}=${typeof vv === 'number' ? Number(vv.toPrecision(6)) : vv}`).join('  '));
      }
    } else if (Array.isArray(v)) console.log(k.padEnd(28), v.map((x) => (typeof x === 'number' ? Number(x.toPrecision(6)) : x)).join(', '));
    else console.log(k.padEnd(28), v);
  }
}

const pct = (x, d = 1) => (x === undefined || x === null ? '-' : `${(100 * x).toFixed(d)}%`);

async function scan(opts) {
  const scanner = require('./scanner.js');
  const mode = opts.mode === undefined ? 'both' : opts.mode;
  if (!['certainty', 'mispricing', 'both'].includes(mode)) throw new RangeError('invalid --mode: expected certainty, mispricing, or both');
  const maxEvents = numOpt(opts, 'events', 500);
  if (!Number.isInteger(maxEvents) || maxEvents < 0) throw new RangeError('invalid --events: expected non-negative integer');
  const minPrice = numOpt(opts, 'min-price', 0.95);
  const maxPrice = numOpt(opts, 'max-price', 0.99);
  if (minPrice < 0 || minPrice > 1) throw new RangeError('invalid --min-price: expected 0..1');
  if (maxPrice < 0 || maxPrice > 1) throw new RangeError('invalid --max-price: expected 0..1');
  if (minPrice > maxPrice) throw new RangeError('invalid --min-price/--max-price: min-price must be <= max-price');
  const maxDays = numOpt(opts, 'max-days', 14);
  if (maxDays <= 0) throw new RangeError('invalid --max-days: expected > 0');
  const minLiquidity = numOpt(opts, 'min-liquidity', 1000);
  if (minLiquidity < 0) throw new RangeError('invalid --min-liquidity: expected >= 0');
  const top = numOpt(opts, 'top', 15);
  if (!Number.isInteger(top) || top < 0) throw new RangeError('invalid --top: expected non-negative integer');
  const events = await scanner.fetchEvents({ maxEvents });
  const useFees = !opts['no-fees'];
  const result = { eventsFetched: events.length };
  if (mode === 'certainty' || mode === 'both') {
    result.certainty = scanner.certaintyCandidates(events, {
      minPrice, maxPrice, maxDays, minLiquidity, useFees,
    });
  }
  if (mode === 'mispricing' || mode === 'both') result.mispricing = scanner.mispricingCandidates(events, { useFees });
  if (opts.json) { console.log(JSON.stringify(result, null, 2)); return; }
  console.log(`Fetched ${events.length} active Polymarket events (read-only, public Gamma API).`);
  if (result.certainty) {
    const rows = result.certainty;
    console.log(`\nCertainty candidates: ask ${minPrice}-${maxPrice}, ending within ${maxDays} days, ${useFees ? 'taker fees included' : 'fees ignored'} (${rows.length} found)`);
    console.log('side              ask     eff   days     net      APR  market');
    for (const r of rows.slice(0, top)) {
      let name = r.question || '';
      if (r.outcome) name += ` [${r.outcome}]`;
      console.log(
        r.side.slice(0, 13).padEnd(14) + r.ask.toFixed(3).padStart(7) + r.effectivePrice.toFixed(4).padStart(8) +
        r.daysToEnd.toFixed(2).padStart(7) + pct(r.netReturn, 2).padStart(8) + pct(r.simpleApr, 0).padStart(9) + '  ' + name.slice(0, 70),
      );
    }
  }
  if (result.mispricing) {
    const rows = result.mispricing;
    const flagged = rows.filter((r) => r.buyAllYesArbitrage || r.sellAllYesArbitrage);
    console.log(`\nNeg-risk events checked for dutch-book gaps: ${rows.length}; flagged after fees: ${flagged.length}`);
    console.log('  n  sum ask  eff ask  sum bid  buy  sell  event');
    for (const r of rows.slice(0, top)) {
      const sb = r.sumYesBids !== undefined ? r.sumYesBids.toFixed(3) : '-';
      console.log(
        String(r.outcomes).padStart(3) + r.sumYesAsks.toFixed(3).padStart(9) + r.effectiveSumYesAsks.toFixed(4).padStart(9) +
        sb.padStart(9) + '  ' + (r.buyAllYesArbitrage ? 'YES' : '-').padEnd(5) + (r.sellAllYesArbitrage ? 'YES' : '-').padEnd(5) +
        ' ' + String(r.event || '').slice(0, 60),
      );
    }
  }
  console.log('\nIndicative only: top-of-book prices, no depth check. Review resolution rules before acting.');
}

async function main(argv) {
  const opts = parseArgs(argv);
  const cmd = opts._[0];
  if (!cmd || opts.help || cmd === 'help') { console.log(HELP); return 0; }
  if (opts.version || cmd === 'version') { console.log(pmq.VERSION); return 0; }
  const asJson = Boolean(opts.json);
  switch (cmd) {
    case 'kelly':
      show(pmq.kellyBinary({ price: numOpt({ price: req(opts, 'price') }, 'price'), probability: numOpt({ prob: req(opts, 'prob') }, 'prob'), bankroll: numOpt(opts, 'bankroll', 1), fraction: numOpt(opts, 'fraction', 1), ...fees(opts) }), asJson);
      break;
    case 'kelly-multi':
      show(pmq.kellyMulti({ prices: floats(req(opts, 'prices'), 'prices'), probabilities: floats(req(opts, 'probs'), 'probs'), bankroll: numOpt(opts, 'bankroll', 1), fraction: numOpt(opts, 'fraction', 1), ...fees(opts) }), asJson);
      break;
    case 'margin': {
      const prices = floats(req(opts, 'prices'), 'prices');
      const shin = pmq.removeMarginShin(prices);
      show({ implied: pmq.impliedProbabilities(prices), overround: pmq.overround(prices), proportional: pmq.removeMarginProportional(prices), shin: shin.probabilities, shinZ: shin.z }, asJson);
      break;
    }
    case 'arb':
      show(pmq.binaryArbitrage({ yesAsk: numOpt({ 'yes-ask': req(opts, 'yes-ask') }, 'yes-ask'), noAsk: numOpt({ 'no-ask': req(opts, 'no-ask') }, 'no-ask'), stake: numOpt(opts, 'stake', 1), yesBid: opts['yes-bid'] !== undefined ? numOpt(opts, 'yes-bid') : undefined, noBid: opts['no-bid'] !== undefined ? numOpt(opts, 'no-bid') : undefined, ...fees(opts) }), asJson);
      break;
    case 'dutch':
      show(pmq.multiOutcomeArbitrage({ yesAsks: floats(req(opts, 'yes-asks'), 'yes-asks'), stake: numOpt(opts, 'stake', 1), noAsks: opts['no-asks'] !== undefined ? floats(opts['no-asks'], 'no-asks') : undefined, yesBids: opts['yes-bids'] !== undefined ? floats(opts['yes-bids'], 'yes-bids') : undefined, ...fees(opts) }), asJson);
      break;
    case 'certainty':
      show(pmq.certaintyYield({ entryPrice: numOpt({ price: req(opts, 'price') }, 'price'), daysToResolution: numOpt({ days: req(opts, 'days') }, 'days'), ...fees(opts) }), asJson);
      break;
    case 'ev': {
      const f = fees(opts);
      const price = numOpt({ price: req(opts, 'price') }, 'price');
      show({ ...pmq.expectedValue({ price, probability: numOpt({ prob: req(opts, 'prob') }, 'prob'), shares: numOpt(opts, 'shares', 1), ...f }), breakEvenWinRate: pmq.breakEvenWinRate({ price, ...f }) }, asJson);
      break;
    }
    case 'score': {
      const preds = floats(req(opts, 'predictions'), 'predictions');
      const outs = floats(req(opts, 'outcomes'), 'outcomes');
      show({ count: preds.length, brierScore: pmq.brierScore(preds, outs), logLoss: pmq.logLoss(preds, outs), calibration: pmq.calibrationTable(preds, outs, numOpt(opts, 'bins', 10)) }, asJson);
      break;
    }
    case 'scan':
      await scan(opts);
      break;
    default:
      console.error(`unknown command: ${cmd}\n`);
      console.error(HELP);
      return 2;
  }
  return 0;
}

if (require.main === module) {
  main(process.argv.slice(2)).then(
    (code) => { process.exitCode = code; },
    (err) => { console.error(`error: ${err.message}`); process.exitCode = err instanceof RangeError || err instanceof TypeError ? 2 : 3; },
  );
}

module.exports = { main };
