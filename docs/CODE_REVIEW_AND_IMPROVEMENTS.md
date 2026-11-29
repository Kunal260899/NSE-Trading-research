# Code review, fixes and research tooling

Scope: the full zip (strategies, features, backtester, streaming, Upstox providers) reviewed against the
project overview. **No real market data or network was available while doing this**, so nothing here
claims a strategy edge. All numbers produced during development came from synthetic data and exist
only to verify that the code behaves (including a negative and a positive control).

## 1. Bugs and leakage review

| # | Finding | Impact | Status |
|---|---------|--------|--------|
| 1 | `safe_ratio_reward` returned `(target-entry)/risk`, which float rounding turns into e.g. 1.4999999999999998; callers then rejected `rr < 1.5`. About **26%** of valid signals (all intraday strategies and swing) were silently discarded at random. | Fewer trades than designed (37 may have been ~50), arbitrary signal loss, non-monotonic results when tuning | **Fixed** + regression test |
| 2 | Pullback score used `abs(EMA20 - pullback_low)`. A pullback that stayed *above* EMA20 (shallower) was scored as deep. | Score rewarded the wrong thing | **Fixed** (signed depth) |
| 3 | Score has ~8 distinct reachable values (min qualified score ~67, threshold 70) and ties were broken **alphabetically by symbol**. | "Best score" among simultaneous signals was effectively "alphabetically first". Explains near-zero score/return correlation. | Tie-break is now a stable hash; resolution measured by `ranking_analysis.score_resolution` |
| 4 | Score rewards ever-higher relative volume; your own diagnostics show 3x-5x can be worse than 2x-3x. | Score disagrees with data | Test with `rel_volume_max`, see ranking report |
| 5 | Relative volume = volume / mean of previous 20 **bars** on a continuous multi-session series. Opening bars (3-5x busier) are compared with quiet end-of-day bars, so "2x" often means "it is 09:20". | Signals cluster at the open; threshold is not comparable across the day | New `tod_rel_volume` (same clock slot on prior sessions), opt-in via `tod_rel_volume_min` |
| 6 | Sequential selection ignored affordability: an unaffordable signal occupied the slot, then the Rs 1,000 portfolio rejected it (25 of 37). Trade statistics and portfolio results described different trades. | Inconsistent reporting | `eligible=` / `min_affordable_quantity_check` in `select_sequential_trades` |
| 7 | Relative-strength alignment used exact timestamp equality between stock and index candles. Any stamping difference or one missing day makes RS `None` for every bar, and swing requires RS, so **zero trades**. | Most likely cause (with the 14-session window) of the swing zero-trade result | Fixed with as-of alignment; `diagnose_swing.py` shows the exact stage that empties the funnel |
| 8 | Diagnostics regexes parsed free-text reasons; the RSI regex never matched pullback's "RSI recovery momentum" text, so RSI-band diagnostics were silently empty. | Missing analysis | Candidates now carry numeric `features`; regex fixed as fallback |
| 9 | `max_holding_minutes` existed but was never passed from the backtest, so time-based exits could not be researched. | Blocked research item | Plumbed; plus a `no_progress` exit |
| 10 | Profit factor/expectancy in % of price while sizing is in risk units. | Wide-stop trades dominate | Added `net_r` (R-multiples), cluster bootstrap CIs |
| 11 | Downloader capped 1m/5m at 31 days and hourly at 92 days **per request** and requested only one window. Upstox V3 serves minute/hour data back to **January 2022** (1 month per request for 1-15 min, 1 quarter for hourly). The 14-session sample was a script limit, not an API limit. | Biggest limit on validation | Chunked, cache-friendly downloader |

No lookahead leakage was found in feature calculation, signal timing (completed candles only; entry on the
next 1-minute open), regime lookup (previous completed daily bars for intraday), or exit simulation (stop
precedence, trailing levels active on the following candle). Checked with: an i.i.d. random-walk market where
every exit loses money after costs (no leakage), and a trending market where the engine does find the edge.

Cost insight from the controls: on i.i.d. data the strategy loses ~0.44R per trade. With 30 bps round-trip
cost and a 0.4-0.7% stop, costs alone are 0.4-0.75R. Added `max_cost_r` (skip signals whose cost is too
large relative to the stop) and a recorded `cost_r_est` feature.

## 2. What changed, by request item

1. **Pullback entry** - `PullbackParams` (all rules tunable, defaults = old behaviour), numeric features on every
   candidate, `max_cost_r`, `rel_volume_max`, `tod_rel_volume_min`, entry window, regime allow-list.
   `run_pullback_research.py sensitivity` varies one parameter at a time with bootstrap CIs.
2. **Exits** - fixed 1.5R stays the control. `exits` command compares R multiples (1.0-2.0), ATR-trail multiples
   (1.5/2/3) and activation, partials, max-hold and no-progress exits, all on the *same* entries.
3. **Ranking** - `ranking` command: score resolution/ties, feature-vs-R (raw and within-day), bucket tables,
   selection-policy comparison against a random baseline, lift split into timing vs within-slot.
4. **More history** - `download_research_data.py --intraday-days 365 --hourly-days 365 --daily-days 1500`
   (chunked). Point-in-time membership filter: `--membership-csv` (build from NSE index-reconstitution
   circulars; I did not fetch them).
5. **Walk-forward** - `walk-forward` command: parameters chosen on the train window only, scored on the next
   unseen window; stands aside when train evidence is thin; 24-point grid on purpose.
