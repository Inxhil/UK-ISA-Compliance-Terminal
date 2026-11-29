
# UK Stocks & Shares ISA — Command Centre & Handbook · v0.3

A local, dark-mode, Bloomberg-style terminal for managing a UK Stocks & Shares ISA against **your own written handbook**.
Free data only (Twelve Data / Finnhub free tiers if you add keys, Yahoo Finance always, Bank of England for the gilt yield).
Nothing leaves your machine except ticker symbols and the search text you type.
> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> It turns rules *you* wrote into flags and arithmetic. It does not know your circumstances.

> **Looking for v0.2?** v0.3 is the main version. v0.2 is kept on the [`v0.2` branch](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/tree/v0.2) — [download the zip](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/archive/refs/heads/v0.2.zip) or `git clone --branch v0.2 https://github.com/Inxhil/UK-ISA-Compliance-Terminal.git`. It receives bug fixes but no new features (see [SECURITY.md](SECURITY.md)). Note: v0.2 keeps its sample `config.yaml` and `data/*.csv` as *tracked* files, so if you use it with real figures, git-ignore those files first.

## Why I built this

I manage my own Stocks & Shares ISA and wanted my investment rules written down
and enforced, not kept in my head. This terminal turns a plain-English handbook
into automated checks: allowance tracking, tax alerts, concentration limits and
a monthly buy plan, all explained at the level the user chooses.

Built by me as a second-year Business Management student at the University of
Surrey, using AI-assisted development (Claude) for much of the code. I designed
the features, the rules and the architecture, tested it against live data, and
made privacy a priority: API keys stay local and are never logged or displayed.
(Screenshots and a demo video below)


## What it looks like (v0.3)

All screenshots use the built-in **fictional sample portfolio in DEMO mode** (hence the `FEED: DEMO` badge) — none of it is real data.

**Command Desk** — prioritised signals, each citing the handbook rule that fired; select one to see *why*. The buy plan on the right never sells.

![Command Desk](docs/screenshots/1-command-desk.png)

**Tear-sheet chart** — Unicode half-block candles, SMA overlays and a volume histogram. Hover (or `←` `→`) to scrub; the readout strip stays fixed above the chart.

![Tear-sheet candlesticks with crosshair](docs/screenshots/2-tearsheet-candles.png)

**Weekly candles and `% vs benchmark`** — rebased to 0% at the left edge, so relative performance is obvious.

![Weekly candles, normalised against a benchmark](docs/screenshots/3-benchmark-weekly.png)

**Macro Shock Simulator** (`s`) — market × beta, sector shocks through look-through weights, and a GBP/USD swing applied to look-through USD exposure, evaluated against *your* handbook: the §2 tolerance, `R-DD-01` tiers (exact £ released), drift and caps.

![Macro Shock Simulator](docs/screenshots/4-macro-shock-simulator.png)

**Quick trade** (`+`) — previews the exact change before anything is written; files are updated atomically with `.bak` backups.

![Quick trade modal](docs/screenshots/5-quick-trade.png)

**Beginner level** — the same numbers in plain English, with a "What this means" line under every signal and a visual allowance bar.

![Beginner view](docs/screenshots/6-beginner-view.png)

### Earlier demo (v0.2 recording)

https://github.com/user-attachments/assets/162677ce-b5cd-4fb9-90aa-af23cdb92f30


<img width="1902" height="988" alt="DEMO PIC FIRST" src="https://github.com/user-attachments/assets/f80b067c-20c6-4b20-b422-1bdac0b1cc6c" />

<img width="1911" height="989" alt="DEMO PIC 1" src="https://github.com/user-attachments/assets/58115402-4586-486f-83b3-203cb46c4210" />

<img width="1916" height="993" alt="DEMO PIC 2" src="https://github.com/user-attachments/assets/964253cf-09c3-473d-b593-784f7f10035a" />

<img width="1919" height="995" alt="DEMO PIC 3" src="https://github.com/user-attachments/assets/9c2ff155-da47-4621-a70a-dcaff6e3ac72" />


## Quick start

