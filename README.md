# NSE Trading Research (Nifty 200)
 
A Python research framework for Indian equities: Upstox data pipeline, cost-aware backtesting,
walk-forward validation, a live paper-trading pipeline and trend-filter experiments.
 
> **Status: archived research project (November 2026).**
> The strategies built here did **not** show a reliable edge after costs. The tooling is reusable;
> the findings below are the main result. **Research only. No real orders are ever placed. Not financial advice.**
 
---
 
## Key findings
 
| Idea | Result |
|---|---|
| **Intraday pullback momentum** (5-min signals, 1-min confirmation) | 373 trades over 150 sessions: **-0.32R per trade**, profit factor about 0.49. Every parameter variant and every exit policy was negative. Walk-forward out-of-sample (154 trades): -0.21R. At a very low 12 bps total cost it was still negative (-0.13R, 451 trades). |
| **Swing trend + pullback** (daily signals, hourly confirmation) | Full 4.8 years: 453 trades, +0.97% per trade, profit factor 1.40, but the profit came from 2023-24 and a few stocks (without the top 10 symbols: +0.19%, PF 1.07). Walk-forward out-of-sample (186 trades): about **zero** (+0.03R, PF 1.05). A Rs 1 lakh paper portfolio returned +33.5% (6.2% CAGR) versus **+54.7% (9.5% CAGR) for simply holding the Nifty 200**. |
| **Trend / volatility filters with cash fallback** (Nifty 50 / 200, 2008-2026, 45 bps per switch) | Daily filters whipsaw. A month-end SMA200 looked excellent on one check day (9.5% CAGR, -21.6% drawdown) but the check day was **luck**: averaged over 20 check days it gave 5.9% CAGR and a -34.2% drawdown. |
| **Fixed index / cash mix** | 60/40: 8.4% CAGR, -36.6% max drawdown, with no timing risk. Beat the typical filter outcome. |
| **Small accounts** | Flat per-order fees dominate. On Rs 10,000, a swing round trip costs roughly Rs 70 (about 3% of a risk-sized position). Intraday on Rs 1,000 costs roughly 0.4% round trip against a 0.4% stop. Neither is tradable at that size. |
 
Lessons: use R-multiples and walk-forward from day one; judge a rule by the average over nearby settings
and calendar alignments, not its best one; model fixed costs for the real account size; and check your own
code for silent signal loss (see "Bugs found" below).
 
Full detail: [`docs/CODE_REVIEW_AND_IMPROVEMENTS.md`](docs/CODE_REVIEW_AND_IMPROVEMENTS.md).
 
---
 
## What is in the box
 
- **Upstox integration**: OAuth / read-only Analytics Token, instrument master and symbol mapping, Market Data Feed V3
  WebSocket + protobuf decoder, Historical Candle V3 downloader (chunked, cached; Upstox serves minute/hour data from Jan 2022).
- **Market data engine**: tick normalisation, duplicate/out-of-order handling, cumulative-volume deltas,
  1s / 1m / 5m event-time candle aggregation, feed-health monitoring. Signals use **completed candles only**.
- **Features**: EMA 9/20/50/200, RSI 14, ATR 14, session VWAP, relative volume (plus a time-of-day-aware version),
  relative strength vs Nifty 200, market-regime filter (Nifty 50 + Nifty 200).
- **Strategies**: intraday breakout (benchmark), intraday pullback momentum, swing trend-pullback.
  Every rule is a parameter (`PullbackParams`, `SwingParams`); defaults reproduce the original rules.
- **Backtester**: next-bar-open fills, cost and slippage model, conservative stop-before-target, sequential
  one-position selection, whole-share paper portfolio, R-multiple metrics, cluster-bootstrap confidence intervals,
  diagnostics, and a fail-closed profitability gate.
- **Research tooling**: one-at-a-time sensitivity, calendar and session walk-forward, exit-policy comparison,
  ranking diagnostics (why a score does or does not predict returns), swing stage-by-stage funnel, equity curve vs
  Nifty 200, trend-filter and fixed-blend comparison, synthetic market with positive and negative controls.
