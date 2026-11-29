"""config.yaml schema migrations (so a new release never breaks your existing files).

``schema_version`` is stored in config.yaml (absent == 2, i.e. a v0.2 file). ``migrate_config`` upgrades a file one version at
a time with the same comment-preserving, validated, ``.bak``-backed line edits the app uses everywhere
(:mod:`engine.config_edit`), so a failed migration leaves the original untouched. Migrations only ADD what the new version
needs and never overwrite a value you have set. Things only you can supply (a fund's USD exposure, a tolerance in
handbook.md) are reported as notes rather than invented.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from engine.config import SCHEMA_VERSION, load_config
from engine.config_edit import e_ensure_block, e_ensure_mapping_value, e_set_top_scalar, edit_many

# The three historical presets + the chart block, exactly as shipped in config.example.yaml (a test asserts they stay identical).
STRESS_BLOCK_V3 = '''
# --- Macro Shock Simulator (press `s`) ---------------------------------------
# Each preset = a market shock (scaled by each holding's beta) + incremental sector shocks (applied through look-through
# sector weights) + a GBPUSD move (applied to look-through USD exposure only). All figures are ROUNDED, ILLUSTRATIVE
# approximations of public index moves, entered from memory — they are not exact and not predictions. Edit freely.
stress:
  presets:
    - id: covid_2020
      name: "2020 COVID Crash"
      note: "Feb-Mar 2020 peak-to-trough: global equities about -34% in USD terms; energy and financials fell harder; GBPUSD dropped about 10%."
      market_pct: -34
      sectors: {Energy: -25, Financial Services: -10, Real Estate: -10}
      gbpusd_pct: -10
    - id: tech_rates_2022
      name: "2022 Tech & Rate Shock"
      note: "2022 rate-hike sell-off: global equities about -25% peak-to-trough; technology and communication services fell harder; the dollar rallied."
      market_pct: -25
      sectors: {Technology: -10, Communication Services: -15, Real Estate: -8}
      gbpusd_pct: -15
    - id: ukmini_2022
      name: "2022 UK Mini-Budget GBP Drop"
      note: "Late Sept 2022: sterling fell roughly 8% against the dollar in days, gilt yields jumped, global equities slipped a few percent."
      market_pct: -5
      sectors: {Real Estate: -10}
      gbpusd_pct: -8
'''
CHART_BLOCK_V3 = '''
chart:
  benchmark: VWRP.L                   # the series the tear-sheet's normalised (%) mode compares against (VWRP.L or VUAG.L)
'''


@dataclass(frozen=True)
class MigrationReport:
    from_version: int
    to_version: int
    changes: tuple[str, ...]
    notes: tuple[str, ...]
    backup: Path | None


def current_version(path: str | Path) -> int:
    return load_config(path).schema_version


def needs_migration(path: str | Path) -> bool:
    return current_version(path) < SCHEMA_VERSION


def migrate_config(path: str | Path) -> MigrationReport:
    """Upgrade ``path`` to the current schema. A no-op (empty report) when it is already current."""
    path = Path(path)
    cfg = load_config(path)
    start = cfg.schema_version
    changes: list[str] = []
    notes: list[str] = []
    if start >= SCHEMA_VERSION:
        return MigrationReport(start, start, (), (), None)
    if start < 3:
        edit_many(path,
                  e_set_top_scalar("schema_version", 3, "config layout version; engine/migrate.py upgrades older files (keep a backup)", at_top=True),
                  e_ensure_mapping_value("data", "trades_csv", "data/trades.csv", "append-only trade ledger (written by the in-app trade modal)"),
                  e_ensure_mapping_value("data", "journal_csv", "data/journal.csv", "one-line reason + handbook rule per decision (handbook §1.7 / §10)"),
                  e_ensure_block("stress", STRESS_BLOCK_V3),
                  e_ensure_block("chart", CHART_BLOCK_V3))
        changes += ["schema_version: 3", "data.trades_csv / data.journal_csv", "stress: 3 historical presets (editable)", "chart.benchmark: VWRP.L"]
        after = load_config(path)
        missing = [w.ticker for w in after.watchlist if w.is_fund and w.look_through and w.usd_exposure_pct is None]
        if missing:
            notes.append("These funds have no usd_exposure_pct, so the stress test lists them as 'USD exposure unknown' until you add it from the "
                         "factsheet: " + ", ".join(missing))
        undated = [w.ticker for w in after.watchlist if w.is_fund and (w.look_through or w.ter_pct is not None) and not w.factsheet_as_of]
        if undated:
            notes.append("Add factsheet_as_of: YYYY-MM-DD (the date you last checked the factsheet) to: " + ", ".join(undated) +
                         ". Until then rule R-DAT-01 reports them as 'no refresh date recorded'.")
        notes.append("handbook.md: add `risk: {max_drawdown_pct: <your §2 tolerance>}` and `freshness: {max_age_days: 120}` to the handbook-rules block "
                     "(the simulator reports 'not set' without the first). This file is yours, so it was not edited.")
    return MigrationReport(start, SCHEMA_VERSION, tuple(changes), tuple(notes), path.with_suffix(path.suffix + ".bak"))


def main(argv: list[str] | None = None) -> int:
    import sys
    path = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent / "config.yaml"
    if not path.exists():
        print(f"{path}: not found", file=sys.stderr)
        return 2
    rep = migrate_config(path)
    if not rep.changes:
        print(f"{path.name} is already on schema {rep.to_version}; nothing to do.")
        return 0
    print(f"{path.name}: schema {rep.from_version} -> {rep.to_version} (previous copy: {rep.backup.name})")
    for c in rep.changes:
        print(f"  + {c}")
    for n in rep.notes:
        print(f"  ! {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
