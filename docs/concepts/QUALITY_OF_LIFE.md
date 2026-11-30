# Concept: quality-of-life extras

*Concept brief · drafted November 2026 · status: concept, not scheduled*

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**

Small, practical features that a user would notice and appreciate. Ranked by value for effort, written from a user's seat, and all consistent with local-first and privacy. (Sixteen items; the last is a safety net rather than a convenience.) **Effort:** S = days, M = a week or two, L = longer.

## Top picks

The five with the best value for effort, from the point of view of someone using the app every month:

| # | Extra | Why a user wants it | Effort | Likely version |
|---|---|---|---|---|
| 1 | **Privacy mode** (`p` hides £ amounts) | Screen-share, screenshot or demo the app without exposing balances. Banking apps have it, and it suits a privacy-first tool. It also makes bug-report screenshots safe. Needs one central money formatter first: a half-working privacy mode would give false comfort. | M | 0.4 |
| 2 | **"Report a problem" key** that copies privacy-safe diagnostics | **Done in 0.3.1:** F12 shows version, OS, Python and feed state with amounts hidden, and `c` copies it. Pairs with `--doctor --share`. | S | 0.3.1 ✓ |
| 3 | **Undo for a trade-log entry** | A typo in the trade modal is stressful. Append a *reversing* entry (the ledger stays append-only) and show it clearly. | S-M | 0.4 |
| 4 | **Calendar export (.ics) of deadlines** | 5 April, LISA bonus dates, planned monthly investing. A local file you import into your own calendar; nothing goes online. | S | 0.4 |
| 5 | **"Since you last looked" digest on launch** | New signals, cleared signals, allowance used, biggest movers since the last session. The thing you actually want when you open it monthly. Needs the v0.5 snapshots. | M | 0.5 |

## More extras

| # | Extra | What it does | Effort | Likely version |
|---|---|---|---|---|
| 6 | **Command palette and function codes** | Jump to any ticker, rule, lesson or screen by typing (`ISA`, `CGT`, `NEWS AZN`). Textual has a command palette built in. | S (spike) | 0.5 |
| 7 | **Data sources screen** | Who served each price, cache age, quota remaining. Makes the `FEED:` badge self-explaining and helps with support. | S | 0.4 |
| 8 | **One-key backup, and automatic backup before a migrate or upgrade** | A zip of your personal files with a timestamp. Turns "back up first" from advice into a feature. | S | 0.5 |
| 9 | **Paste-in importer** | Copy a holdings table from a broker's web page and paste it into the app. Works for brokers with no CSV export. | M | 0.6 |
| 10 | **Handbook change history** | Records when you changed a rule and optionally why, linked to the decision journal. Answers "when did I change my cap?" | M | 0.5-0.6 |
| 11 | **Light theme, and accessibility themes** | A light option for bright rooms and projectors, plus high-contrast and colour-blind-safe palettes (already planned). | S-M | 0.7 |
| 12 | **Local alerts at launch**, and a monthly pay-day routine | At start-up, show drift and deadline warnings and "it is investing day: your plan says £X". No background process and no network. | M | 0.7 |
| 13 | **Guided tour on demo data** | A first-run walkthrough that teaches the screens using the fictional portfolio. Pairs with the welcome checklist. | S-M | 0.7 |
| 14 | **Dividend calendar** | Expected pay dates and amounts across holdings. | M | Later |
| 15 | **`--json` output and a shell-prompt snippet** | For power users: allowance remaining in your prompt or a script. Falls out of the v0.8 data-format work. | S | 0.8 |
| 16 | **Tax-rules freshness banner** | Shows "tax rules verified up to: <date>" and a prominent notice when the current tax year's figures are still unconfirmed or have not been reviewed for a long time. A safety net so the app can never silently run on stale rules, even if updates slow down. | S | 0.4 |

## Principles for any extra

- **Opt-in for anything that touches the network**, and never with personal data in the request.
- **No background processes.** The app does things when you open it.
- **Every write is atomic with a backup**, as everywhere else.
- **Works the same on Windows, macOS and Linux**, now that CI covers all three.

## Process

An extra becomes real when someone files an issue explaining the problem it solves (not just the feature). Small items (S) can be added to the next patch release once their behaviour is written down and tested.
