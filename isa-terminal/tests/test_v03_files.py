"""Blank ISA cost basis, schema migrations, and the offline doctor."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest
import yaml

from conftest import EXAMPLE_CONFIG, ROOT, build_project
from engine.config import SCHEMA_VERSION, ConfigError, load_config
from engine.config_edit import e_ensure_block, e_ensure_mapping_value, edit_many
from engine.doctor import FAIL, INFO, OK, WARN, check_project, exit_code, format_report
from engine.migrate import CHART_BLOCK_V3, STRESS_BLOCK_V3, migrate_config, needs_migration
from engine.portfolio import HoldingRow, build_portfolio, load_holdings_csv

CFG = load_config(EXAMPLE_CONFIG)
WATCH = {w.ticker: w for w in CFG.watchlist}


# ------------------------------------------------------------------------------------------------ blank cost basis
def csv_file(tmp_path, body):
    p = tmp_path / "h.csv"
    p.write_text("account,ticker,quantity,avg_cost_gbp,as_of,note\n" + body)
    return p


def test_isa_and_lisa_holdings_may_leave_the_cost_blank(tmp_path):
    rows = load_holdings_csv(csv_file(tmp_path, "T212_ISA,VWRP.L,5,,2026-11-16,\nHL_LISA,VWRP.L,3,,2026-11-16,\nHL_ISA,CASH,100,,2026-11-16,\n"), CFG.accounts)
    assert [r.avg_cost_gbp for r in rows] == [None, None, None]                       # unknown is None, never 0


def test_a_gia_holding_without_a_cost_is_refused_because_bed_and_isa_needs_it(tmp_path):
    with pytest.raises(ConfigError, match=r"line 2.*GIA holding.*Bed & ISA"):
        load_holdings_csv(csv_file(tmp_path, "HL_GIA,MSFT,5,,2026-11-16,\n"), CFG.accounts)
    assert load_holdings_csv(csv_file(tmp_path, "HL_GIA,MSFT,5,268,2026-11-16,\n"), CFG.accounts)[0].avg_cost_gbp == 268


def test_without_account_info_a_blank_cost_is_refused_strictly(tmp_path):
    with pytest.raises(ConfigError, match="avg_cost_gbp is required"):
        load_holdings_csv(csv_file(tmp_path, "T212_ISA,VWRP.L,5,,2026-11-16,\n"), None)


class Q:
    def __init__(self, px):
        self.price_gbp = px


def pf(holdings, quotes):
    return build_portfolio(holdings, CFG.accounts, quotes, WATCH, {})


def test_unknown_cost_is_excluded_from_pnl_not_treated_as_a_free_share():
    h = [HoldingRow("T212_ISA", "VWRP.L", 10, 100.0), HoldingRow("T212_ISA", "VUAG.L", 10, None)]
    p = pf(h, {"VWRP.L": Q(120.0), "VUAG.L": Q(90.0)})
    vw, vu = p.get("VWRP.L"), p.get("VUAG.L")
    assert vw.pnl_gbp == pytest.approx(200) and vu.cost_gbp is None and vu.avg_cost_gbp is None and vu.pnl_gbp is None and vu.pnl_pct is None
    assert p.cost_unknown == ("VUAG.L",) and p.invested_gbp == pytest.approx(2100)
    assert p.pnl_gbp == pytest.approx(200) and p.pnl_pct == pytest.approx(20.0)         # only over the holding whose cost is known
    assert p.cost_gbp == pytest.approx(1000)


def test_one_unknown_lot_makes_the_whole_positions_cost_unknown():
    h = [HoldingRow("T212_ISA", "VWRP.L", 10, 100.0), HoldingRow("HL_ISA", "VWRP.L", 5, None)]
    p = pf(h, {"VWRP.L": Q(120.0)})
    assert p.get("VWRP.L").cost_gbp is None and p.get("VWRP.L").quantity == 15 and p.cost_unknown == ("VWRP.L",)


def test_no_price_and_no_cost_leaves_the_value_out_with_a_warning_instead_of_inventing_one():
    p = pf([HoldingRow("T212_ISA", "VUAG.L", 10, None)], {})
    pos = p.get("VUAG.L")
    assert pos.value_gbp == 0 and pos.price_gbp is None and pos.valued_at_cost
    assert any("no GBP price and no cost basis" in w for w in p.warnings)


def test_no_price_but_a_known_cost_is_still_valued_at_cost_as_before():
    p = pf([HoldingRow("T212_ISA", "VUAG.L", 10, 88.0)], {})
    assert p.get("VUAG.L").value_gbp == pytest.approx(880) and any("valued at cost" in w for w in p.warnings)


def test_all_known_costs_behave_exactly_as_in_v02():
    p = pf([HoldingRow("T212_ISA", "VWRP.L", 10, 100.0), HoldingRow("HL_ISA", "CASH", 50, 1.0)], {"VWRP.L": Q(110.0)})
    assert p.cost_unknown == () and p.pnl_gbp == pytest.approx(100) and p.pnl_pct == pytest.approx(10.0) and p.cash_gbp == 50


# ------------------------------------------------------------------------------------------------ migrations
def downgrade(text: str) -> str:
    """Turn a v0.3 config back into what a v0.2 file looked like (no schema_version, stress/chart blocks, or new fund fields)."""
    out, skip = [], False
    for line in text.splitlines():
        if re.match(r"^(stress|chart)\s*:", line):
            skip = True
            continue
        if skip and (line.startswith((" ", "\t")) or not line.strip()):
            continue
        skip = False
        if re.match(r"^\s*(usd_exposure_pct|factsheet_as_of)\s*:", line) or re.match(r"^schema_version\s*:", line):
            continue
        if re.match(r"^\s*(trades_csv|journal_csv)\s*:", line) or line.startswith("# --- Macro Shock Simulator") or re.match(r"^# (Each preset|sector weights|approximations)", line):
            continue
        out.append(line)
    return "\n".join(out) + "\n"


@pytest.fixture
def v02(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(downgrade(EXAMPLE_CONFIG.read_text()))
    return p


def test_the_downgrade_helper_really_produces_a_v02_style_file(v02):
    c = load_config(v02)
    assert c.schema_version == 2 and c.stress_presets == () and c.watch("VUAG.L").usd_exposure_pct is None and needs_migration(v02)


def test_migration_adds_exactly_what_v03_needs_and_nothing_else(v02):
    before = load_config(v02)
    r = migrate_config(v02)
    after = load_config(v02)
    assert (r.from_version, r.to_version) == (2, SCHEMA_VERSION) and after.schema_version == 3 and not needs_migration(v02)
    assert [p.id for p in after.stress_presets] == ["covid_2020", "tech_rates_2022", "ukmini_2022"] and after.chart_benchmark == "VWRP.L"
    assert after.trades_csv.name == "trades.csv" and after.journal_csv.name == "journal.csv"
    assert after.targets == before.targets and after.cash_target_pct == before.cash_target_pct and after.experience_level == before.experience_level
    assert [w.ticker for w in after.watchlist] == [w.ticker for w in before.watchlist] and list(after.accounts) == list(before.accounts)
    assert r.backup.exists() and r.backup.read_text() == downgrade(EXAMPLE_CONFIG.read_text())


def test_migration_keeps_every_comment_and_is_idempotent(v02):
    before = v02.read_text()
    migrate_config(v02)
    once = v02.read_text()
    assert set(l for l in before.splitlines() if l.lstrip().startswith("#")) <= set(once.splitlines())
    r2 = migrate_config(v02)
    assert r2.changes == () and r2.backup is None and v02.read_text() == once


def test_migration_never_overwrites_values_the_user_already_set(v02):
    txt = v02.read_text().replace("  contributions_csv: data/contributions.csv\n", "  contributions_csv: data/contributions.csv\n  trades_csv: my/own/trades.csv\n")
    v02.write_text(txt)
    migrate_config(v02)
    assert load_config(v02).trades_csv.as_posix().endswith("my/own/trades.csv") and v02.read_text().count("trades_csv:") == 1
    custom = v02.read_text()
    assert "stress:" in custom and custom.count("\nstress:") == 1


def test_a_user_with_their_own_stress_block_keeps_it(v02):
    v02.write_text(v02.read_text() + "\nstress:\n  presets:\n    - {id: mine, name: Mine, market_pct: -12}\n")
    migrate_config(v02)
    assert [p.id for p in load_config(v02).stress_presets] == ["mine"]


def test_notes_name_what_only_the_user_can_supply(v02):
    r = migrate_config(v02)
    joined = " ".join(r.notes)
    assert "usd_exposure_pct" in joined and "VUAG.L" in joined and "factsheet_as_of" in joined and "max_drawdown_pct" in joined and "was not edited" in joined


def test_a_failed_migration_leaves_the_file_untouched(v02, monkeypatch):
    import engine.migrate as m
    before = v02.read_text()
    monkeypatch.setattr(m, "STRESS_BLOCK_V3", "\nstress:\n  presets:\n    - {id: bad}\n")          # fails validation (no market_pct)
    with pytest.raises(ConfigError, match="market_pct"):
        migrate_config(v02)
    assert v02.read_text() == before and load_config(v02).schema_version == 2


def test_the_embedded_presets_cannot_drift_from_the_shipped_example():
    embedded = yaml.safe_load(STRESS_BLOCK_V3)["stress"]["presets"]
    shipped = yaml.safe_load(EXAMPLE_CONFIG.read_text())["stress"]["presets"]
    assert embedded == shipped
    assert yaml.safe_load(CHART_BLOCK_V3)["chart"] == yaml.safe_load(EXAMPLE_CONFIG.read_text())["chart"]


def test_ensure_helpers_do_not_duplicate_or_overwrite(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("cash_target_pct: 0\ndata:\n  holdings_csv: a.csv\nwatchlist:\n  - {ticker: A, target_weight_pct: 100}\n")
    edit_many(p, e_ensure_mapping_value("data", "holdings_csv", "OTHER.csv"), e_ensure_mapping_value("data", "x_csv", "x.csv"),
              e_ensure_block("chart", "chart:\n  benchmark: VUAG.L\n"), e_ensure_block("chart", "chart:\n  benchmark: SWDA.L\n"))
    t = p.read_text()
    assert "holdings_csv: a.csv" in t and "x_csv: x.csv" in t and t.count("chart:") == 1 and load_config(p).chart_benchmark == "VUAG.L"
    assert t.index("chart:") < t.index("watchlist:")


# ------------------------------------------------------------------------------------------------ doctor
def levels(checks, level):
    return [c for c in checks if c.level == level]


def titles(checks):
    return " | ".join(c.title for c in checks)


def test_a_healthy_project_has_no_failures_and_the_report_is_readable(example_project):
    checks = check_project(example_project, today=date(2026, 11, 18))
    assert not levels(checks, FAIL) and exit_code(checks) == 0
    rep = format_report(checks)
    assert "[ OK ]" in rep and "0 failures" in rep and "doctor (offline, read-only)" in rep


def test_a_missing_config_falls_back_to_the_example_with_a_warning_and_none_at_all_is_a_failure(example_project):
    (example_project / "config.yaml").unlink()
    shutil.copy(EXAMPLE_CONFIG, example_project / "config.example.yaml")
    assert any(c.level == WARN and "no config.yaml" in c.title for c in check_project(example_project, today=date(2026, 11, 18)))
    (example_project / "config.example.yaml").unlink()
    assert exit_code(check_project(example_project, today=date(2026, 11, 18))) == 1


def test_a_corrupt_config_names_the_problem_and_stops_there(example_project):
    (example_project / "config.yaml").write_text("accounts: [ {id: X, kind: PENSION} ]\n")
    c = check_project(example_project)
    assert c[-1].level == FAIL and "does not load" in c[-1].title and "PENSION" in c[-1].title and exit_code(c) == 1


def test_an_allowance_breach_is_a_critical_failure(example_project):
    with open(example_project / "data" / "contributions.csv", "a") as fh:
        fh.write("2026-11-02,T212_ISA,deposit,9000.00,oops\n")
    c = check_project(example_project, today=date(2026, 11, 18))
    f = levels(c, FAIL)
    assert f and "CRITICAL: ISA over-subscription" in f[0].title and exit_code(c) == 1


def test_a_bad_csv_row_is_a_failure_that_names_the_line(example_project):
    (example_project / "data" / "holdings.csv").write_text("account,ticker,quantity,avg_cost_gbp,as_of,note\nNOPE_ACC,VWRP.L,5,100,2026-11-16,\n")
    f = levels(check_project(example_project), FAIL)
    assert f and "do not parse" in f[0].title and "line 2" in f[0].title and "NOPE_ACC" in f[0].title


def test_handbook_and_config_inconsistencies_are_warnings(example_project):
    h = (example_project / "handbook.md").read_text(encoding="utf-8").replace("risk:                           # §2", "xrisk:                          # §2")
    (example_project / "handbook.md").write_text(re.sub(r"\nxrisk:.*?\n  max_drawdown_pct: 35[^\n]*\n", "\n", h, flags=re.S), encoding="utf-8")
    w = " | ".join(c.title for c in levels(check_project(example_project, today=date(2026, 11, 18)), WARN))
    assert "no risk.max_drawdown_pct" in w
    (example_project / "handbook.md").write_text((ROOT / "handbook.md").read_text(encoding="utf-8").replace("reserve_target_pct: 5", "reserve_target_pct: 9"), encoding="utf-8")
    assert "cash sleeve differs" in titles(levels(check_project(example_project, today=date(2026, 11, 18)), WARN))


def test_old_schema_and_stale_fund_data_are_warnings_with_a_fix(example_project):
    (example_project / "config.yaml").write_text(downgrade(EXAMPLE_CONFIG.read_text()))
    c = check_project(example_project, today=date(2026, 11, 18))
    w = levels(c, WARN)
    assert any("schema 2" in x.title and "engine.migrate" in x.fix for x in w) and any("factsheet data is stale or undated" in x.title for x in w)
    late = check_project(build_project(example_project.parent / "p2"), today=date(2027, 6, 1))
    assert any("stale or undated" in x.title and "R-DAT-01" in x.title for x in levels(late, WARN))


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits are not meaningful on Windows")
def test_env_permissions_are_checked_and_no_secret_value_is_ever_printed(example_project):
    secret = "tdSECRETVALUE0123456789abcdef"
    env = example_project / ".env"
    env.write_text(f"TWELVEDATA_API_KEY={secret}\nFINNHUB_API_KEY=\n")
    os.chmod(env, 0o644)
    c = check_project(example_project, today=date(2026, 11, 18))
    assert any(x.level == WARN and "readable by other users" in x.title and x.fix == "chmod 600 .env" for x in c)
    rep = format_report(c)
    assert secret not in rep and "TWELVEDATA_API_KEY: set" in rep and "FINNHUB_API_KEY: not set (optional)" in rep
    os.chmod(env, 0o600)
    assert any(x.level == OK and "owner-only" in x.title for x in check_project(example_project, today=date(2026, 11, 18)))


def test_no_env_file_is_just_information(example_project):
    c = check_project(example_project, today=date(2026, 11, 18))
    assert any(x.level == INFO and "no .env file" in x.title for x in c)


def test_unused_v02_history_files_and_the_bar_store_are_reported(example_project):
    cache = example_project / ".cache"
    cache.mkdir()
    (cache / "hist_VWRP.L_5y.abc.json").write_text("{}")
    from engine.barstore import BarStore
    import pandas as pd
    BarStore(cache / "bars.sqlite3").put("X", pd.DataFrame({"Open": [1.0], "High": [1.0], "Low": [1.0], "Close": [1.0], "Volume": [1.0]}, index=pd.to_datetime(["2026-11-17"])), full=True)
    t = titles(check_project(example_project, today=date(2026, 11, 18)))
    assert "1 unused v0.2 history files" in t and "bar store: 1 series, 1 bars" in t


GIT = shutil.which("git")


@pytest.mark.skipif(GIT is None, reason="git not installed")
class TestPrivacy:
    def git(self, d, *a):
        return subprocess.run(["git", *a], cwd=d, capture_output=True, text=True, check=True)

    def repo(self, example_project):
        self.git(example_project, "init", "-q")
        self.git(example_project, "config", "user.email", "t@example.invalid")
        self.git(example_project, "config", "user.name", "t")
        return example_project

    def test_personal_files_that_are_tracked_are_a_failure_with_the_exact_fix(self, example_project):
        d = self.repo(example_project)
        self.git(d, "add", "-f", "config.yaml", "data/holdings.csv")
        f = levels(check_project(d, today=date(2026, 11, 18)), FAIL)
        assert {"config.yaml", "data/holdings.csv"} <= {re.match(r"(\S+) is TRACKED", x.title).group(1) for x in f}
        assert any(x.fix.startswith("git rm --cached config.yaml") for x in f) and exit_code(check_project(d, today=date(2026, 11, 18))) == 1

    def test_ignored_files_are_ok_and_unignored_ones_warn(self, example_project):
        d = self.repo(example_project)
        w = " ".join(x.title for x in levels(check_project(d, today=date(2026, 11, 18)), WARN))
        assert "config.yaml is not git-ignored" in w and "data/holdings.csv is not git-ignored" in w
        (d / ".gitignore").write_text(".env\nconfig.yaml\ndata/*.csv\n!data/*.example.csv\n")
        c = check_project(d, today=date(2026, 11, 18))
        assert not any("not git-ignored" in x.title or "TRACKED" in x.title for x in c)
        assert sum(1 for x in c if x.area == "privacy" and x.level == OK) == 6

    def test_outside_a_repository_the_check_is_skipped_not_failed(self, example_project):
        assert any(x.level == INFO and "not inside a git repository" in x.title for x in check_project(example_project, today=date(2026, 11, 18)))
