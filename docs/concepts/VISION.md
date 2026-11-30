# Vision: from an ISA tool to a UK wealth terminal

*Concept brief · drafted November 2026 · status: concept, not scheduled*

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**

## The idea in one paragraph

Today the app helps one person run one tax wrapper (a Stocks & Shares ISA) against rules they wrote themselves. The vision is a **UK-focused personal-finance terminal built from modules** on one shared core: tax engine, data layer, rule engine, charts. ISA is the first module. Others follow in rings (GIA and CGT, pensions, net worth and cash flow, then possibly self-employed or director tax planning) and a **Learn** section runs through all of them. A **command bar** with function codes (`ISA`, `CGT`, `FX`, `NEWS AZN`) gives it the feel of a real terminal.

What makes it distinct is not breadth. It is **UK tax awareness, privacy by design, and rules you can read and change**. Generic terminals cannot match that, and cloud finance apps will not.

## Who it is for (assumption to confirm)

First: **UK self-directed investors**, including students and first-time ISA users, who want their own rules enforced and explained, and who care that their data stays on their own computer.
Later, possibly: people with a side business or a company who want tax planning (not accounting) alongside their investing.

## What it will not be

- **Not a trading platform:** no order execution, no broker connection.
- **Not a personal-recommendation service:** signals and estimates only.
- **Not hosted, in this edition:** the terminal edition never needs an account or a cloud service. A separate, strictly optional connected edition is studied under [Editions](#editions) below; it is not a feature of this one.
- **Not accounting or tax filing software, for now.** HMRC-recognised software and bookkeeping accuracy are a different league of risk.
- **Not mobile.**

## Shape: modules on one core

```
front ends        terminal (today)  ·  browser mode  ·  maybe a graphical app later
─────────────────────────────────────────────────────────────────────────────────
command bar + modules   ISA · GIA/CGT · Pensions · Net worth · Learn · (tax planning)
─────────────────────────────────────────────────────────────────────────────────────
core engine       tax rules (TAX_YEAR_RULES) · rule/handbook engine · portfolio maths · charts
data layer        provider plug-ins · cache · circuit breakers · local SQLite
personal files    config · holdings · trades · journal · .env   (never leave the machine)
```

**What a module provides:** commands (function codes), panes, rules with IDs, tax constants (with sources), Learn lessons, and tests. A module may not make a network call except through the data layer.

**What exists already:** the engine is UI-independent and `Desk` is a clean view layer. Roadmap v0.8 formalises the seam. Textual has a built-in command palette, so the command bar is a small spike, not a rebuild.

## Editions

The project could one day exist in two editions. **The local edition is the project; the connected edition is only a possibility.**

| | **Local edition** (today) | **Connected edition** (concept only) |
|---|---|---|
| Where your data lives | On your computer only | You choose: still local, or optionally synced |
| Account needed | Never | Only if you switch on an online feature |
| Works offline | Always | Local features always do |
| Status | The open-source terminal; stays first-class | A separate product, evaluated after v1.0 |

**Ground rules if a connected edition is ever built:**
- **Strictly opt-in and never required.** The local edition keeps every feature that works without a server, and is never degraded to push people towards another edition.
- **One shared core, not a copy.** Both editions would depend on the same engine library, so a tax-rule fix is made once. Copying the engine into a second codebase would mean fixing tax logic twice and risking the two disagreeing.
- **Cheapest benefits first, with no servers of ours:** end-to-end-encrypted sync of your personal files through storage you choose (your own cloud folder or a tool such as Syncthing), and encrypted backups. A hosted service would come last, if at all.
- **A hosted service is a different kind of project.** It brings UK GDPR duties (and possibly registration with the ICO), security and breach responsibilities, running costs, licensing for market data shown to many users, and a closer regulatory perimeter. It needs its own risk assessment and the gate below.

**Gate for any connected edition:** v1.0 shipped; evidence that users want it; a legal read (data protection and the FCA perimeter); a threat model; a data-licensing answer; and a cost model.

## The "business" direction (open on purpose)

We keep this slot open and score candidates when there is real user signal. **Provisional** scores, to be revisited:

| Candidate | User need | Stands out | Solo-feasible | Regulatory risk | Data cost | Reuses the core |
|---|---|---|---|---|---|---|
| **Sole-trader / director tax planner** (salary vs dividends, payments on account, thresholds) | Medium-high | High (UK-specific) | Medium | Medium (estimates only, no filing) | None | High |
| **Company cash-flow and runway planner** | Medium | Medium | Medium | Medium | None | Medium |
| **Markets and macro dashboard** (rates, FX, commodities, UK data) | Medium | Medium (others exist) | Medium | Low | Medium-high (free sources are fragile) | High |
| **Bookkeeping / invoicing / VAT filing** | High, but crowded | Low | Low | **High** (accuracy, recognised-software rules) | None | Low |

**Provisional view:** park accounting. Keep the tax planner and the markets dashboard as the two candidates, and decide after v0.4 ships. This table changes the moment someone shows evidence of what users actually want.

## Data and legal map

- **Today:** yfinance (London prices), Twelve Data and Finnhub free tiers, Bank of England (gilt yield), Stooq as a last resort. All of it is fetched **by each user's own computer**, which avoids most data-redistribution problems.
- **To probe live before relying on them** (terms and formats must be checked first): ONS (UK CPI and other macro series), Bank of England series, other official statistical sources.
- **Advice boundary:** the more personalised the output, the closer it gets to regulated activity. Keep the "signals, flags, estimates" wording, and take a proper legal read before any wide launch or monetisation.
- **Licence:** Apache-2.0 for released versions, which stay available under it. Contributions come in under the [CLA](../../CLA.md), which keeps licensing options open for new modules.

## Stage gates

| Gate | Must be true before we move on |
|---|---|
| **Concept → spike** | A written brief; v0.4 shipped (the April 2027 deadline comes first); a time-box and a question the spike must answer |
| **Spike → build** | The spike answered its question; v0.8 seam done (or the spike proves the module contract); sourced tax figures; a test plan; the licence/CLA position settled |
| **Build → release** | Tests green on Windows, macOS and Linux; docs; neutral wording checked; privacy claims tested |

## Kill criteria (write them down so we can honour them)

Stop and record the reason if any of these happens:
- A spike takes more than **twice** its estimate.
- A needed data source forbids this use, or needs a paid plan.
- The local edition would come to **depend on** a hosted service, or is degraded to favour another edition.
- Legal advice says the feature looks like regulated advice and cannot be reworded.
- The work puts the v0.4 tax-year deadline or the v1.0 criteria at risk.
- After a fair trial, nobody uses it.

## Have your say

This is a direction, not a decision, and it should be shaped by people who would actually use it. If you have a view on any of these, open an issue describing the problem you want solved (see [CONTRIBUTING.md](../../CONTRIBUTING.md)):

1. **Who is it for?** Is "UK self-directed investors" the right first audience?
2. **Which module would you use first:** GIA and CGT, pensions, net worth, Learn, or something else?
3. **What would make you trust a finance tool with your data?** What must it never do?
4. **Which "business" direction, if any, would be useful to you:** a tax planner for the self-employed, a company cash-flow planner, or a markets dashboard?
