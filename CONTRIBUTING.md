# Contributing

Thanks for taking an interest in the **UK Stocks & Shares ISA Command Centre**. It is a small, single-maintainer project, so here is how to help in a way that works for both of us.

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> It turns rules *you* wrote into flags and arithmetic. It does not know your circumstances.

## The short version

- **Issues and ideas: very welcome.** Bug reports, feature ideas, tax-rule corrections, "my broker file did not import" and documentation fixes (even a one-line typo).
- **Code pull requests: by invitation, for now.** Please open an issue first. If a change fits the [roadmap](ROADMAP.md), I will invite a pull request on that issue.
- **Everything you submit is public.** That includes your Git name and email address.

## Why code pull requests are by invitation

The project may change licence terms in future, for example a different licence for new versions, or a paid edition. To keep that possible, and to avoid copyright disputes, I only merge code from contributors who have agreed to the **[Contributor Licence Agreement](CLA.md)**. You keep the copyright in your work; you give the maintainer a broad, lasting licence to use it, including under commercial terms. Please read it before you start, and do not submit if you cannot agree.

Versions already released stay available under the licence they were released with (currently Apache-2.0).

## Ways to help without code

- **A bug.** Open an issue with your version (`python terminal.py --help` prints it), your operating system and Python version, what you did, and what you expected. If you paste `python terminal.py --doctor`, **look through it first**: it prints how much of your allowance you have used.
- **A broker export that did not import.** The importer lists the column headers it saw. Paste **just that header row**: no transactions, amounts or account details.
- **A tax-rule mistake.** Open an issue and link the official source. Rule changes need a source.
- **Anything unclear in the docs.** Say what confused you.
- **Security problems.** Please do **not** open a public issue. See [SECURITY.md](SECURITY.md).

**Never post API keys, balances, account numbers or screenshots of your real portfolio.**

## If you are invited to send a pull request

1. Say on the issue that you will take it, and agree to the [CLA](CLA.md) by ticking the box in the pull request template.
2. Set up and run the tests (they run offline):
   ```bash
   cd isa-terminal
   pip install -r requirements.txt
   python -m pytest -q
   ```
3. Keep to the project's rules (the full list is in [`isa-terminal/CLAUDE.md`](isa-terminal/CLAUDE.md)):
   - **Privacy:** nothing that sends holdings, balances or keys anywhere. Tests and fixtures use fictional data and obviously fake keys.
   - **Tax law:** every user-facing tax statement traces to a constant in `TAX_YEAR_RULES` or a handbook rule ID. Never edit a tax constant to make a test pass.
   - **Wording:** output is signals, flags and arithmetic, never "you should buy X".
   - **Files:** writes are atomic and keep a `.bak`; nothing writes into a `*.example.*` file.
   - **Tests:** add or update tests, and keep the suite green and offline.
4. Keep the change small and focused, and say in the pull request if AI tools wrote a substantial part of it.

## Behaviour

Be kind and assume good faith. This is a hobby-scale project run alongside university study, so replies are best-effort.
