## What this changes

<!-- A short description, and the issue where you were invited to send this (code pull requests are by invitation: see CONTRIBUTING.md). -->

Closes / relates to: 

## Agreement (required)

- [ ] I have read [CLA.md](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/blob/main/CLA.md) and I agree to it.
- [ ] This is my own work, or I have identified any third-party material and its licence below, and nobody else (employer, university, client) has rights in it without permission.
- [ ] A substantial part was written by an AI tool: yes / no *(if yes, I have reviewed it)*

## Checks

- [ ] `python -m pytest -q` passes offline (from `isa-terminal/`)
- [ ] No API keys, balances, account numbers or other personal data anywhere in the change, tests or fixtures
- [ ] Any new tax statement cites a constant in `TAX_YEAR_RULES` or a handbook rule ID, with the official source in the description
- [ ] User-facing wording stays neutral (signals and flags, never "you should buy")
- [ ] Docs and `CHANGELOG.md` updated if behaviour changed

Third-party material and licences (if any):
