# Documentation

Everything written about the UK Stocks & Shares ISA Command Centre, in one place.

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> It turns rules *you* wrote into flags and arithmetic. It does not know your circumstances.

## Start here

| I want to… | Read |
|---|---|
| Install it and run it for the first time | [Getting started](GETTING_STARTED.md) |
| Change my rules (caps, thresholds, cash reserve) | [Editing your handbook](../README.md#editing-your-handbook) |
| See what changed in each version | [Changelog](../isa-terminal/CHANGELOG.md) |
| See what is planned | [Roadmap](../ROADMAP.md) |
| Understand how it works inside | [Architecture and engineering rules](../isa-terminal/CLAUDE.md) |

## Policies

| Topic | Read |
|---|---|
| Which versions get fixes, and how to report a security problem | [Security policy](../SECURITY.md) |
| How to help, and how code contributions work | [Contributing](../CONTRIBUTING.md) and the [Contributor Licence Agreement](../CLA.md) |
| Licence | [Apache-2.0](../LICENSE) |

## Ideas under study

Longer-term ideas live in [concepts](concepts/README.md). Nothing there is scheduled.

- [Vision](concepts/VISION.md): a module-based UK wealth terminal, and what it would never be
- [Learn](concepts/LEARN.md): portfolio-aware lessons on markets, economics and finance
- [ISA-layer features](concepts/ISA-LAYER.md): wrapper X-ray, history replay, friction ledger and more
- [Quality-of-life extras](concepts/QUALITY_OF_LIFE.md): small things a regular user would notice

## Reporting a problem

1. Run `python terminal.py --doctor --share`, or press **F12** inside the app. Both hide your £ amounts and your home folder.
2. Look the output over, then [open an issue](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/issues/new/choose) and pick the matching form.
3. **Never include API keys, balances, account numbers or screenshots of your real portfolio.** For security problems, use the private route in the [security policy](../SECURITY.md).

Not sure which version you have? `python terminal.py --help` prints it on the first line.

## Known issues

- **Windows: arrow-key chart scrubbing after a mouse hover is sometimes ignored.** Intermittent; hover scrubbing itself works. A priority fix for v0.4. Details in the [changelog](../isa-terminal/CHANGELOG.md#known-issues).
