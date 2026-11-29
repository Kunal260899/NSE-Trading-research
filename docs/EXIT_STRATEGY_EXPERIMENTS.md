# Intraday Exit Strategy Experiments

Status: research only. The intraday strategy health gate remains fail-closed.
No exit policy places live orders or enables BUY alerts.

## Policies

### `fixed_1_5r` (baseline)

Retains the existing fixed 1.5R target. With `--execution-level-policy cost-aware`,
the target is recalculated using the expected executable entry, estimated
slippage and fees on both sides. The structural stop remains unchanged.

### `partial_1r_atr_trail`

- Close the configured fraction (default 50%) at the net +1R price level.
- The remaining tranche's stop is moved to at least the all-in break-even level.
- After the partial exit bar completes, trail the remainder at the greater of
  the break-even stop and `highest completed-bar high - ATR_at_entry * multiple`.
- The default trailing multiple is 2.0. Each new stop is applied only from the
  next candle, not retroactively inside the candle that created it.
- There is no second fixed profit target for the runner.

### `atr_trailing_1r`

- Keep the entire position open while the initial structural stop is active.
- When the high first reaches net +1R, arm the trailing stop; +1R is an
  activation threshold, not a profit-taking target.
- After the activation candle completes, trail at the greater of the all-in
  break-even stop and `highest completed-bar high - ATR_at_entry * multiple`.
- The default trailing multiple is 2.0. There is no fixed profit target.

## Execution assumptions

- All exit policies use the same entry signal, confirmation, entry open,
  fees, slippage, market regime and sequential position selection.
- Stops are evaluated before profit triggers within a candle. If an OHLC bar
  touches both the active stop and a profit trigger, the stop is assumed first.
- Gaps through a stop are filled at the bar open before sell-side slippage.
- ATR is the value available at signal/entry time and is held constant during
  the trade. Future ATR values are not used.
- Intraday positions flatten by the configured session close. Incomplete trades
  at data end remain open marks and are excluded from completed-trade metrics.
- Partial exit legs are combined into a weighted per-share outcome for signal
  statistics. In the whole-share paper portfolio, fractional shares are not
  allowed: each non-final tranche receives `floor(total_quantity * fraction)`
  shares and rounding remainder stays in the final runner. With one share, the
  entire share follows the runner. Partial-sale proceeds are not recycled into
  new positions until the remaining tranche closes, conservatively preserving
  the one-position-at-a-time rule.

## Commands

Use the same dataset and dates for each run. The commands below use the current
pullback research baseline (2.0x relative volume, one position, cost-aware
execution, no fixed time cutoff):

```powershell
# Fixed 1.5R baseline
python scripts/run_research_backtest.py --mode intraday --intraday-setup pullback --from-date 2026-10-22 --to-date 2026-11-19 --selection-mode sequential --max-open-positions 1 --execution-level-policy cost-aware --relative-volume-min 2.0 --exit-policy fixed_1_5r --output-dir exits_fixed

# Partial 50% at +1R, trail the remainder at 2x ATR
python scripts/run_research_backtest.py --mode intraday --intraday-setup pullback --from-date 2026-10-22 --to-date 2026-11-19 --selection-mode sequential --max-open-positions 1 --execution-level-policy cost-aware --relative-volume-min 2.0 --exit-policy partial_1r_atr_trail --partial-exit-fraction 0.5 --trailing-atr-multiple 2.0 --trailing-activation-r 1.0 --output-dir exits_partial_1r

# Full position, arm a 2x ATR trailing stop after +1R
python scripts/run_research_backtest.py --mode intraday --intraday-setup pullback --from-date 2026-10-22 --to-date 2026-11-19 --selection-mode sequential --max-open-positions 1 --execution-level-policy cost-aware --relative-volume-min 2.0 --exit-policy atr_trailing_1r --trailing-atr-multiple 2.0 --trailing-activation-r 1.0 --output-dir exits_atr_trailing
```

## Reports to compare

Compare selected and whole-share portfolio results, not just independently
simulated qualified candidates:

- `summary.json`: expectancy, profit factor, win rate, drawdown, benchmark excess
  return, selection lift, paper portfolio return and exit-policy assumptions.
- `simulated_trades.csv`: each selected trade, selected exit policy, active
  target/first scale price and `exit_legs_json` with each leg's fraction, IST
  exit time, raw price, fill and reason.
- `qualified_candidate_trades.csv`: independent simulation of every qualifying
  candidate; useful for diagnostics, not all simultaneously investable.
- `diagnostic_breakdowns.csv`: includes exit reason and exit-policy dimensions.
- `paper_portfolio_fills.csv`: whole-share outcomes after integer tranche
  allocation and ₹1,000 capital/risk constraints.

Do not choose a winner on the same 14-session development sample used to design
the exits. Tune on an earlier period, freeze the parameters, then evaluate on a
later untouched period with walk-forward validation. The strategy-health gate
requires adequate sessions and completed trades, positive net expectancy,
profit factor of at least 1.20 and positive selection lift. Passing that gate
is not, by itself, approval for live alerts.