- **Live paper pipeline**: runs the *same* signal and exit code as the backtest on completed candles. A replay
  test proves live signals equal batch signals. SQLite state with crash recovery, kill switch, daily loss limits,
  data-quality checks, Telegram/console alerts, Excel report, restart supervisor, feed watchdog, token-expiry check.
- **Swing forward tracker**: daily watchlist plus paper tracking with a frozen start date and parameters.
---
 
## Project layout
 
```
config/                  nifty200.csv (universe), settings
scripts/                 command-line entry points (see below)
src/trading_assistant/
  providers/upstox/      auth, instruments, historical client, WebSocket market data, chunking
  streaming/             tick processing, candle aggregation, feed health
  features/              indicators, regime, time-of-day volume
  strategies/            intraday breakout, pullback, swing, ranking, swing diagnostics
  backtesting/           engine, metrics, stats (R, bootstrap), health gate, diagnostics
  research/              walk-forward, sensitivity runners, trend filter, synthetic data, portfolio analysis
  live/                  signal engine, paper pipeline, risk guard, notifier, swing tracker, reporting
tests/                   about 150 tests (including live-vs-backtest parity)
docs/                    specs and the code review / findings document
```
 
---
 
## Setup (Windows PowerShell)
 
Requires Python 3.11 or newer.
 
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev,upstox]"
pip install openpyxl          # Excel reports
pytest -q
```
 
On macOS/Linux use `python3 -m venv .venv && source .venv/bin/activate`.
 
### Upstox token
 
Create a `.env` file in the project root (it is git-ignored; **never commit it**):
 
```
UPSTOX_ACCESS_TOKEN=your_token_here
# optional, for alerts
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
```
 
The project works with Upstox's read-only **Analytics Token** (market data and history only, no orders).
Check `python scripts/set_upstox_token.py --help` and `python scripts/check_upstox_history.py --help`.
 
---
 
## Typical workflows
 
### 1. Download history
 
```powershell
# daily candles + indices (long history for index tests)
python scripts/download_research_data.py --timeframes daily --daily-days 3600
 
# 12 months of 1m/5m and hourly data for the whole universe (about 6,000 requests; cached per month)
python scripts/download_research_data.py --timeframes intraday,hourly --intraday-days 365 --hourly-days 365
 
