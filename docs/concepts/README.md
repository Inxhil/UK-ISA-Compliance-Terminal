# Concepts

*Ideas under study for the UK ISA Command Centre · drafted November 2026 · **none of this is scheduled or promised***

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> It turns rules *you* wrote into flags and arithmetic. It does not know your circumstances.

This folder is where bigger ideas are thought through **before** any code is written. The [roadmap](../../ROADMAP.md) says what ships and when; these briefs say what we might build later, why, and what could stop us.

## The briefs

| Brief | What it covers | Status |
|---|---|---|
| [VISION.md](VISION.md) | Growing from an ISA tool into a UK wealth terminal built from modules; the "business" direction (left open on purpose); stage gates and kill criteria | Concept |
| [LEARN.md](LEARN.md) | A built-in Learn section: portfolio-aware lessons on markets, economics, finance and commodities | Concept |
| [ISA-LAYER.md](ISA-LAYER.md) | New tax-aware features for the ISA layer: wrapper X-ray, history replay, friction ledger and more | Concept |
| [QUALITY_OF_LIFE.md](QUALITY_OF_LIFE.md) | Small, practical extras a user would want, ranked | Concept |

## How a concept moves forward

1. **Concept** (a brief like these): problem, users, scope, non-goals, data, legal boundary, risks, kill criteria. Documents only.
2. **Spike**: a small, time-boxed experiment inside the current app (never a second codebase) to answer the riskiest question.
3. **Build**: only with a written spec, a test plan, sourced tax figures, and the gates in [VISION.md](VISION.md#stage-gates) met.

Anything that is not clearly worth building, or that hits a kill criterion, is **dropped and written down**, so the reasons are not lost.

## Ground rules every concept must respect

- **Local-first and private:** holdings, balances and contributions never leave the machine.
- **Rules, not advice:** output is signals, flags, estimates and arithmetic, never "you should buy X".
- **Sourced:** every tax statement traces to a constant in `TAX_YEAR_RULES` or a handbook rule ID, with an official source.
- **Tested offline:** new logic is pure and unit-testable without a network.
- **Free to run today:** no paid dependency without asking first.

## Want to contribute an idea?

Open an issue describing the problem you want solved. Code pull requests are by invitation (see [CONTRIBUTING.md](../../CONTRIBUTING.md)).
