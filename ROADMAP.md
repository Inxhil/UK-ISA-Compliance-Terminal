# Roadmap

*Where the UK ISA Command Centre is heading on the way to v1.0 · updated 30 November 2026 · draft for review*

This is a plan, not a promise. It is a one-person project, so most versions have **no dates**. There is one exception: the **2027/28 tax year starts on 6 April 2027**, and v0.4 is built around being ready for it.

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> It turns rules *you* wrote into flags and arithmetic. It does not know your circumstances.

## What you can rely on

- **Private.** Your holdings, balances and contributions stay on your computer, and the terminal version will keep it that way. Only ticker symbols and any search text you type go to the free data providers. Today the app needs no account and collects no analytics.
- **Free and open source today.** Running it costs nothing: no paid services are needed and API keys are optional. The code is released under the Apache-2.0 licence, and versions already released stay available under it.
- **Rules, not advice.** The app shows flags and arithmetic from *your* handbook. It never says "buy this".
- **Safe with your files.** Every save keeps a backup, and an upgrade never silently overwrites your data.
- **Works without a connection.** If the internet or a data provider fails, you see your last saved data, clearly labelled.

## At a glance

| Version | Status | In one line |
|---|---|---|
| 0.2 | Bug fixes only | The first public version, kept on its own branch |
| **0.3** | **Current** | Stress testing, a new chart, quick trade logging and a guided setup wizard |
| 0.3.1 | Next (mostly done) | Works properly on Windows and macOS; fixes found since release |
| 0.4 | Before 6 April 2027 | Ready for the new tax year, and a year-end pack |
| 0.5 | Planned | Your history over time, goals, and what fees cost you |
| 0.6 | Planned | Bring in your data from any broker |
| 0.7 | Planned | Easy install, browser mode, and easier rule editing |
| 0.8 | Planned | Groundwork for a graphical version |
| 0.9 | Planned | Release candidate: polish, security review, docs |
| 1.0 | Planned | Stable, installable in one step, proven across a real tax-year change |

---

## v0.3.1: Solid *(next, small)*

**Goal:** it works the same for everyone, whatever computer they use.

**You'll get**
- Proper support for **Windows and macOS**, tested automatically *(done: the full test suite now runs on Windows and macOS on every change)*. Running it on Windows found and fixed six real problems already on `main`: file saves on Windows with Python 3.11/3.12; `setup_isa.py --help`; `--doctor` and `--snapshot` crashing when their output is redirected on Windows; broker CSVs saved by Excel on Windows (Windows-1252) not importing; a leaked database handle that stopped a corrupt price cache being replaced on Windows; and `.env` permission checks that do not apply on Windows.
- **A first run that ends with a clean health check.** Today, after the wizard, `--doctor` can warn that the cash target in `config.yaml` differs from the handbook's reserve, and a wizard run with no internet leaves the cash target at 100%. The wizard will keep them in step, or explain the difference.
- A setup wizard that ends with **"Open the terminal now?"**, and a clear "Loading market data…" message on the first start.
- A **privacy-safe diagnostics** option: `--doctor --share` hides amounts so you can paste the result into a bug report. (Today `--doctor` prints how much allowance you have used.)
- A step-by-step [Getting started guide](docs/GETTING_STARTED.md) *(done)*.
- Tagged downloads on GitHub (Releases) with release notes.

**Housekeeping:** branch protection on `main`, a CI status badge, automatic dependency and code-scanning alerts (Dependabot and CodeQL, both free), `CONTRIBUTING.md` and a contributor licence agreement *(drafted)*, issue templates (including "my broker file did not import"), and a one-page `docs/ARCHITECTURE.md`.

<details><summary>Under the hood</summary>

- CI now runs on Ubuntu (Python 3.11–3.13), Windows (3.11 and 3.13) and macOS (3.13). The `.env` permission check is OS-aware: on Windows `--doctor` says it is not checked there instead of nagging about POSIX modes; the docs should still say plainly that `.env` relies on your user profile's permissions on Windows.
- Short retry around `os.replace` for files briefly locked by antivirus or sync tools.
- **Known issue being investigated:** on Windows, arrow-key scrubbing of the chart after hovering with the mouse is sometimes ignored. The test for it passes on Linux and macOS and is marked as an expected failure on Windows until the cause is found.
- **Done when:** the full suite is green on all three systems, and a clean install of wizard-then-terminal works on Windows.
</details>

## v0.4: The new tax year *(before 6 April 2027)*

**Goal:** be ready when the tax year changes, and make year-end easy.