**1. Install Python 3.11 or newer** from [python.org](https://www.python.org/downloads/).
On Windows, tick **"Add Python to PATH"** during installation.

**2. Download this project.** Click the green **Code** button above → **Download ZIP**,
then unzip it. (Or, if you use git: `git clone https://github.com/Inxhil/UK-ISA-Compliance-Terminal.git`)

**3. Open a terminal in the project folder.** On Windows, open the unzipped folder,
right-click inside it and choose **Open in Terminal**. Make the window large
(at least 150 × 40 characters; it adapts down to 30 rows). Windows Terminal is recommended for full colour.

**4. Install and run:**

```bash
cd isa-terminal
pip install -r requirements.txt
python terminal.py --demo     # try it first with sample data, no internet or keys needed
```

**5. Set it up for your own ISA (optional):**

```bash
python setup_isa.py           # guided wizard: your holdings (checked against live prices), level, allowance, monthly amount, API keys
python terminal.py            # run with live market data
```

The wizard creates **your own** `config.yaml`, `data/*.csv` and `.env` — they are git-ignored and never committed. Until you run it,
the app shows a fictional sample portfolio labelled **SAMPLE DATA**, and it refuses to write into those sample files.
API keys are optional: the app works with free Yahoo Finance data without them.
Press `?` inside the app for help, or `q` to quit.

### All commands

```bash
python terminal.py --level beginner   # override the saved experience level for one run
python terminal.py --snapshot         # print the weekly memo and exit
python terminal.py --doctor           # offline health check: config, data files, keys (names only), git privacy
python terminal.py --migrate          # upgrade an older config.yaml to the current layout (keeps comments, writes a .bak)
python -m pytest -q                   # run the 900+ offline tests
```

## Editing your handbook

Your rules live in `isa-terminal/handbook.md`. It has two parts:

- **§0 Machine-readable rules:** the fenced `yaml handbook-rules` block. These
  numbers drive every signal in the terminal.
- **§1–10 Your written policy:** philosophy, risk tolerance and step-by-step
  routines. This is prose for you; the app displays it but doesn't parse it.

**To change a rule:**

1. Open `handbook.md` in any text editor (Notepad, VS Code…).
2. Find the setting in the §0 block and change the number. For example, to lower
   the single-holding cap from 15% to 10%:
   ```yaml
   position:
     max_single_position_pct: 10   # was 15
   ```
3. Save the file, then press **`r`** in the terminal. Signals update immediately.

**Common settings to personalise:**

| Setting | What it controls |
|---|---|
| `position.max_single_position_pct` | Largest % any one holding can be |
| `position.max_sector_pct` | Sector concentration cap (looks inside ETFs) |
| `analyst.min_upside_pct` | Analyst upside needed before suggesting you add more |
| `costs.max_ocf_pct_passive` | Highest fee you'll accept on index funds |
| `cash.reserve_target_pct` | How much cash to keep uninvested |
| `tax.alert_days` | When allowance-deadline warnings start |
| `risk.max_drawdown_pct` | Your §2 tolerance: the Macro Shock Simulator checks every scenario against it |
| `freshness.max_age_days` | How old hand-maintained fund data (sector mix, USD exposure) may get before it is flagged |

Each section is tagged with its rule IDs (e.g. `R-CAP-01`). These are the IDs shown
in Advanced mode, so you can trace any signal back to the line that caused it.

**Tips**
- Keep the indentation exactly as it is. YAML is sensitive to spaces.
- Save a copy of `handbook.md` before big changes.
- Target weights for each holding are set in `config.yaml` (the setup wizard fills them in), not the handbook.

The roadmap below shows planned work towards v1.0 (subject to change).

## Roadmap

### v0.3 — shipped
- [x] **Expanded setup wizard:** a guided portfolio builder — holdings across ISA / Lifetime ISA / GIA by share count or £ value, live ticker checks (`VUAG` → `VUAG.L`, pence/pounds scaling), an optional cost basis in an ISA (required in a GIA), a running allocation total and atomic, backed-up writes.
- [x] **Scenario & Stress Testing:** the Macro Shock Simulator (`s`) — configurable market, sector and GBP/USD shocks with historical presets, evaluated against your handbook risk caps (shipped as a modal rather than a pane).
- [x] **UK data resilience:** per-provider circuit breakers (HTTP 429 → 5-minute cooldown), batched Twelve Data history, a SQLite price-bar cache and instant paint from cache, with a `FEED:` status badge.
- [x] **GitHub Actions CI:** offline `pytest` on Python 3.11 – 3.13 on every push and pull request (moved up from v0.4).
- [x] **Also shipped:** a new interactive chart, the quick-trade modal with an append-only trade ledger and decision journal, `--doctor`, versioned config with `--migrate`, and personal files kept out of git.

### Still planned (carried over from the original v0.3 list)
- [ ] **Smarter broker import:** offer to add unmapped instruments to the
  watchlist, treat return-of-capital as a cost-basis reduction, and support spin-offs.
- [ ] **HMRC Tax-Year & Audit Exports (`--export`):** Generate formatted PDF/Excel (`.xlsx`) end-of-year packs covering ISA/LISA allowance utilisation, Section 104 CGT disposal schedules, and a timestamped log of handbook rule breaches.
- [ ] **HMRC CGT Matching Rules:** Extend Bed & ISA calculations beyond Section 104 average cost to model **same-day** and **30-day ("bed and breakfasting")** share identification rules.
- [ ] **UK RNS / LSE News Fallback:** Add a keyless RSS/RNS parser for UK-listed equities so `.L` company catalysts do not rely solely on `yfinance`.
- [ ] **Expanded Broker Adapters:** Add CSV import support for **AJ Bell**, **Interactive Investor (ii)**, and **Freetrade**, alongside automated ISIN-to-ticker validation.

### v0.4 — Historical Attribution, Persistence & Production Hardening
- [ ] **SQLite Audit Ledger:** Optional migration from flat CSVs to a local SQLite database to track daily historical NAV, time-weighted return (TWRR) vs. FTSE All-World / S&P 500 benchmarks, and a full rebalance audit trail. *(v0.3 already adds a SQLite price-bar cache and an append-only `trades.csv`; this item is the daily NAV / TWRR audit history.)*
- [ ] **Multi-Wrapper Support (2027/28 Rules):** Add support for **Junior ISAs (JISA)**, **SIPP** contribution allowances, and upcoming April 2027 UK ISA rule changes.
- [ ] **Packaging:** `pyproject.toml` for one-command `pipx` installation (the CI half of the original item shipped in v0.3).
- [ ] **Optional Local LLM Co-Pilot (Ollama):** Opt-in local model mode for Pane 4 narrative summaries while preserving the zero-API deterministic rule engine as the default and keeping all holdings strictly offline.


## What's new in v0.3

| | |
|---|---|
| **Macro Shock Simulator** (`s`) | Deterministic 3-layer stress test: market shock × beta · incremental sector shocks through look-through weights · GBP/USD swing applied to look-through **USD exposure** (so an unhedged GBP-quoted S&P 500 ETF cushions a sterling sell-off). One-click presets (2020 COVID Crash · 2022 Tech & Rate Shock · 2022 UK Mini-Budget GBP Drop) plus custom inputs. Output is a **rule evaluation**: does the loss breach your §2 tolerance, which `R-DD-01` tiers trigger and the exact £ of reserve they release, post-shock drift and `R-CAP` limits. |
| **New tear-sheet chart** | High-resolution Unicode candles (`▀ ▄ █` bodies, `│` wicks), **Candle / Line / Area**, `1W · 1M · 6M · 1Y · 5Y`, weekly-candle aggregation, overlays (SMA50/200, EMA20, Bollinger, volume, your average cost, 5-year average `R-VAL-02`, mean analyst target `R-UPS-01`) and a **% vs benchmark** mode. Hover or `←`/`→` scrub with a fixed readout strip: `Date │ O/H/L/C │ Period % │ Vol`. |
| **Quick trade modal** (`+`) | Log a buy, sell, deposit or withdrawal. Previews the exact change first (average cost, cash, allowance used, flexible-ISA credit, GIA realised gain), then writes `holdings.csv`, `contributions.csv`, an append-only `trades.csv` and a one-line-reason `journal.csv` **atomically**, with `.bak` backups. A deposit that would breach the £20,000 / £4,000 limit is a CRITICAL breach that needs an explicit tick — it is never capped silently. |
| **Setup wizard rebuilt** | A guided portfolio builder: holdings across ISA / LISA / GIA by **share count or £ value**, cost basis optional in an ISA (required in a GIA), **live ticker validation** (`VUAG` → `VUAG.L`, `GBp`/`GBP` scaling shown before saving), a running `Allocated: X% / 100%` total with the remainder offered to the cash sleeve, keys entered hidden and stored owner-only. |
| **Resilient feed** | Per-provider circuit breakers (HTTP 429 → 5-minute cooldown, persisted across restarts), batched Twelve Data history, a SQLite bar store with verified top-ups, and instant paint of the last-known screen from disk. The status ribbon shows `FEED: LIVE / COOLDOWN m:ss / FALLBACK / DEMO`; **a feed problem never changes your portfolio health score**. |
| **Privacy by construction** | Your `config.yaml` and `data/*.csv` are git-ignored; only fictional `*.example.*` files are committed. A fresh clone runs on them labelled **SAMPLE DATA** and the app refuses to write into them. |
| **Housekeeping** | `--doctor`, config schema versions + `--migrate`, fund-data freshness rule `R-DAT-01`, blank (unknown) ISA cost basis, a Trading 212 `Time (UTC)` header fix. |

## Keys — panes `1-5`/`F1-F5`, `[` `]`

`r` refresh · `a` auto · `l` level · `f` filter · `t` timeframe · `/` search · `o` sort/open · `m` cash · `c` co-pilot · `?` help · `q` quit ·
**new:** `s` stress test · `+` log a trade · `g` chart type · `w` weekly candles · `v` volume · `n` % vs benchmark · `x` focus chart · `←` `→` scrub · `Esc` close/leave.
Every modal closes with `Esc` and moves focus with `Tab`.

| Pane | What it shows |
|---|---|
| **1 Command Desk** | Prioritised **Terminal Signals** (`ACCUMULATE - Underweight & >15% Analyst Upside`, `TRIM WARNING - Exceeds 15% Handbook Cap`, `TAX ALERT - £7,500 Allowance Expiring in 138 days`, `BED & ISA …`, `DEPLOY RESERVE …`, `DATA NOTICE …`). Select one to see *why*. Beside it: this month's exact-£ **buy plan (no selling)** and the ISA ledger. |
| **2 Watchlist · Analysts** | All 20 names with sleeve pills: price (GBP), day %, consensus, target, upside, yield, valuation, trend, weight vs target, top signal. |
| **3 Tear-sheet** | The chart above, analyst target range & rating distribution, fundamentals, **annual tax-free dividend income**, news, and the ISA Impact Simulator. Search bar + Save button for unlisted tickers. |
| **4 Handbook · Co-Pilot** | `handbook.md` rendered, plus a local rule-based co-pilot (`health`, `memo`, `tax`, `buy 750`, `explain NVDA`, `sim VUAG.L 2000`, `stress covid`, `prompt`). Wording follows your level. |
| **5 News · Catalysts** | Company + macro headlines with source, relative time, summary, ticker badges and a clickable link. Only `http(s)` links ever open. |

### Experience levels
Levels change **wording and density, never numbers** (`l`, or click the badge). Beginner: plain English, no jargon or rule IDs, no overlay row, a visual £20,000 bar. Intermediate: yield / forward P/E / analyst view, one-line rule summaries. Advanced: the full density, raw rule IDs, `GBp` unit audit, the factor maths in the simulator.

## Macro Shock Simulator — what it does and does not do

Per holding: `R = (1 + market × β) × (1 + Σ sector weight × sector shock) × (1 + (1/(1+dFX) − 1) × USD weight) − 1`; cash is not shocked.
`β` is the provider's (or your `beta:` in config) and **defaults to 1.0 and is flagged** when missing; `dFX` is the % change of GBPUSD (USD per £1), so a falling pound *raises* the sterling value of USD assets.
USD weight comes from `usd_exposure_pct` on your ETFs/trusts (approximate — **refresh them from the factsheet**), or 100% for a stock quoted in `USD`; unknown exposure is listed, not guessed.
Presets live in `config.yaml` → `stress.presets` and are **rounded, illustrative approximations from memory, not exact historical data** — edit freely.
Limits: only the ISA is shocked (a GIA is outside the wrapper); only USD is modelled as a foreign currency; a UK-listed stock counts as 0% USD even if its revenues are in dollars; provider betas are measured against different indices; the loss is measured from today's value, not from a past peak; layers combine multiplicatively so the three layer figures differ from the total by an interaction term (reported).

## Personal files vs shipped examples

| Committed (fictional) | Yours (git-ignored) |
|---|---|
| `config.example.yaml`, `data/holdings.example.csv`, `data/contributions.example.csv`, `.env.example` | `config.yaml`, `data/holdings.csv`, `data/contributions.csv`, `data/trades.csv`, `data/journal.csv`, `.env` |

`python setup_isa.py` creates your copies from the examples. Without them the app shows the examples labelled **SAMPLE DATA** and writes nothing.
`python terminal.py --doctor` checks the ignore rules (and fails if a personal file is *tracked*). If you ever tracked them: `git rm --cached <file>` and commit — and if real numbers were once pushed, removing them from the latest commit does **not** remove them from history.
If the project lives in a repo **subfolder**, copy `repo_root_files/.github/` to the repository root so CI runs (GitHub only reads workflows there).

## Data sources — what actually works on the free tiers (verified live, Nov 2026)

| Need | Source | Notes |
|---|---|---|
| US quotes | Finnhub `/quote` | real-time, 60 calls/min |
| US daily history | Twelve Data `/time_series` | 1 credit per symbol, **batched** into one request; no dividends column → yield from Finnhub |
| FX (`GBPUSD=X`) | Twelve Data forex | falls back to Yahoo |
| **LSE (`.L`) quotes & history** | **yfinance** | Twelve Data's free plan refuses LSE; the chain spends one credit to find out, remembers it for 24 h, and auto-detects a paid plan |
| Analyst consensus (US) | Finnhub `/stock/recommendation` | |
| Price targets | yfinance | Finnhub's `/price-target` is premium |
| News | Finnhub `/company-news` + `/news` · yfinance for UK names | |
| UK 10Y gilt | Bank of England IADB `IUDMNPY` | keyless |
| Symbol search | Finnhub `/search` | |

Twelve Data's free tier is **8 credits/minute, 800/day** (batching cuts requests and retry loops, not credits). A persisted budget is spent on held positions first; a 429 trips that provider's breaker for 5 minutes instead of looping. Bars are stored in `.cache/bars.sqlite3`; a one-month top-up is merged only when it overlaps what is stored, otherwise (and at least weekly) the history is refetched in full.

## Configuration

* **`.env`** (git-ignored, mode 600) — `TWELVEDATA_API_KEY`, `FINNHUB_API_KEY`. Both optional; keys travel in HTTP headers only and are never logged.
* **`config.yaml`** — accounts (`SS_ISA`/`LISA`/`GIA`, which ISAs are *flexible*), the 20-ticker watchlist with `sleeve:` tags, target weights (must sum to 100 with `cash_target_pct`), per-fund `look_through`, **`usd_exposure_pct`** and **`factsheet_as_of`**, `stress.presets`, `chart.benchmark`, `profile.fractional_shares` (false = whole-share buy plans, which report leftover cash), `ui.experience_level`.
* **`handbook.md`** — the policy. Only the fenced `yaml handbook-rules` block is machine-read; v0.3 adds `risk.max_drawdown_pct` (your §2 tolerance) and `freshness.max_age_days`. Edit a number, press `r`, signals change.
* Edits made by the app are line-based and comment-preserving, validated, atomic and keep a `.bak`.

## How it fits together

```
handbook.md ──(handbook-rules)──┐
config.yaml ── accounts · universe · targets · stress · ui ──┤
data/*.csv ── holdings · contributions · trades · journal ────┤
.env ── optional API keys                                      ▼
providers.py (TD · FH · Stooq, parsers) + breaker.py ─► market_intel.py ─► barstore.py (SQLite) ─► analyst_screener ─► portfolio ─► recommender ─► desk ─► terminal.py
                                                                          stress_test.py · trade_log.py · charting.py · literacy.py (levels) · income.py · freshness.py · copilot.py
```

## ISA rules modelled (2026/27) — see `CLAUDE.md` §1
Tax year 6 Apr 2026 – 5 Apr 2027; deadline = 00:00 London on 6 April (BST-aware, computed in UTC to avoid DST drift); £20,000
unified allowance; £4,000 LISA sub-limit *inside* it (bonus never counts); flexible-ISA replacement (same tax year, flexible accounts
only, per account); transfers aren't subscriptions; Bed & ISA = subscription + CGT disposal against the £3,000 exempt amount
(Section 104 average cost). Not modelled: same-day/30-day CGT matching, Cash-ISA-only limit changes from April 2027, JISA.

## Currency handling — see `CLAUDE.md` §2
`GBp`/`GBX` ÷ 100, `GBP` as-is (case-sensitive; never inferred from `.L`), USD→GBP = `USD / GBPUSD=X`, indices & FX are points/rates,
unknown codes are refused not guessed, analyst targets are unit-reconciled against price, a 100× price jump between refreshes is
rejected, and yield comes from dividend history (or Finnhub), never from Yahoo's unit-unreliable fields.

## Importing broker CSVs (beta)

```bash
python -m engine.broker_import --broker t212 --account T212_ISA export.csv          # dry run: shows what would change
python -m engine.broker_import --broker hl   --account HL_ISA   export.csv --write  # backs up, then writes
```

Parsers for Trading 212, Hargreaves Lansdown and Vanguard UK match columns by
header name and **fail loudly**, listing the headers they found, so a format
mismatch never imports bad data silently.

Trading 212 has now been verified against a real 12-month export (559 transactions, Nov 2026).
Known gaps: spin-offs are skipped with a warning, and "return of capital"
distributions are currently treated as dividends. Hargreaves Lansdown and
Vanguard UK parsers are not yet verified against real exports.


## Known limits (read these)
* **Valuation vs 5-year average** is *price* vs its own 5-year mean price, not a P/E comparison (no free historical-earnings source).
* **UK company news** depends on yfinance's news endpoint; on networks that block it the UK names show no headlines (US names and macro still work). Finnhub article links are Finnhub redirect URLs that forward to the publisher.
* The **Stooq** fallback is keyless and states no currency, so it can only supply a price when a currency is already known from an earlier source; it could not be reached from my test environment, so it is covered by parser tests only.
* Dividend income is a **trailing-12-month projection**, not a forecast. Accumulating funds are shown as reinvested, not cash.
* `ISIN`s in `config.yaml` are included only where I'm certain; check before relying on them for imports.
* Tests are offline by default; `RUN_LIVE=1 python -m pytest -q tests/test_live_smoke.py` exercises the real providers with your keys.
* **1W** is the last five *daily* candles: the free feeds have no intraday history.
* Candle wicks are drawn with `│`, so their ends are quantised to a whole terminal row; bodies use half-rows.
* The chart's **average-cost line** for a USD-quoted holding is your £ cost × today's GBP/USD (marked `≈`), not your purchase-date rate.
* `look_through`, `usd_exposure_pct` and `ter_pct` are **approximate and hand-maintained**; `R-DAT-01` tells you when they are stale.
* **GIA sales logged in the trade modal** show the Section 104 gain but do not update `cgt.realised_gains_ytd_gbp` (handbook §8) — you do that.

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> It turns rules *you* wrote into flags and arithmetic. It does not know your circumstances.
