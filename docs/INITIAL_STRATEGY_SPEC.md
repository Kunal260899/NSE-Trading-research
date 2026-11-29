# Initial strategy specification

Status: research specification, not a validated trading system. The application
remains observation/paper-trading only and has no order-execution capability.

## Shared universe and market regime

- Scan the enabled Nifty 200 constituents.
- Evaluate long opportunities initially; short-selling rules are out of scope.
- Use daily Nifty 50 and Nifty 200 candles as the broad-market regime inputs.
- Benchmark bullish: latest close > EMA 20 > EMA 50.
- Benchmark bearish: latest close < EMA 20 < EMA 50.
- Combined bullish only when both benchmarks are bullish: 1.0 risk multiplier.
- Combined bearish if either benchmark is bearish: block new long entries.
- Otherwise classify as neutral: permit qualifying longs at 0.5 normal risk.
- Unknown/incomplete benchmark history: block new entries until warmed up.

## Intraday momentum and breakout strategy

- Signal timeframe: completed 5-minute candles.
- Entry confirmation: completed 1-minute candles.
- Features: EMA 9/20, RSI 14, session VWAP, ATR 14, rolling relative volume
  (20 prior bars), and prior 20-bar high/low.
- Initial entry hypothesis: close above VWAP; EMA 9 > EMA 20; RSI in [50, 70];
  relative volume >= 1.5; close breaks above the prior 20 completed 5-minute
  candle highs; market regime is not bearish/unknown.
- Score weights: trend 20, momentum 15, VWAP 15, relative volume 20, breakout
  15, liquidity suitability 10 and volatility suitability 5.
- The current initial liquidity gate requires average turnover of the previous
  20 completed 5-minute bars to be at least ₹10 lakh per bar. The score rewards
  stronger turnover above that floor.
- Minimum score 70/100, valid entry required, minimum reward/risk 1.5.
- Stop is the tighter valid level selected from nearby structure and 1.5 ATR
  below the entry; target is initially 1.5 times the per-share risk.
- Exit at stop, target, or the final completed bar at/near the 15:30 session
  close. If the downloaded data ends earlier, mark the position as open rather
  than treating the last downloaded price as a completed exit. The configured
  maximum holding period is 360 minutes.

## Intraday pullback-confirmed momentum alternative

This is a second intraday research variant. It is selected with
`--intraday-setup pullback`; the existing breakout-momentum variant remains the
default and can be selected with `--intraday-setup breakout`.

- Signal timeframe: completed 5-minute candles; confirmation timeframe:
  completed 1-minute candles.
- Trend: EMA9 > EMA20 > EMA50, price above EMA50, and EMA50 higher than its
  value three completed 5-minute bars earlier.
- Pullback: within the previous four completed bars, at least one low must touch
  the EMA9/EMA20 zone, remain no more than 0.75 ATR below EMA20, and close above
  EMA50.
- Recovery: the current 5-minute candle must be bullish, close above the prior
  5-minute high and above EMA9/EMA20, and not be more than 2 ATR above EMA20.
- Momentum: RSI 14 in [50, 75], price above session VWAP, relative volume at or
  above the configured threshold (use 2.0x for the initial comparison), and
  previous 20-bar average turnover >= ₹10 lakh per 5-minute bar.
- Confirmation: within the next three 1-minute bars, a completed bullish candle
  must close above both the 5-minute signal close and the immediately preceding
  1-minute high. Enter at the following 1-minute bar open.
- Stop: below the qualifying pullback low with a 0.10 ATR buffer, or 1.25 ATR
  below entry, whichever is farther away. Initial target is 1.5R; the simulator's
  cost-aware policy adjusts the target for estimated execution costs.
- A four-5-minute-bar per-symbol cooldown suppresses repeated candidates from
  the same recovery sequence.
- Score weights are rule-based and experimental: trend, pullback depth, RSI,
  VWAP, relative volume, recovery extension, liquidity and ATR suitability.
  The score is not a probability of profit.

Compare the pullback and breakout variants on identical candles, date ranges,
portfolio constraints and transaction-cost assumptions. The variant remains
blocked by the existing health gate until adequate session count, positive
out-of-sample expectancy, profit factor and selection lift are demonstrated.

## Swing trend and pullback strategy

- Signal timeframe: daily candles; entry confirmation: completed 60-minute bars.
- Features: EMA 20/50/200, RSI 14, ATR 14, rolling relative volume (20 prior
  bars), and 20-session relative strength versus Nifty 200.
- Initial entry hypothesis: close > EMA 20 > EMA 50 > EMA 200; close must be
  within 1.5 ATR of EMA 20 or EMA 50; RSI in [50, 70]; relative strength versus
  Nifty 200 > 0; relative volume >= 1.2; market regime is not bearish/unknown.
- Score weights: trend alignment 25, momentum 20, relative strength 20, volume
  confirmation 15, volatility/risk suitability 10, market regime 10.