**You'll get**
- **2027/28 rules confirmed.** They are carried forward today and clearly marked unconfirmed. Before April they are checked against official sources, and the announced lower Cash-ISA limit for under-65s is handled for anyone tracking a Cash ISA.
- **A smooth rollover on 6 April.** Your allowance, deadline countdown and signals switch to the new year at exactly the right moment, London time.
- **Rehearse the rollover:** run the app "as if" it were any date (`--as-of 2027-04-06`) and see exactly what changes before it happens.
- **A year-end checklist** that counts down what is still open before 5 April (unused allowance, a pending Bed & ISA, reserve deployment), from your own rules.
- **Smarter capital gains tax maths** for GIA sales: same-day and 30-day matching on top of today's pooled method. Gains are tracked automatically when you log a sale, instead of by hand.
- **A year-end pack** you can keep or hand to an adviser: spreadsheet-friendly CSV, a readable report you can print to PDF, and optional Excel. It is a supporting record for *your* files, not an HMRC document.
- **One-command install** with `pipx`.

<details><summary>Under the hood</summary>

- `TAX_YEAR_RULES[2027]` exists with `confirmed=False`; v0.4 sources and confirms every figure. Boundary tests: `2027-04-05` is 2026/27 and `2027-04-06` is 2027/28 in Europe/London.
- CGT: same-day and 30-day identification rules plus Section 104. The trade modal updates `cgt.realised_gains_ytd_gbp`.
- Exports: CSV, Markdown, self-contained HTML; `.xlsx` via the optional `openpyxl` extra. Text cells starting with `=`, `+`, `-` or `@` are escaped (spreadsheet formula injection). No PDF library: print the HTML report to PDF.
- `pyproject.toml` with optional extras.
- **If time runs short:** packaging slides; the tax work does not.
</details>

## v0.5: History, goals and costs

**Goal:** see how you are doing over time, not just today.

**You'll get**
- **Your portfolio's history:** a daily record of its value, and how it actually performed compared with a global-market benchmark (with money you added taken out of the maths).
- **An "as of" view:** look at your portfolio as it stood on any past date.
- **Returns that match your own timing** (money-weighted, XIRR) as well as the benchmark comparison, and **dividends received**, both read from your trade log.
- **Your own saved what-if scenarios** for the stress test, alongside the built-in historical ones.
- **A goal tracker:** set a target and a date, then see whether you are ahead or behind your *own* assumptions. It is a "what if", not a forecast.
- **A fees view:** what your fund and platform costs add up to, and what they might cost over 10 and 20 years.
- **Backup and restore** with one command, and a full export of all your data at any time.

<details><summary>Under the hood</summary>

- SQLite ledger: daily NAV snapshots (recorded on each run and by a scheduled `--snapshot --record`), time-weighted return, a rebalance audit trail. Migration from the CSV files is opt-in and reversible; CSV stays first-class.
- **Done when:** a year of snapshots round-trips through export and import with identical totals.
</details>

## v0.6: Bring in your data

**Goal:** get your real portfolio in without retyping it.

**You'll get**
- **Import from any broker's spreadsheet** by matching its columns once; the app remembers the mapping. Named brokers come as ready-made presets.
- **Import inside the setup wizard**, so a first-time user can load a broker file instead of typing holdings.
- **Clear trust labels** for each broker preset: *Verified* (tested on a real export), *Beta* (built from public documentation) or *Community* (contributed). Today only Trading 212 is Verified.
- **A safe-sharing tool:** `--anonymise` scrambles amounts, dates and names in a broker file but keeps its layout, so anyone can share a sample and help add a broker.
- **More brokers:** AJ Bell, Interactive Investor and Freetrade presets (Beta until real exports confirm them), plus ISIN checks, return of capital and spin-offs.
- **Fresher fund data:** a helper that reads a fund issuer's holdings or sector file instead of typing it by hand.
- **More UK news:** a keyless fallback for London-listed headlines.

<details><summary>Under the hood</summary>

- Generic mapper + `ALIASES` presets; the importer already fails loudly and lists the headers it saw, so an issue containing just a header row is enough to start an adapter.
- Look-through helper stamps `factsheet_as_of` for rule `R-DAT-01`. RNS/RSS parser is keyless.
- **Done when:** a new broker can be supported with a mapping file alone, no code change.
</details>

## v0.7: Easy to install, easy to use

**Goal:** someone who has never opened a terminal can still use it.

**You'll get**
- **Download-and-run installers** for Windows, macOS and Linux, with published checksums. (They are not code-signed, so expect a warning from the operating system; the guide explains why.)
- **Browser mode:** the same app in a browser tab, served only on your own computer.
- **A welcome checklist** inside the app on first run.
- **Rule templates and an in-app rule editor:** pick a starting handbook and change a rule without opening a text file. Templates are neutral examples to edit, not recommendations.
- **Accessibility and layout:** high-contrast and colour-blind-safe palettes, plus a layout for narrow windows.
- **Alerts:** deadline and drift warnings shown in the app and included in the weekly memo.
- **A weekly memo** saved to a file, with instructions for running it on a schedule.
- **Optional update notice** (off unless you turn it on): one request to GitHub for the latest version number, nothing about you.

<details><summary>Under the hood</summary>