6. **Swing** - `scripts/diagnose_swing.py` stage funnel (parity-tested against the generator) + RS fix.
7. **Live paper** - `live/` pipeline runs the *same* generator and the *same* `simulate_candidate` exit logic on
   completed candles. A replay test proves live signals equal batch signals exactly on a synthetic month and
   that paper exits match the backtest.
8. **UI/alerts** - terminal dashboard, Excel report (`reporting.py`), Telegram notifier (retries, rate limit,
   dedupe, never raises, tags signals RESEARCH ONLY while the gate is BLOCKED).
9. **Reliability** - SQLite state + crash recovery, kill switch, daily loss/consecutive-loss/trade-count limits,
   entry window, data-quality candle checks, token-expiry check, restart-with-backoff supervisor, feed watchdog.

## 3. Suggested order of work

1. Re-run your baseline: fixes 1-3 change signal counts and scores, so **the old 1.049 profit factor is not
   comparable**. Treat the new baseline as the starting point.
2. Download 12+ months: `python scripts/download_research_data.py --intraday-days 365 --hourly-days 365 --daily-days 1500`
   (about 6,000 requests at 0.2 s delay; completed months are cached, re-runs are cheap).
3. `baseline`, then `ranking`, then `sensitivity`, then `exits`, then `walk-forward --train-sessions 60 --test-sessions 20`.
4. Pick nothing from sensitivity/exits tables directly: they are exploratory. Only walk-forward out-of-sample
   results (and your existing gate: 100+ trades, 40+ sessions, PF >= 1.20, positive lift) count.
5. `run_live_paper.py --replay-dir ...` then a live console-only session before enabling Telegram.

## 4. Limits, honestly

* Not run on real data. The two research questions (does the pullback have an edge; does swing work) remain open.
* Test suite: 140 pass here. I had no real `pytest` offline and used a small stand-in; two older tests use
  pytest features it lacks (`approx` on lists, `raises(...) as`). They failed identically before my changes;
  run `pytest` on your machine to confirm.
* `--live` is not exercised against the real Upstox feed (no network). The intraday-candle endpoint path and
  the JWT `exp` assumption in `token_check.py` follow Upstox docs/convention but need one real call to verify.
  Mid-session warm-up from today's candles is a marked TODO; start before 09:15 with history through yesterday.
* Rs 1,000 capital: most signals are unaffordable at 0.5% risk. Research in R-multiples (capital-agnostic);
  use `--capital-filter` only to see what a tiny account could actually have taken.
* Survivorship bias is only removed if you supply real historical membership data.
* A backtest edge this thin usually shrinks live. Paper trade for weeks and use `compare_to_expectation`.

## 5. Update: swing picks list and first full-year results

* `python scripts/diagnose_swing.py --from-date ... --to-date ... --watchlist` now writes
  `reports/swing_candidates.csv` (symbol, date, score, RSI, relative strength/volume, and for full picks the
  estimated entry/stop/target) and prints the latest day's stocks. `--watchlist` also evaluates the newest daily
  bar: those stocks await tomorrow's first-hour confirmation.
* Pullback intraday, 373 trades over 150 sessions: mean -0.32R (t = -6.8), profit factor 0.46-0.49, every
  sensitivity/exit variant negative, walk-forward out-of-sample mean -0.21R. Verdict: no edge after costs.

## 6. Swing validation toolkit (added after the 4.8-year swing backtest)

Long swing backtest: 453 trades, PF 1.40, +0.97%/trade, but 2023-24 carry the result and the top 10 symbols
are most of it (without them +0.19%, PF 1.07). New tools to decide whether it is an edge or a bull market:

| Command | Purpose |
|---|---|
| `scripts/analyze_swing_run.py --report-dir <backtest folder> --capital 100000` | Equity curve vs buy-and-hold Nifty 200, per-year excess, beta/alpha, leave-out-top-N symbols/trades; writes an Excel workbook with a chart |
| `scripts/run_swing_research.py baseline ...` | R-multiples and profit factor by year, quarter, regime, exit reason and stop width |
| `scripts/run_swing_research.py sensitivity ...` | One-at-a-time swing parameters (stop mode/width, target R, volume, RSI, pullback, extension, RS, regime) with bootstrap CIs; exploratory only |
| `scripts/run_swing_research.py walk-forward --train-months 24 --test-months 6 ...` | Calendar walk-forward over a 24-set grid; parameters chosen on train only, scored on the next unseen window; reports OOS by year and regime |
| `scripts/swing_forward_tracker.py --start-date YYYY-MM-DD --capital 100000` | Daily watchlist + forward paper tracker; start date and parameters are frozen in the state DB; first-seen log |

`SwingParams` mirrors `PullbackParams` (defaults reproduce the original strategy; a test proves identical output).
New knobs: `stop_mode` (tighter/wider), `min_stop_pct` (widen whipsawed stops), `max_ema20_extension_atr`,
`max_stop_pct`, `rs_min`, `target_r`, `allowed_regimes`.

## 7. Trend / volatility filter with cash fallback

`python scripts/run_trend_filter_test.py --cash-rate 0.06 --switch-cost-bps 10` compares buy-and-hold with SMA200,
SMA200 + 1% hysteresis band, 12-month absolute momentum, a volatility filter and SMA200 + volatility on the
downloaded Nifty 200 daily data. Fixed textbook parameters (no optimisation), signals applied next day, cash earns a
configurable rate, switches pay a cost, plus an SMA-length robustness sweep. Price index only: no dividends, no tax.
