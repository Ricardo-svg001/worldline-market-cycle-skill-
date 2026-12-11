# Worldline Market Cycle Skill / 世界線市場波段分析技能

Agent skill for reproducible retrospective market-cycle analysis: verified data coverage, lookback recommendation, inverse-symmetric reversals, complete peak/trough tables, mean, median, sample SD, sigma tail rates, confidence intervals and charts. Supports index, stock, ETF, gold and other positive-price daily series.

Install by copying this repository as the `worldline-market-cycle` skill directory into your agent's skill directory (e.g. `~/.codex/skills/worldline-market-cycle`), with `SKILL.md`, `scripts/` and `references/` intact. Use `$worldline-market-cycle`, or provide the skill file to an agent with Python access. Python 3.10+, `python -m pip install -r requirements.txt`.

Start with `python scripts/cycles.py discover --help`; then `python scripts/cycles.py analyze --help`. Use `python -m unittest discover -s tests -v` for offline tests. See [SKILL.md](SKILL.md) for workflow and examples; [statistics](references/statistics.md) and [sources](references/sources.md) for interpretation and provenance.

Pullback analysis is included by default: independent 5/10/15/20/25/30% peak-to-trough drawdown thresholds, with mean, median, SD, confidence interval of the mean and per-event detail. See the dedicated `pullback-statistics.csv`, `pullbacks.csv`, `pullback-statistics.png` and the HTML report. Thresholds are not pooled.

The code does not contain private data or bundled historical market datasets. Actual data access depends on providers and permissions. Research use only; the measurements use hindsight and are not a trading strategy or investment advice.