- PyInstaller builds (still Python inside); `textual serve` bound to `127.0.0.1` only. The hosted `textual-web` service is deliberately not used, to keep the privacy promise.
</details>

## v0.8: Groundwork for a graphical version

**Goal:** make it possible to put a different front end on the same engine.

**You'll get**
- Cleaner internals and a documented, stable data format for the app's state.
- **Plug-ins** for data sources and broker importers, so adding one does not mean changing the core.
- **Experiments, clearly marked:** a graphical prototype, and an optional on-device AI helper that may only *rephrase numbers the rule engine already calculated* (off by default, nothing sent online).

<details><summary>Under the hood</summary>

- Split `engine/charting.py` (the one engine module that imports the UI library) into pure chart data and rendering. A typed, versioned JSON view of `DeskState`. The local AI helper uses plain HTTP to Ollama on `localhost`; no cloud SDK.
</details>

## v0.9: Release candidate

**You'll get:** a feature freeze, a documentation site with every rule ID explained, a security review, dependency auditing in CI, static checks (`ruff` and `mypy`), upgrade tests from every earlier version, and at least two months of daily use without a data-affecting bug.

## v1.0: Stable

v1.0 ships only when **all** of these are true:
- It installs in one step on Windows, macOS and Linux.
- Upgrading never loses data, and this is tested.
- It has been through a **real tax-year change** (April 2027).
- Each year's rules are reviewed against a written checklist.
- Its privacy promises hold on every supported system, and tests prove it.

---

## After 1.0 *(ideas, not commitments)*

Bigger ideas (a Learn section, new ISA-layer features, quality-of-life extras and a possible module-based "UK wealth terminal") are written up as concept briefs in [`docs/concepts`](docs/concepts/README.md). Nothing there is scheduled.

- **A graphical desktop version** alongside the terminal one. The terminal version stays as the "classic" line, supported the way v0.2 is now (bug fixes, no new features). It starts only when real users say they cannot use a terminal, the v0.8 groundwork is done, and there is time to look after both.
- **More currencies in the stress test** (EUR, JPY) beyond sterling/dollar.
- **Households:** separate profiles, so a couple can each track their own allowance.
- **Dividend calendar** and income planner.
- **Lifetime/Junior ISA** depth. **SIPP** only after a separate tax review: it is a different set of rules.
- **Encrypted storage** of personal files with a passphrase (optional).

**Not currently planned:** mobile apps, or any hosted service where your data lives on someone else's computer. Both would conflict with the privacy promise.

## FAQ

**Will upgrading break my data?** Not by design. Each upgrade has migration steps, makes backups, and is tested from earlier versions. Back up your files yourself anyway.

**Is v0.2 still available?** Yes, on the [`v0.2` branch](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/tree/v0.2). It receives bug fixes but no new features.

**Will it leave Python?** There is no plan to. The engine stays in Python; a graphical version, if built, would sit on top of the same engine.

**Can I help?** Yes. Issues and ideas are very welcome; code pull requests are by invitation while the contributor agreement is in place (see [CONTRIBUTING.md](CONTRIBUTING.md)). In particular:
- *Broker file not importing?* The app prints the column headers it saw. Open an issue with **just that header row**: no transactions, amounts or account details.
- *Spotted a tax-rule mistake?* Open an issue and cite the official source.
- *Security problem?* Please do not open a public issue; see [`SECURITY.md`](SECURITY.md).

---

<details><summary>For contributors: data sources, limits and dependencies</summary>

**Data sources**

| Need | Today | Weakness | Plan |
|---|---|---|---|
| London (`.L`) prices | yfinance (unofficial) | Single point of failure; Twelve Data's free plan refuses LSE | Provider plug-ins (v0.8); probe other free sources live before adopting one |
| US prices, FX, fundamentals, news | Twelve Data + Finnhub free tiers | 8 credits/min and 800/day on Twelve Data | Existing credit budget and circuit breakers |
| Intraday | none | 1W is the last five daily candles | Not planned (no free intraday feed) |
| Fund look-through | Hand-maintained | Goes stale | v0.6 helper |
| Broker exports | Trading 212 verified | Few real samples | v0.6 mapper, trust tiers, `--anonymise` |

**Dependencies policy:** new dependencies need a reason, must currently be free, and are optional extras wherever possible (imported lazily, with a clear message if missing). The app and the full test suite must work without them.

| Item | Decision |
|---|---|
| `.xlsx` export | Optional extra `openpyxl` (MIT, pure Python) with formula-injection escaping |
| PDF export | No PDF library; print the HTML report (ReportLab pulls in Pillow; WeasyPrint needs system libraries that are painful on Windows) |
| Local AI helper | Ollama on `localhost` over plain HTTP; no cloud SDK |

**Principles for changes:** every tax statement traces to a constant in `TAX_YEAR_RULES` or a handbook rule ID; all file writes are atomic with a backup and never touch `*.example.*` files; tests run offline; the engine stays UI-independent.
</details>
