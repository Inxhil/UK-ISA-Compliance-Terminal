# Concept: a built-in Learn section

*Concept brief · drafted November 2026 · status: concept, not scheduled*

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> Lessons are general education, not personal recommendations.

## The problem

New investors meet jargon the moment they open a tool: "concentration limit", "look-through", "GBp", "drawdown". The Beginner level translates the wording, but it cannot teach *why* a rule exists or how markets, rates and currencies move a portfolio. Standalone courses exist, but they are generic and they never use your own numbers.

## The idea

A **Learn** section inside the app where lessons are **portfolio-aware and linked to the signals you already see**. A lesson on currency risk can use *your* USD exposure. A lesson on concentration can use *your* position cap. A signal such as "exceeds the 15% cap" gets a "learn why" link that opens the right lesson.

## Principles

- **Contextual, not a course.** Lessons attach to what is on screen, with a browsable index as a bonus.
- **Offline and private.** Lessons ship as local Markdown files. Nothing is fetched or tracked.
- **Numbers come from the code.** Tax figures are filled in from `TAX_YEAR_RULES` at display time and never typed into prose, so they cannot go stale.
- **Sourced and dated.** Every lesson lists its sources and a "last reviewed" date. An old date shows a stale notice, in the same spirit as rule `R-DAT-01`.
- **Original writing.** Written for this project; no copied textbook material.
- **Education, not advice.** Lessons explain how things work. They never say what to buy or sell.

## Content format (proposal)

Each lesson is a Markdown file with front matter:

```yaml
id: currency-risk
title: Why the pound moving changes your US shares
level: beginner            # beginner | intermediate | advanced
tags: [fx, risk]
rules: [stress-test]       # signals / rule IDs this lesson explains
sources: [<official or primary links>]
reviewed: 2026-11
```

Body text may use **template variables** resolved locally when displayed:
- `{{rules.annual_limit}}`: from `TAX_YEAR_RULES` for the current tax year.
- `{{you.usd_exposure_pct}}`: from your own portfolio (shown to you only, never stored or sent).

## Where it appears in the app

- **A Learn pane** (index by topic and level, and a "next lesson" suggestion).
- **"Learn why" links** on signals, the stress test and the tear-sheet.
- **Glossary pop-ups** on jargon terms (`?` on a highlighted term).
- **Learning paths:** for example "First ISA", "Reading a tear-sheet", "Risk in plain English".
- **Optional "check your understanding"** questions, stored locally (`data/learn_progress.json`, git-ignored).

## First ten lessons (proposal)

1. ISAs and the tax year: allowance, LISA, flexible ISAs
2. Reading a tear-sheet: price, yield, analyst view
3. Diversification and concentration
4. Fees: OCF, platform fees, stamp duty, and why they compound
5. Currency risk: pounds, dollars and pence versus pounds
6. Drawdowns and your own risk tolerance
7. Capital gains tax: ISA versus GIA, Bed & ISA
8. Interest rates, gilts and bond prices
9. Inflation: nominal versus real returns
10. Commodities and gold: what a gold fund actually holds (via a London-listed ETC)

Later topics: markets and exchanges, valuation basics, behavioural biases (linked to the decision journal), macro indicators.

## Quality and safety

- **Review checklist:** accuracy against a primary source, reading level, no advice wording, jargon check for Beginner lessons.
- **Automated tests:** broken links; every template variable resolves; no banned phrases ("you should buy", and so on); Beginner lessons contain no jargon from the existing literacy list.
- **Staleness:** a lesson older than a set age shows a notice and appears in `--doctor`.

## Cost and effort

- **Framework** (index, rendering, template variables, links): small-to-medium. It reuses the Markdown widget the handbook pane already uses.
- **Content:** the real cost, and it is ongoing. Quality over quantity: ten good lessons beat a hundred thin ones.
- **Fit with the roadmap:** the framework fits v0.7 (alongside the welcome checklist); lessons can be added from v0.5 onward.

## Risks

| Risk | Mitigation |
|---|---|
| Content goes stale (especially tax) | Numbers from code; review dates; staleness notices |
| Crosses the advice line | General explanation only; wording lint; legal read before wide launch |
| Authoring burden for one maintainer | Small set first; accept reviewed community lessons under the CLA |
| Accuracy errors damage trust | Sources on every lesson; a corrections issue template |

## Spike (when approved)

**Question:** can one lesson render in the existing Markdown widget with local template variables and a "learn why" link from one signal? **Time-box:** a few days. **Kill if:** it needs a new heavy dependency or the template step is fragile.

## Kill criteria

Stop if maintaining ten lessons costs more than a few hours a month, if lessons cannot be kept accurate, or if no user opens them after a fair trial.

## Open questions

- Should lessons be allowed to show *your* numbers by default, or only after an explicit opt-in?
- A quiz feature: worth it, or clutter?
- Do we want an "Academy" name, or keep it plain: **Learn**?
