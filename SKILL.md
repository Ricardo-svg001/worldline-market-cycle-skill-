---
name: worldline-market-cycle
description: Research historical bull and bear swing cycles for market indexes, individual equities, ETFs, gold and other positive-price assets. Verify available daily data history, recommend a backtest period, calculate ex-post trough-to-peak/peak-to-trough returns, sample mean, standard deviation, confidence intervals, empirical tail frequencies and charts. 適用於大盤、個股、黃金波段漲跌幅、標準差與信賴區間。不適用於一般年化報酬或即時預測。
---

# 世界線觀測｜市場波段統計

## Workflow

1. **Identify the exact instrument and basis.** Record exchange, ticker, currency, price vs total return, and spot vs futures. For individual stocks use split-adjusted prices excluding cash dividends by default; never mix unadjusted split prices with adjusted series. Confirm ambiguity (e.g. XAU/USD spot vs GC futures, Nasdaq Composite vs Nasdaq-100). For comparisons use consistent date cutoff, frequency and basis, and disclose different calendars/currencies.
2. **Discover before backtesting.** Research current primary/provider documentation; download or inspect the longest accessible daily series, not merely its listed inception date. Record source URL, retrieval date, first/last valid observation, number of observations, years and quality warnings. Compare alternative sources on overlapping trading days before splicing; do not fabricate missing observations. Read [sources](references/sources.md) when collecting data. Use `scripts/cycles.py discover` to quantify coverage and recommend a lookback.
3. **Recommend the period first.** Give users the actual dates and elapsed years per asset, a common-overlap option for comparisons, and a recommended start/end with rationale: data consistency, regimes and number of completed cycles. Default to considering 1990 onwards for mature equity indexes, 30/20/10-year windows and all available history; for shorter histories use available clean data. Do not force 1990 onto recently listed assets. If fewer than 10 complete primary cycles, warn; 10–29 is exploratory, 30+ still not independent observations. Prefer an explicit user-selected window; otherwise proceed with the justified recommendation. Do not optimize the dates or threshold to get prettier returns.
4. **Calculate with fixed rules.** Default primary drawdown threshold d=20%; inverse bounce d/(1−d)=25%. Bear confirmed after price ≤ peak×(1−d); bull confirmed after price ≥ trough/(1−d). Record actual observed extrema retrospectively; use full prior history for warmup, and filter completed cycles whose endpoint dates lie inside the selected window and whose reversal confirmation is on/before its end. Exclude left-censored and open cycles from confirmed statistics, but label separately. Do not conflate corrections, macro business cycles, and executable trades. Use `scripts/cycles.py analyze` for each asset; include 15/20/25/30% sensitivity unless user specifies otherwise.
5. **Deliver evidence, not prediction.** Show every completed cycle's dates, prices, return %, calendar days, confirmation dates; separate bullish gain from bearish loss magnitude (positive). Use equal weight per cycle. Report count, mean, sample SD (percentage points), median, range and durations, μ±kσ and historical tails/counts, normal theoretical rates, separate t confidence interval of the mean and Wilson intervals for empirical frequency. The distinction and assumptions are in [statistics](references/statistics.md). Zero observations never prove an event impossible. Report any insufficient samples; do not equate μ±σ with a confidence interval or target price. No trading recommendation based solely on this retrospective method.
6. **Render charts and verify.** Return charts of log-price with colored cycles/extrema, wave returns vs mean/σ, return distribution, empirical vs normal upper-tail probabilities; deliver an HTML report and CSV/JSON tables. For comparing assets, show coverage, common-window results and sample count next to each figure; never merge wave samples from different assets unless explicitly requested. Inspect chart labels, extremal dates/values against source and verify report totals. Explain open cycle's tentative movement separately.

## Execution

Run from the skill folder (Python 3.10+; dependencies in `requirements.txt`).

```bash
python -m pip install -r requirements.txt
python scripts/cycles.py discover --symbol '^GSPC' --provider cboe-spx --basis price --out runs/sp500
python scripts/cycles.py analyze --input runs/sp500/prices.csv --label 'S&P 500' --start 1990-01-01 --end 2026-12-10 --out runs/sp500/report
python scripts/cycles.py discover --provider csv --input ./gold.csv --symbol 'XAU/USD' --basis spot --out runs/gold
python scripts/cycles.py analyze --input runs/gold/prices.csv --label 'XAU/USD' --out runs/gold/report
```

For several assets, run discovery separately, then use `python scripts/cycles.py compare --inputs runs/sp500 runs/gold --out runs/comparison` to identify the shared dates and recommended lookback. Apply that common window to each analyze call.
The discovery step normalizes Daily Date/Close data and saves a coverage manifest. `analyze` defaults to the recommended period and 20% inverse-symmetric reversals. Set `--thresholds 0.15,0.20,0.25,0.30`, `--primary 0.20`, `--confidence 0.95`. Use `--help` to see the exact commands. For unavailable providers, supply a verified CSV; do not claim a download succeeded on HTTP errors. Save actual artifacts to the user's workspace, not to this public skill repo.
