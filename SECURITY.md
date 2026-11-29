# Security Policy

## Supported Versions

This is a single-maintainer project under active development towards v1.0.
**v0.3 is the current version** and the only one that receives new features.
**v0.2 stays available** on the [`v0.2` branch](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/tree/v0.2)
as an older release: it gets **no new features or additions**, but bugs and
security problems found in it will still be fixed.

| Version | Supported                                          |
| ------- | -------------------------------------------------- |
| 0.3.x   | :white_check_mark: Fixes and new features          |
| 0.2.x   | :wrench: Bug and security fixes only, no new features |
| < 0.2   | :x: Not supported                                  |

## Reporting a Vulnerability

Please **do not open a public issue** for security problems.

Report privately through GitHub: go to the **Security** tab of this repository
and click **Report a vulnerability**. Include:

- what the issue is and where it occurs (file / function if known)
- steps to reproduce it
- the potential impact (e.g. could it expose API keys or modify user files?)

**What to expect**

- Acknowledgement within **7 days**
- An initial assessment within **14 days**, telling you whether the report is
  accepted or declined, and why
- If accepted, a fix in the next release (for a v0.2 report, a fix on the
  `v0.2` branch, and in v0.3 too if it is affected), with credit to you in the
  release notes unless you would prefer to stay anonymous

This is a personal project maintained alongside university study, so response
times are best-effort.

## Scope

In scope:
- Handling of API keys (`.env` storage, logging, input prompts)
- Edits the app makes to local files (`config.yaml`, handbook, broker CSV imports,
  and in v0.3 the setup wizard and the quick-trade modal that write your
  holdings, contributions, `trades.csv` and `journal.csv`)
- Parsing of data from external providers and imported broker CSVs
- Opening article links from the News pane

Out of scope:
- Vulnerabilities in third-party providers (Twelve Data, Finnhub, Yahoo Finance,
  Bank of England) or in dependencies themselves; please report those upstream
- The accuracy of market data, signals or calculations. This tool is
  quantitative modelling only and **not FCA-regulated financial advice**

## Security Design

- **Runs locally.** Nothing leaves your machine except ticker symbols and the
  search text you type.
- **API keys are optional** and stored only in `.env` (git-ignored, file mode 600).
  Keys are entered via hidden prompts, sent in HTTP headers only, and never logged.
- **File edits are safe by default:** changes made by the app are validated,
  comment-preserving, and keep a `.bak` backup. In v0.3 every write is atomic
  (temp file, then replace), multi-file changes are all-or-nothing, and `.env`
  is created with mode 600 from its first byte.
- **Your data stays out of git (v0.3):** `config.yaml`, `data/holdings.csv`,
  `data/contributions.csv`, `data/trades.csv`, `data/journal.csv` and `.env` are
  git-ignored. Only fictional `*.example.*` files are shipped, and the app
  refuses to write into them. `python terminal.py --doctor` checks this offline.
- **Links:** only `http(s)` URLs are ever opened from the News pane.

## Advice for Users

- Never commit your `.env` file. If a key is exposed, revoke it in the
  provider's dashboard and generate a new one.
- Use free-tier keys. The app never needs keys with billing or trading permissions.
