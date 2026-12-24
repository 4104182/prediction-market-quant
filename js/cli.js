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
  if (opts[key] === undefined) throw new RangeError(`missing --${key}`);
  return opts[key];
}

const numOpt = (opts, key, dflt) => (opts[key] === undefined ? dflt : Number(opts[key]));
const floats = (s) => String(s).replace(/,/g, ' ').trim().split(/\s+/).map(Number);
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
  const mode = opts.mode || 'both';
  const events = await scanner.fetchEvents({ maxEvents: numOpt(opts, 'events', 500) });
  const useFees = !opts['no-fees'];
  const result = { eventsFetched: events.length };
  const minPrice = numOpt(opts, 'min-price', 0.95);
  const maxPrice = numOpt(opts, 'max-price', 0.99);
  const maxDays = numOpt(opts, 'max-days', 14);
  if (mode === 'certainty' || mode === 'both') {
    result.certainty = scanner.certaintyCandidates(events, {
      minPrice, maxPrice, maxDays, minLiquidity: numOpt(opts, 'min-liquidity', 1000), useFees,
    });
  }
  if (mode === 'mispricing' || mode === 'both') result.mispricing = scanner.mispricingCandidates(events, { useFees });
  if (opts.json) { console.log(JSON.stringify(result, null, 2)); return; }
  const top = numOpt(opts, 'top', 15);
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
      show(pmq.kellyBinary({ price: Number(req(opts, 'price')), probability: Number(req(opts, 'prob')), bankroll: numOpt(opts, 'bankroll', 1), fraction: numOpt(opts, 'fraction', 1), ...fees(opts) }), asJson);
      break;
    case 'kelly-multi':
      show(pmq.kellyMulti({ prices: floats(req(opts, 'prices')), probabilities: floats(req(opts, 'probs')), bankroll: numOpt(opts, 'bankroll', 1), fraction: numOpt(opts, 'fraction', 1), ...fees(opts) }), asJson);
      break;
    case 'margin': {
      const prices = floats(req(opts, 'prices'));
      const shin = pmq.removeMarginShin(prices);
      show({ implied: pmq.impliedProbabilities(prices), overround: pmq.overround(prices), proportional: pmq.removeMarginProportional(prices), shin: shin.probabilities, shinZ: shin.z }, asJson);
      break;
    }
    case 'arb':
      show(pmq.binaryArbitrage({ yesAsk: Number(req(opts, 'yes-ask')), noAsk: Number(req(opts, 'no-ask')), stake: numOpt(opts, 'stake', 1), yesBid: opts['yes-bid'] !== undefined ? Number(opts['yes-bid']) : undefined, noBid: opts['no-bid'] !== undefined ? Number(opts['no-bid']) : undefined, ...fees(opts) }), asJson);
      break;
    case 'dutch':
      show(pmq.multiOutcomeArbitrage({ yesAsks: floats(req(opts, 'yes-asks')), stake: numOpt(opts, 'stake', 1), noAsks: opts['no-asks'] ? floats(opts['no-asks']) : undefined, yesBids: opts['yes-bids'] ? floats(opts['yes-bids']) : undefined, ...fees(opts) }), asJson);
      break;
    case 'certainty':
      show(pmq.certaintyYield({ entryPrice: Number(req(opts, 'price')), daysToResolution: Number(req(opts, 'days')), ...fees(opts) }), asJson);
      break;
    case 'ev': {
      const f = fees(opts);
      const price = Number(req(opts, 'price'));
      show({ ...pmq.expectedValue({ price, probability: Number(req(opts, 'prob')), shares: numOpt(opts, 'shares', 1), ...f }), breakEvenWinRate: pmq.breakEvenWinRate({ price, ...f }) }, asJson);
      break;
    }
    case 'score': {
      const preds = floats(req(opts, 'predictions'));
      const outs = floats(req(opts, 'outcomes'));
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
