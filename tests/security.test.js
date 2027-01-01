'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const scanner = require('../js/scanner.js');

const REPO_ROOT = path.resolve(__dirname, '..');

function collectActiveJsFiles(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === '.git' || entry.name === 'node_modules' || entry.name === 'tests') continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...collectActiveJsFiles(full));
    else if (/\.(js|mjs|ts)$/.test(entry.name) && !entry.name.endsWith('.test.js')) out.push(full);
  }
  return out.sort();
}

test('static security guard: no eval, new Function, shell: true, or unguarded fetch calls', () => {
  const files = collectActiveJsFiles(REPO_ROOT);
  assert.ok(files.length > 0);
  const violations = [];
  for (const file of files) {
    const rel = path.relative(REPO_ROOT, file);
    const src = fs.readFileSync(file, 'utf8');
    const lines = src.split(/\r?\n/);
    lines.forEach((line, idx) => {
      const trimmed = line.trim();
      if (trimmed.startsWith('//') || trimmed.startsWith('*')) return;
      if (/\beval\s*\(/.test(line)) violations.push(`${rel}:${idx + 1}: forbidden eval()`);
      if (/\bnew\s+Function\s*\(/.test(line)) violations.push(`${rel}:${idx + 1}: forbidden new Function()`);
      if (/\bshell\s*:\s*true\b/.test(line)) violations.push(`${rel}:${idx + 1}: forbidden shell: true`);
    });
    const fetchMatches = src.matchAll(/\bfetch(?:Impl)?\s*\(/g);
    for (const m of fetchMatches) {
      const start = m.index;
      const before = src.slice(Math.max(0, start - 20), start);
      if (/=\s*fetch\b/.test(before)) continue;
      const window = src.slice(start, start + 300);
      if (!/\bsignal\s*:/.test(window)) {
        violations.push(`${rel}: fetch call at offset ${start} missing signal: timeout guard`);
      }
    }
  }
  assert.deepEqual(violations, []);
});

test('fetchEvents validates timeoutMs and passes AbortSignal to fetchImpl', async () => {
  for (const bad of [0, -1, NaN, Infinity, -Infinity, '30000', null]) {
    await assert.rejects(
      () => scanner.fetchEvents({ maxEvents: 1, timeoutMs: bad }),
      RangeError,
    );
  }

  let seenSignal;
  const events = await scanner.fetchEvents({
    maxEvents: 1,
    timeoutMs: 5000,
    fetchImpl: async (_url, opts) => {
      seenSignal = opts && opts.signal;
      return { ok: true, json: async () => [{ id: '1' }] };
    },
  });
  assert.equal(events.length, 1);
  assert.ok(seenSignal instanceof AbortSignal);
  assert.equal(seenSignal.aborted, false);
});

test('fetchEvents aborts when fetchImpl stalls past timeoutMs', async () => {
  await assert.rejects(
    () => scanner.fetchEvents({
      maxEvents: 1,
      timeoutMs: 25,
      fetchImpl: (_url, opts) => new Promise((_resolve, reject) => {
        opts.signal.addEventListener('abort', () => reject(opts.signal.reason || new Error('aborted')));
      }),
    }),
    /timed out after 25ms/,
  );
});
