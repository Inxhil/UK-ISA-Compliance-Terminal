# Concept: new features for the ISA layer

*Concept brief · drafted November 2026 · status: concept, not scheduled*

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> Everything below is a rule evaluation or an estimate, never an instruction.

## The idea

The ISA layer already tracks the allowance, the LISA bonus, flexible ISAs, Bed & ISA, drift, CGT (Section 104), dividends, benchmarks and a stress test. These additions use the same ingredients (your holdings, your trade log, five years of stored prices, the tax constants) to answer questions the app cannot answer today. Each is pure, offline-testable maths in the style of the existing engine.

## At a glance

| # | Idea | In one line | Effort | Likely version |
|---|---|---|---|---|
| A | **Wrapper X-ray / Bed & ISA optimiser** | Which GIA holdings to move into the ISA first, and what moving costs | Medium | 0.5 |
| B | **History replay** | What your actual 5-year history says about your caps and risk tolerance | Small-medium | 0.5 |
| C | **Friction ledger** | The stamp duty, FX and platform fees you actually paid | Small-medium | 0.5 |
| D | **Decision-journal review** | Reflect on which rules you followed or overrode, and what happened next | Medium | 0.6+ |
| E | **Real (inflation-adjusted) view** | Your pot after inflation | Small | 0.6 |
| F | **LISA lifecycle** | Age limits, bonus pacing and withdrawal-charge calculator | Small | 0.4-0.5 |
| G | **ISA transfer tracker** | A checklist for moving an ISA between providers | Small | 0.6 |
| H | **"Tax your wrappers saved"** | An estimated running total of tax avoided | Medium (estimate-heavy) | Later |

**Proposed priority:** A and B as the flagship pair, C as a quick win.

---

## A. Wrapper X-ray / Bed & ISA optimiser

**Problem:** the app tells you Bed & ISA exists, but not *which* holding to move first. Moving a GIA holding costs CGT on its gain, but shelters its future dividends.

**What it does**
- Shows every holding by wrapper (ISA, LISA, GIA) with its yield and unrealised gain.
- Ranks GIA holdings as Bed & ISA candidates: **cost to move now** (CGT after your remaining exempt amount) against **annual dividend tax avoided**, with a simple payback figure.
- Raises a proposed rule, **R-LOC-01**: *a high-yield holding sits in a taxable account while ISA allowance remains unused.*

**Needs**
- GIA cost basis (already required for GIA holdings).
- A tax band setting in `config.yaml` (stays on your machine).
- New constants in `TAX_YEAR_RULES`: dividend allowance and rates, CGT rates. **Each must be sourced and checked live before it is used.**
- Same-day and 30-day matching (planned for v0.4) so the CGT estimate is right.

**Risks:** estimates depend on assumptions about yield and bands, so the output is labelled as an estimate with its inputs visible. It must never read as "do this".

## B. History replay

**Problem:** the stress test is hypothetical ("what if markets fall 30%?"). It does not tell you what *actually* happened to a portfolio like yours.

**What it does**
- Uses the five years of prices already in the local bar store.
- Replays **today's holdings** through history: worst drawdown and when, against your `risk.max_drawdown_pct` tolerance; a drift timeline; how often your concentration cap would have been breached.
- Proposed rule **R-HIS-01**: *the replayed drawdown exceeded your stated tolerance.*

**Caveats shown on screen:** it applies today's weights to the past (not your real past holdings, until the v0.5 ledger can reconstruct them); hindsight and survivorship bias; it ignores the timing of your contributions.

**Effort:** small. The data is already stored and the drawdown arithmetic already exists in the stress-test path.

## C. Friction ledger

**Problem:** people know the headline fund fee but not what they have paid in total.

**What it does:** reads `trades.csv` and totals, per tax year and account: stamp duty on UK share purchases (most ETFs are exempt: rules to be verified and sourced), FX fees on foreign trades, dealing and custody fees from a small per-account fee schedule in `config.yaml`. Shows costs as £ and as a % of the portfolio, next to the existing OCF rule (R-OCF-01). Proposed rule **R-FRC-01**.

**Risks:** fee schedules are user-entered and brokers change them, so figures are labelled as based on the schedule you entered.

## D. Decision-journal review

**Problem:** the journal records *why* you traded, but nothing closes the loop.

**What it does:** lists signals you acted on or overrode (from `journal.csv` plus the rules that fired), then shows plain facts: what the position and the benchmark did over the next 30, 90 and 365 days. **No score and no verdict**, only the sample size and prompts for reflection, linked to a Learn lesson on behavioural biases.

**Risks:** small samples and hindsight bias, so it shows `n` prominently and avoids any "you were right or wrong" language.

## E. Real (inflation-adjusted) view

**What it does:** shows your portfolio and contributions in today's money using UK CPI (a keyless ONS series, **terms and format to be verified**), and links to the Learn lesson on inflation. Fits the planned history ledger.

## F. LISA lifecycle

**What it does:** tracks the Lifetime ISA's own rules: age limits for opening and paying in, bonus pacing across the year, and a withdrawal-charge calculator. All figures must come from official guidance and live in `TAX_YEAR_RULES`. **Verify before modelling.**

## G. ISA transfer tracker

**What it does:** a checklist for moving an ISA between providers: what stage it is at, time out of the market, and the rule about transferring current-year subscriptions in full (to be verified). Transfers are not subscriptions (already modelled), so the tracker complements that.

## H. "Tax your wrappers saved"

**What it does:** an optional, clearly-labelled estimate of the tax avoided because holdings sit in an ISA rather than a GIA (dividends, interest and gains). Motivating, but the most assumption-heavy item here, so it comes last and only if A proves the tax maths is trustworthy.

---

## Shared requirements

- **Tax constants:** every new figure is added to `TAX_YEAR_RULES` with an official source and a `confirmed` flag, and nothing is edited just to make a test pass.
- **Rules:** new rule IDs are added to `handbook.md` so signals can cite them. Defaults are neutral examples that the user edits.
- **Wording:** "estimate", "rule evaluation", "flag". Beginner text must pass the existing jargon test.
- **Privacy:** tax band and fee schedules stay in personal files (git-ignored).
- **Tests:** pure functions with golden examples; property tests where a rule has boundaries.

## Kill criteria (per idea)

- The needed tax rule cannot be confirmed from an official source.
- The maths needs inputs we cannot get without asking for sensitive data beyond what is already local.
- The output cannot be worded as an estimate without implying advice.
- Users who try it do not find it clearer than what they have today.
