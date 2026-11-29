# Intraday Pullback-Confirmed Momentum Strategy

Status: experimental research variant. It is not validated as profitable and is
not approved for live BUY alerts or order execution.

## How to select it

The existing intraday breakout strategy remains the default. Select this
alternative with:

```powershell
python scripts/run_research_backtest.py --mode intraday --intraday-setup pullback
```

The report identifies it as `setup_variant=pullback_momentum`. The original
intraday strategy is identified as `setup_variant=breakout_momentum`.

## Signal design

- Input: completed 5-minute NSE equity candles and completed 1-minute candles.
- Trend: EMA9 > EMA20 > EMA50, price above EMA50, and EMA50 higher than its
  value three completed 5-minute bars earlier.
- Controlled pullback: within the previous four completed 5-minute bars, at
  least one candle low reaches the EMA9/EMA20 zone. The low cannot be more than
  0.75 ATR below that candle's EMA20, and that candle's close must remain above
  its EMA50.
- Recovery trigger: the current 5-minute candle must be bullish, close above
  the preceding 5-minute high, close above EMA9 and EMA20, and remain no more
  than 2 ATR above EMA20.
- Momentum: RSI14 in the 50 to 75 range.
- VWAP: recovery candle closes above session VWAP.
- Relative volume: current 5-minute volume divided by the mean of the prior 20
  completed 5-minute bars must meet `--relative-volume-min`. Use 2.0 for the
  first comparison to the existing E experiment.
- Liquidity: average turnover of the prior 20 completed 5-minute bars must be
  at least INR 10 lakh per bar.
- Volatility: ATR as a percentage of close must be in the 0.10% to 3.5% range.
- Market regime: daily Nifty 50 and Nifty 200 filters must allow new long entries.

## Confirmation and entry

After the 5-minute recovery bar closes, one of the next three 1-minute candles
must be bullish and close above both the 5-minute signal close and the
immediately preceding 1-minute high. The prior and confirmation candles must
be adjacent, and the entry candle must begin immediately after the confirmation
candle. Entry is simulated at that next 1-minute candle's open. No future candle
is used to determine the signal or confirmation.

## Stop and target

The structural stop is placed 0.10 ATR below the low of the qualifying pullback
bar. The volatility stop is placed 1.25 ATR below the entry. The lower of these
levels is used so the stop remains below the pullback low and is not artificially
tight. The initial target is 1.5R. The backtest's cost-aware execution policy
recalculates the target after estimated entry/exit slippage and fees to preserve
the requested net reward/risk; this can make the target farther away.

## Cooldown and portfolio selection

After emitting a candidate, the same symbol is not allowed to emit another
candidate for the next four 5-minute bars. The existing sequential portfolio
selector then considers the candidate against other symbols. By default it
holds one selected position until its simulated exit; signals arriving while
the position is open are skipped, not queued.

## Score

The 0-100 score uses trend alignment, pullback depth, RSI, VWAP, relative volume,
recovery extension, liquidity and ATR suitability. It is a heuristic ranking
score, not a probability that a trade will win. The default minimum score is
70. All thresholds and weights are research hypotheses.

## Recommended first comparison

Use identical historical data, date range, costs and portfolio constraints for
both commands. The breakout replay reproduces E's setup; the pullback replay is
the new candidate. Separate output folders prevent overwriting earlier reports.

```powershell
# Existing breakout baseline, matching experiment E
python scripts/run_research_backtest.py --mode intraday --intraday-setup breakout --from-date 2026-10-22 --to-date 2026-11-19 --selection-mode sequential --max-open-positions 1 --execution-level-policy cost-aware --relative-volume-min 2.0 --output-dir reports_breakout_E

# New pullback-confirmed momentum variant
python scripts/run_research_backtest.py --mode intraday --intraday-setup pullback --from-date 2026-10-22 --to-date 2026-11-19 --selection-mode sequential --max-open-positions 1 --execution-level-policy cost-aware --relative-volume-min 2.0 --output-dir reports_pullback_E
```

Compare net expectancy, profit factor, win rate, drawdown, selection lift,
benchmark excess return, selected-trade count and paper-portfolio return. Treat
qualified-candidate diagnostic CSVs as exploratory: those candidates overlap
and are not all simultaneously investable. Do not select a winner on the same
14-session period used to develop the rules. Reserve a later untouched period
and use walk-forward validation. The existing strategy health gate remains
fail-closed; live BUY alerts and order execution stay disabled.


## Exit-policy experiments

The entry setup can be held constant while changing the exit policy in the
historical replay:

- `fixed_1_5r` is the original fixed-target baseline.
- `partial_1r_atr_trail` exits a configurable fraction at net +1R, then moves
the remaining stop to all-in break-even or the 2x-entry-ATR Chandelier stop,
whichever is higher.
- `atr_trailing_1r` retains the full position, activates after +1R, and uses
the same trailing-stop calculation without a fixed target.

The initial ATR is measured at entry and held constant during the trade. New
trailing levels are calculated only after each candle completes and are applied
from the next candle. Stop-first handling remains in force for bars where the
stop and +1R trigger are both touched. For whole-share portfolio simulation,
partial exits are rounded down to integer shares; a one-share position cannot
scale out and follows the runner's final exit. The partial-sale proceeds are
not made available to new trades until the remaining position closes.

See `README.md` under **Controlled exit-strategy research** for reproducible
commands. These modes are experimental; the fixed 1.5R policy remains the
backtest default and no exit mode overrides the strategy-health block.