- Minimum score 70/100, valid entry required, minimum reward/risk 2.0.
- Stop is based on recent five-session lows and 2 ATR below entry; the higher
  valid stop is used. Initial target is 2 times per-share risk.
- The replay ratchets a 2 ATR trailing stop using completed hourly bars and
  limits the planned holding period to 20 trading sessions.

## Sequential selection, risk and alerts

- The default policy is sequential reinvestment, not a daily top-five watchlist.
  By default, at most one position is open across the selected strategy.
- When flat, consider newly confirmed and valid candidates. If multiple candidates
  share the exact same entry timestamp, select the highest score. Do not delay an
  earlier actionable signal merely to wait for later confirmations.
- Hold the chosen position until its simulated stop, target, trailing/time exit or
  intraday session close. Once it exits, consider the next newly actionable
  signal. Signals arriving while the position is open are skipped, not queued.
- The legacy top-N selector remains available only as a comparison mode.
- Initial paper assumptions: INR 1,000 starting capital, 0.5% capital risk per
  trade, maximum 1 open position by default, whole shares only, estimated fees
  and slippage.
- These assumptions may result in no feasible position for many higher-priced
  shares. The system must report this rather than simulate fractional shares.

## Validation requirements

- No look-ahead: features at candle t use only candles available by t.
- Use completed bars for signal generation.
- Backtests must model realistic entry timing, gaps, slippage, charges and exits.
- The current downloader uses today's Nifty 200 membership for the available
  historical prices. This creates survivorship bias until point-in-time index
  constituent history is added.
- Use chronological train/validation/out-of-sample splits and walk-forward tests.
- Track net P&L, expectancy, profit factor, drawdown, Sharpe, benchmark-relative
  returns, sequential-selection lift and rank correlation.
- Parameters and weights are hypotheses until validated on unseen periods.

## Historical replay behavior implemented

- Intraday: a completed 5-minute signal bar is followed by a completed 1-minute
  confirmation bar; entry is at the next 1-minute bar open.
- Swing: a completed daily signal is followed by the first completed bullish
  60-minute bar on the immediately following trading session; entry is at the
  following hourly bar open. If that exact session has no hourly bars, skip it.
- Each qualifying signal can be simulated independently for selection-quality
  analysis. Top-N selection and pool comparisons are grouped by confirmation time,
  not initial signal time, to avoid using future confirmation information. The
  sequential selection holds up to the configured number of positions until
  simulated exit, skips signals while full, and then considers the next new
  eligible signal. The account-level paper portfolio applies cash, whole-share,
  risk-budget, maximum-position and duplicate-open-symbol restrictions.
- If stop and target are both touched within one OHLC candle, stop is assumed
  first. Gaps through stop/target are handled at the bar open.
- Benchmark comparison uses only the last benchmark candle whose end time is no
  later than the entry or exit timestamp. The downloader includes Nifty 200
  hourly candles for more closely aligned swing benchmark comparisons.
- This is an initial deterministic rule set. It has not been proven profitable.
  Use separate chronological out-of-sample periods and walk-forward tests before
  considering any real-money use.

## Research health gate

The report labels a strategy `BLOCKED` unless the sample has at least 100 completed
trades over 40 trading sessions, positive net expectancy, profit factor at least
1.20 and positive selection lift over the qualified pool. A research pass is not
a live trading approval; BUY alerts remain disabled until separate out-of-sample
and walk-forward validation and operational risk controls are implemented.

## Execution-price reward/risk and controlled diagnostics

- The default backtest execution-level policy is `cost-aware`. Entry is filled
  at the next eligible bar open plus configured buy-side slippage. The
  structural stop remains fixed. The target is recalculated so the requested
  reward/risk is maintained after estimated sell-side slippage and both sides'
  fees. This can move the target farther away than the original pre-fill target
  and can reduce target-hit frequency; it does not improve the entry signal.
- The original pre-adjustment target is recorded as `planned_target_price`.
  The final executable target and `expected_net_reward_risk` are recorded in
  selected-signal and trade reports. The paper-portfolio position-sizing risk
  estimate includes estimated entry/stop slippage and fees.
- `--execution-level-policy legacy` preserves the previous fixed-target
  calculation for a baseline comparison. Its expected net reward/risk field
  measures the ratio implied by the original target after costs.
- Optional `--entry-cutoff-time HH:MM` blocks expected intraday entries at or
  after that IST time. Optional `--relative-volume-min X` changes the intraday
  relative-volume floor. These are experimental controls, not validated rules.
- `diagnostic_breakdowns.csv` groups the independently simulated qualified
  candidates by entry hour (IST), RSI band, relative-volume band, score band,
  market regime and exit reason. The qualified pool contains overlapping
  candidates and is a diagnostic dataset, not an investable portfolio.
