# CLAUDE.md

This file guides Claude Code (claude.ai/code) when it works in this repository.

## Project Overview

**liq-pref** (package `liquidation-preference-waterfall`, v1.0.0) is a pure-stdlib
Python library and CLI. It models how exit proceeds are split among share classes and
individual investors. It covers stacked liquidation preferences, participating and
non-participating preferred, participation caps, options and warrants with exercise
prices, priority groups, and conversion decisions.

## Layout

- `liquidation_waterfall/core.py`: `PreferenceType` (COMMON, NON_PARTICIPATING,
  PARTICIPATING, WARRANT, OPTION), `AntiDilutionType`, `InvestorHolding`, `ShareClass`
  and `WaterfallCalculator`. `calculate_distribution(exit_value, conversion_algorithm)`
  runs the waterfall. The conversion algorithms are `nash` (the default), `heuristic`,
  `individual` and `collective`.
- `liquidation_waterfall/parser.py`: `parse_cap_table_csv()` detects which of two CSV
  formats it was given:
  - Class format: `Share Class,Stack Order,# Shares,Price,LPMultiple,Participation,Convertible,Participation Cap,AD Type[,Exercise Price]`
  - Investor format: the class format with a leading `Investor` column. Rows are
    grouped into classes that carry `InvestorHolding`s.
  - `parse_cap_table_dict()` reads the same data from Python dicts.
- `liquidation_waterfall/formatters.py`: plain-text reports. These are the cap table
  summary, the waterfall, conversion, detailed and investor analyses, the investor
  detail and the investor summary report.
- `liquidation_waterfall/scenario.py` and `scenario_report.py`: new-round modeling.
  `apply_new_round(calculator, NewRoundTerms)` returns a post-round calculator with
  anti-dilution applied. `build_investor_scenario()` compares one investor's payouts
  before and after, and `render_text`/`render_csv`/`render_svg`/`render_html` format it.
- `liquidation_waterfall/solver.py`: reverse assessment. `solve_exit_for_payout()` and
  `solve_exit_for_moic()` find the minimum exit at which an investor reaches a target
  payout or MOIC (grid scan, then bisection, so non-monotonic payouts are handled) and
  return a `SolveResult`.
- `cli.py`: argparse front end. It is also exposed as the `lpw` console script.
- `doc/`: design notes, namely `LPW.md`, `WATERFALL_LOGIC.md`,
  `PARTICIPATION_CAP_LOGIC.md` and `PRIORITY_GROUPS.md`.
- `tests/`: unittest-style test cases, run with pytest. `test_fixtures.py` holds the
  shared fixtures.
- Sample cap tables: `simple_captable.csv`, `sbda.csv`, `captable-3.csv` and `sq.csv`
  (untracked) use the class format. `inv.csv` (untracked, real data) uses the investor
  format. `captable.csv` and `captable_lpw_format.csv` use legacy formats.

## Commands

```bash
python cli.py simple_captable.csv --exit-values 5M 25M 50M 100M
python cli.py inv.csv --exit-values 50M --report-by investors [--investor-detail | --investor-summary] [--full-names]
python cli.py inv.csv --investor "Acme Ventures" --round-amount 5M --pre-money 20M --investor-amount 1M [--format text|csv|html|chart --output PATH]
python cli.py investors.csv --investor "Acme Ventures" --target-moic 3 [--invested 1.5M] [--tolerance 1000] [--round-amount 5M --pre-money 20M ...]
# other flags: --summary, --detailed, --conversion-only, --conversion-algorithm {nash,heuristic,individual,collective}
```

Tests (there is no `tests/__init__.py`, so the test files' relative imports need importlib mode):

```bash
python -m pytest -q --import-mode=importlib tests
```

## Environment notes

- `.python-version` pins 3.15 (Homebrew), and `pyproject.toml` declares `>=3.8` with no
  dependencies. Create the venv with `uv venv --python 3.15 .venv`. pytest is the only
  dev dependency.

## Known state (as of 2026-12-18)

The suite has 24 failures and 196 passes. The same 24 tests also fail at commits
`17af77e`, `a18462b` and `0decbfd`, so they reflect long-standing drift, not a recent
regression:

- `tests/test_cli.py` hard-codes the old checkout path `/Users/andrei/Developer/Python/liq-pref`.
- The formatter tests expect `$5M`-style headers and other strings the formatters no
  longer produce.
- **A real output bug:** the waterfall table misaligns its columns. Rows print as
  `$1.00       M$      1.14M`, so the `M` suffix is detached and there is no gap
  between columns. See `format_waterfall_analysis`.
- `test_core` expects 3 `PreferenceType`s, but WARRANT and OPTION were added later.
- `test_priority_groups::test_zero_multiple_edge_case` gives 111,111 where 100,000
  is expected. This may be a real logic issue, so check it before changing the test.
