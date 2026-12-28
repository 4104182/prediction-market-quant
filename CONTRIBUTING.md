# Contributing to prediction-market-quant

Thanks for contributing! This library provides zero-dependency JavaScript and Python math for prediction markets (Polymarket, Kalshi, etc.) plus a read-only CLI scanner.

## Quick Start

```bash
git clone https://github.com/StaRKCrypto/prediction-market-quant.git
cd prediction-market-quant
node --test tests/core.test.js          # JavaScript tests
python3 -m unittest discover -s tests   # Python tests
```

## Guidelines

- **Standard library only** — no third-party runtime dependencies in `js/` or `python/`.
- **JS/Python parity**: keep function signatures, edge-case handling, and rounding consistent across `js/index.js` and `python/prediction_market_quant/core.py`.
- **Tests required**: add unit tests in `tests/core.test.js` and `tests/test_core.py` (or `tests/test_scanner.py` for scanner changes).
- Look for [`good first issue`](https://github.com/StaRKCrypto/prediction-market-quant/labels/good%20first%20issue) and [`help wanted`](https://github.com/StaRKCrypto/prediction-market-quant/labels/help%20wanted) issues to get started quickly.
