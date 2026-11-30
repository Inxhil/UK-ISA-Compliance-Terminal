# Changelog

All notable changes. Format: [Keep a Changelog](https://keepachangelog.com/); versions follow `0.MINOR.PATCH` until v1.0.
*Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.*

> v0.2 remains available on the [`v0.2` branch](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/tree/v0.2); it gets bug fixes but no new features.

## [0.3.1] — 2026-11

### Added
- **The setup wizard offers to open the terminal** when it finishes (`Open the terminal now? [Y/n]`), and the first start on a brand-new install says why it is still loading.
- **The wizard offers to set the handbook's cash reserve to match your cash target** (`--sync-handbook` does the same in scripted use), so a fresh setup no longer ends with a `--doctor` warning. If no target weights could be set, it now says so and explains the 100% cash target.
- **`python terminal.py --doctor --share`** hides £ amounts and your home folder (it contains your account name) and adds OS and Python versions, so the output is safe to paste into a bug report.
- **F12 inside the app** shows the same privacy-safe diagnostics, with feed state and level, and `c` copies them to the clipboard.
- `docs/README.md`, a documentation hub linking every guide, policy and concept brief.
- Concept briefs in `docs/concepts/` (vision, Learn section, ISA-layer features, quality-of-life extras): ideas under study, nothing scheduled.
- CI on **Windows** (Python 3.11 and 3.13) and **macOS** (3.13) as well as Linux, with failures surfaced as annotations; `.gitattributes` keeps LF line endings in every checkout.
- `ROADMAP.md` (plain-English plan to v1.0) and `docs/GETTING_STARTED.md` (step-by-step install and first-run guide), both at the repository root.
- `CONTRIBUTING.md`, `CLA.md` (contributor licence agreement) and a pull-request template: issues and ideas welcome, code pull requests by invitation.
- Issue templates (bug report, broker file did not import, tax-rule correction), a CI badge and a links row at the top of the README.

### Fixed
- **A handbook saved with Windows (CRLF) line endings was silently ignored:** the rules block was not matched, so the defaults replaced every number you had written. Line endings are now normalised before parsing.
- **Windows:** every file the wizard or the trade modal wrote could crash on Windows with Python 3.11 or 3.12, because `atomic_write` called
  `os.fchmod`, which only exists there from Python 3.13. It now falls back to `os.chmod`.
- `python setup_isa.py --help` crashed with a traceback (an unescaped `%` in the `--remainder-to-cash` help text).
- Added regression tests (`tests/test_portability.py`) for both, and for `--help` on every command.
- **Windows:** `--doctor`, `--snapshot`, the setup wizard and the broker importer crashed with `UnicodeEncodeError` when their output was redirected or piped (Windows-1252 cannot encode the arrows and ticks they print). They now reopen stdout/stderr as UTF-8.
- **Windows:** broker CSVs saved by Excel as "CSV (Comma delimited)" (Windows-1252, so `£` is the byte 0xA3) are now read; anything that is neither UTF-8 nor Windows-1252 is refused with a clear message.
- **Windows:** a corrupt price-cache database could not be moved aside because a failed connection leaked its file handle; the handle is now closed.
- **Windows:** `--doctor` no longer checks POSIX permission bits on `.env`, which are meaningless there.
- Tests are now Windows-safe (explicit UTF-8, `os.devnull`, POSIX-only assertions skipped on Windows).

### Known issues
- **Windows: arrow-key scrubbing of the chart after hovering with the mouse is sometimes ignored.** It is intermittent: the same test passes on some CI runs and fails on others, and it passes on Linux and macOS. Hover scrubbing itself works. The test is marked as an expected failure on Windows so it cannot mislead, and finding the cause is a **priority fix for v0.4**.
- Privacy mode (hiding £ amounts on screen) is planned for v0.4: it needs one central money formatter first, because a half-working privacy mode would be worse than none.

## [0.3.0] — 2026-11

### Upgrading from v0.2 (read this first — your personal files change status)
`config.yaml` and `data/*.csv` used to be committed sample files; in v0.3 they are **personal and git-ignored**, and the fictional versions live
in `config.example.yaml` / `data/*.example.csv`. Merging the v0.3 commit deletes the tracked copies from your working tree, so:
1. **Back up** `config.yaml`, `data/holdings.csv`, `data/contributions.csv` (and `.env`) somewhere outside the repo.
2. Pull / merge v0.3.
3. **Restore** those files into place (they are now ignored by git, so they will never be staged again).
4. `python terminal.py --migrate` (adds `schema_version`, `stress`, `chart`, the new data paths; keeps your comments and values; writes a `.bak`).
5. Add `risk: {max_drawdown_pct: <your §2 number>}` and `freshness: {max_age_days: 120}` to the `handbook-rules` block in your `handbook.md`,
   `usd_exposure_pct` and `factsheet_as_of` to your ETFs/trusts, then run `python terminal.py --doctor`.
If real figures were ever committed to a public repo, deleting them in a new commit does not remove them from history.

### Added
- **Macro Shock Simulator** (`s`, `engine/stress_test.py`): deterministic three-layer stress test — market × beta, incremental sector
  shocks through look-through weights, and a GBP/USD swing applied to look-through USD exposure. Presets (2020 COVID, 2022 tech & rates,
  2022 UK Mini-Budget) live in `config.yaml`; custom inputs supported. Evaluates the §2 drawdown tolerance, `R-DD-01` tiers (pence-exact £
  released), post-shock drift and `R-CAP-01/02`/`R-REB-01`/`R-CSH-01`. Wording scales by experience level. Co-Pilot: `stress`.
- **Tear-sheet chart** (`engine/charting.py`, `ui_chart.py`): half-block candles with `│` wicks, line and area modes, `1W/1M/6M/1Y/5Y`,
  weekly aggregation (Mon open / max high / min low / Fri close), SMA50/200, EMA20, Bollinger, volume, average-cost / 5-year-average /
  analyst-target lines, `% vs benchmark` mode, hover + keyboard crosshair with a fixed readout strip, loading skeleton.
- **Quick trade modal** (`+`, `engine/trade_log.py`): buy / sell / deposit / withdraw with a previewed, atomic, backed-up write of
  `holdings.csv`, `contributions.csv`, an append-only `trades.csv` and a `journal.csv` (reason + handbook rule).
- **Setup wizard portfolio builder** (`setup_isa.py`, `engine/portfolio_builder.py`): ISA / LISA / GIA holdings by share count or £ value,
  live ticker validation (`VUAG` → `VUAG.L`, `GBp`/`GBP` scaling shown), optional ISA cost basis (required for GIA), running allocation total
  with remainder-to-cash, scripted flags for non-interactive use.
- **Feed resilience**: per-provider circuit breakers (429 → 5 min, persisted), batched Twelve Data history, SQLite bar store
  (`engine/barstore.py`) with overlap-verified top-ups, instant paint from disk (`Desk.refresh_cached`), `FEED:` status badge.
- **`--doctor`** offline health check, **config schema versions + `--migrate`**, rule **R-DAT-01** (stale hand-maintained fund data),
  `risk.max_drawdown_pct` and `freshness.max_age_days` in the handbook rules.
- Responsive layout: secondary panels collapse below 30 rows so nothing clips into the footer.
- CI workflow (`repo_root_files/.github/workflows/tests.yml`), this changelog.

### Changed
- **Personal files are now git-ignored** (`config.yaml`, `data/*.csv`, `.env`); the fictional `config.example.yaml` and `data/*.example.csv`
  are what is committed. A fresh clone runs on them labelled **SAMPLE DATA**, read-only.
- Portfolio **health score no longer includes data quality**; with no prices it is `n/a` instead of a low number.
- All wizard/app file writes are atomic (`.tmp` → `os.replace`) with `.bak`; `.env` is created owner-only (0600) before the swap.
- ISA/LISA holdings may have a blank `avg_cost_gbp` (unknown, shown `—`, excluded from P&L).
- `1W` added to the timeframes; `textual-plotext`/`plotext` are no longer needed.
- The `R-DD-01` signal reads the §2 tolerance from the handbook instead of a hard-coded `-35%`.

### Fixed
- Trading 212 export header `Time (UTC)` is recognised by `engine/broker_import.py`.
- Twelve Data series without a volume column (forex) report unknown volume, not 0.

### Known limits
See README → *Known limits*. Not modelled: same-day / 30-day CGT matching (the trade modal warns), Cash-ISA-only limit changes from April 2027.

## [0.2.0] — 2026-11
Provider chain (Twelve Data + Finnhub + yfinance/Stooq), News & Catalysts pane, 20-ticker universe with sleeves, on-demand search,
Beginner/Intermediate/Advanced levels, timeframe toggles, dividend-income projection, `setup_isa.py` wizard.

## [0.1.0] — 2026-11
Local Textual terminal, ISA allowance engine (2026/27, flexible-ISA netting, Bed & ISA), GBp/GBP normalisation, handbook-driven signals,
broker CSV importers, offline test suite.