# indices only, quickly (one stock + indices)
python scripts/download_research_data.py --timeframes daily --daily-days 3600 --limit 1
```
 
Options: `--delay 0.5` if rate-limited, `--overwrite`, `--to-date YYYY-MM-DD`, `--symbols A,B`. Re-running is safe;
completed months are not downloaded again. `--daily-days` must be at least 201.
Upstox history for older periods can have gaps; the trend test reports the largest gap it finds.
 
### 2. Backtests
 
```powershell
python scripts/run_research_backtest.py --mode swing --from-date 2022-02-01 --to-date 2026-11-23 --max-open-positions 5 --capital 100000
python scripts/run_research_backtest.py --help            # intraday modes, exit policies, cost options
```
 
### 3. Intraday pullback research
 
```powershell
python scripts/run_pullback_research.py baseline     --from-date 2025-11-24 --to-date 2026-11-23
python scripts/run_pullback_research.py ranking      --from-date 2025-11-24 --to-date 2026-11-23
python scripts/run_pullback_research.py sensitivity  --from-date 2025-11-24 --to-date 2026-11-23
python scripts/run_pullback_research.py exits        --from-date 2025-11-24 --to-date 2026-11-23
python scripts/run_pullback_research.py walk-forward --from-date 2025-11-24 --to-date 2026-11-23 --train-sessions 60 --test-sessions 20
```
 
### 4. Swing research
 
```powershell
python scripts/run_swing_research.py baseline     --from-date 2022-02-01 --to-date 2026-11-23   # by year, regime, exit, stop width
python scripts/run_swing_research.py walk-forward --from-date 2022-02-01 --to-date 2026-11-23 --train-months 24 --test-months 6
python scripts/run_swing_research.py sensitivity  --from-date 2022-02-01 --to-date 2026-11-23
python scripts/diagnose_swing.py --from-date 2025-11-24 --to-date 2026-11-23 --watchlist           # funnel + candidates CSV
python scripts/analyze_swing_run.py --report-dir "reports_swing_100k\backtest_swing_2022-02-01_2026-11-23" --capital 100000
```
 
Walk-forward runs one simulation per parameter set (24 sets) and takes **roughly 1.5 to 2.5 hours** each on a
desktop CPU (single-threaded). Start them early in the day.
 
### 5. Trend filter vs buy-and-hold vs fixed blends
 
```powershell
python scripts/run_trend_filter_test.py --index NIFTY200 --cash-rate 0.06 --switch-cost-bps 45
python scripts/run_trend_filter_test.py --index NIFTY200 --cash-rate 0.06 --switch-cost-bps 45 --robustness
python scripts/run_trend_filter_test.py --index NIFTY200 --signal-now
```
 
### 6. Paper trading
 
```powershell
python scripts/make_synthetic_data.py --out data/synthetic --symbols 20 --sessions 30
python scripts/run_live_paper.py --replay-dir data/synthetic --capital 100000 --rel-volume-min 1.2   # offline dry run
python scripts/swing_forward_tracker.py --start-date 2026-11-27 --capital 100000                     # after market close
python scripts/run_live_paper.py --live                                                              # NOT tested against the real feed
```
 
---
 
## Method notes
 
- **Causality**: features use only completed candles; entries fill at the next bar's open; the regime for intraday
  uses previous completed daily bars. Same-bar stop and target resolves to the stop.
- **Costs**: configurable fee and slippage in basis points per side (defaults 10 + 5). This is a flat approximation.
  Real Indian charges (STT, stamp duty, DP charges, flat brokerage) depend on order size; verify current rates in
  your broker's contract note. A proper per-order calculator was designed but not built.
- **Validation**: results are reported in R-multiples with cluster-bootstrap (by day) confidence intervals;
  parameter choices are judged by walk-forward, not by the full-sample best.
- **Controls**: `research.synthetic` generates an i.i.d. market (negative control: no edge should be found) and a
  trending one (positive control: the engine must detect it). Both are covered by tests.
- **Profitability gate**: 100+ trades, 40+ sessions, positive expectancy, profit factor at least 1.2, positive
  selection lift, plus separate out-of-sample validation before any BUY alert is allowed.
## Bugs found during the audit
 
- Float rounding at the 1.5R threshold silently discarded about 26% of valid signals.
- Pullback depth was scored with an absolute value, so shallow pullbacks were scored as deep.
- Score ties were broken alphabetically by symbol.
- Relative strength was aligned by exact timestamp, which can make every bar `None` and produce zero swing trades.
- Diagnostics parsed free-text reasons with a pattern that never matched pullback signals.
- Overlapping download chunks can leave duplicate days under different timestamps (the trend test now de-duplicates).
- Max-drawdown in the legacy metrics compounds each trade at full equity; do not read it as a portfolio drawdown.
## Known limitations
 
- Survivorship bias: today's Nifty 200 list is used for all dates unless you supply a point-in-time membership CSV
  (`symbol,from_date,to_date`) via `--membership-csv`.
- Price-index tests exclude dividends and taxes. Backtests use flat bps costs.
- The WebSocket and live mode were verified only through offline replay, not against the real Upstox feed.
- Mid-session warm-up from today's candles is a TODO in `run_live_paper.py`.
- The test suite was developed without a networked pytest; run `pytest -q` locally to confirm everything passes.
- Parameter sensitivity tables are exploratory; do not adopt settings from them without walk-forward confirmation.
## Disclaimer
 
This repository is for education and research. It is not investment advice, and nothing in it is a recommendation
to buy or sell any security. Past performance, simulated or otherwise, does not predict future results. Trading
involves risk of loss.
## License

MIT. See [LICENSE](LICENSE).