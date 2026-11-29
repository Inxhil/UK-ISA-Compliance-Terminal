"""v0.3 config schema: handbook risk/freshness rules, per-fund USD exposure + as-of dates, stress presets, schema version,
and the batched config editor used by the setup wizard."""
from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import pytest

from engine.config import SCHEMA_VERSION, ConfigError, load_config, load_handbook_rules, parse_handbook_rules
from engine.config_edit import (append_watch_item, apply_portfolio_setup, e_append_account, e_set_target, e_set_top_scalar,
                                edit_many, set_whole_shares_only)

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "config.example.yaml" if (ROOT / "config.example.yaml").exists() else ROOT / "config.yaml"


@pytest.fixture
def cfgfile(tmp_path):
    p = tmp_path / "config.yaml"
    shutil.copy(SRC, p)
    return p


# ------------------------------------------------------------------------------------------------ handbook rules
def test_handbook_carries_the_section_2_tolerance_and_freshness_threshold():
    r = load_handbook_rules(ROOT / "handbook.md")
    assert r.risk.max_drawdown_pct == 35 and r.freshness.max_age_days == 120


def test_missing_risk_block_means_tolerance_not_set_not_a_default_number():
    r = parse_handbook_rules("```yaml handbook-rules\ncash: {reserve_target_pct: 5}\n```")
    assert r.risk.max_drawdown_pct is None


@pytest.mark.parametrize("bad", ["0", "100", "-5", "135"])
def test_invalid_drawdown_tolerance_fails_loudly(bad):
    with pytest.raises(ConfigError, match="max_drawdown_pct"):
        parse_handbook_rules(f"```yaml handbook-rules\nrisk: {{max_drawdown_pct: {bad}}}\n```")


def test_unknown_key_in_new_sections_is_rejected():
    with pytest.raises(ConfigError, match="unknown key"):
        parse_handbook_rules("```yaml handbook-rules\nrisk: {max_drawdown: 35}\n```")
    with pytest.raises(ConfigError, match="max_age_days"):
        parse_handbook_rules("```yaml handbook-rules\nfreshness: {max_age_days: 0}\n```")


# ------------------------------------------------------------------------------------------------ config.yaml
def test_example_config_has_v3_fields():
    c = load_config(SRC)
    assert c.schema_version == SCHEMA_VERSION == 3
    assert [p.id for p in c.stress_presets] == ["covid_2020", "tech_rates_2022", "ukmini_2022"]
    assert c.chart_benchmark == "VWRP.L" and c.trades_csv.name == "trades.csv" and c.journal_csv.name == "journal.csv"
    assert c.watch("VUAG.L").usd_exposure_pct == 100 and c.watch("VERG.L").usd_exposure_pct == 0
    assert c.watch("MSFT").usd_exposure_pct is None                       # single stocks: derived from the quote currency
    assert c.watch("VWRP.L").factsheet_as_of == "2026-11-18"


def test_every_shipped_preset_is_sane_and_documented():
    for p in load_config(SRC).stress_presets:
        assert -100 < p.market_pct < 0 and all(v > -100 for v in p.sectors.values())
        assert p.gbpusd_pct <= 0 and p.note and p.name


def _write(tmp_path, body):
    p = tmp_path / "c.yaml"
    p.write_text(body)
    return p


def test_old_config_without_new_keys_still_loads_as_schema_2(tmp_path):
    c = load_config(_write(tmp_path, "cash_target_pct: 5\nwatchlist:\n  - {ticker: A, target_weight_pct: 95}\n"))
    assert c.schema_version == 2 and c.stress_presets == () and c.chart_benchmark == "VWRP.L"


def test_newer_schema_than_the_program_is_refused(tmp_path):
    with pytest.raises(ConfigError, match="schema_version"):
        load_config(_write(tmp_path, "schema_version: 99\n"))
    with pytest.raises(ConfigError, match="integer"):
        load_config(_write(tmp_path, "schema_version: three\n"))


@pytest.mark.parametrize("snippet,match", [
    ("usd_exposure_pct: 120", "usd_exposure_pct"),
    ("usd_exposure_pct: lots", "expected a number"),
    ("factsheet_as_of: yesterday", "ISO date"),
])
def test_bad_per_fund_fields_fail_loudly(tmp_path, snippet, match):
    with pytest.raises(ConfigError, match=match):
        load_config(_write(tmp_path, f"cash_target_pct: 0\nwatchlist:\n  - {{ticker: A, kind: etf, target_weight_pct: 100, {snippet}}}\n"))


def test_yaml_native_dates_are_normalised_to_iso_strings(tmp_path):
    c = load_config(_write(tmp_path, "cash_target_pct: 0\nwatchlist:\n  - ticker: A\n    target_weight_pct: 100\n    factsheet_as_of: 2026-11-18\n"))
    assert c.watch("A").factsheet_as_of == "2026-11-18" and date.fromisoformat(c.watch("A").factsheet_as_of)


@pytest.mark.parametrize("presets,match", [
    ("[{id: a}]", "id' and 'market_pct"),
    ("[{id: a, market_pct: -100}, ]", "above -100"),
    ("[{id: a, market_pct: -5}, {id: a, market_pct: -6}]", "duplicate preset"),
    ("[{id: a, market_pct: -5, sectors: {Technology: -120}}]", "above -100"),
])
def test_bad_stress_presets_fail_loudly(tmp_path, presets, match):
    with pytest.raises(ConfigError, match=match):
        load_config(_write(tmp_path, f"stress:\n  presets: {presets}\n"))


# ------------------------------------------------------------------------------------------------ batched editor
def test_set_target_replaces_an_existing_value_and_inserts_a_missing_one(cfgfile):
    edit_many(cfgfile, e_set_target("AZN.L", 8), e_set_target("SHEL.L", 2))          # SHEL.L already has "target_weight_pct: 0"
    text = cfgfile.read_text()
    assert load_config(cfgfile).watch("SHEL.L").target_weight_pct == 2
    # a block with NO target key gets one inserted inside its own block
    edit_many(cfgfile, e_append_account({"id": "ACC9", "kind": "GIA"}))
    p = cfgfile.parent / "bare.yaml"
    p.write_text("cash_target_pct: 0\nwatchlist:\n  - ticker: A\n    name: A\n  - ticker: B\n    name: B\n")
    edit_many(p, e_set_target("A", 40), e_set_target("B", 60))
    c = load_config(p)
    assert c.watch("A").target_weight_pct == 40 and c.watch("B").target_weight_pct == 60 and "ACC9" in load_config(cfgfile).accounts
    assert "ticker: A\n    name: A\n    target_weight_pct: 40" in p.read_text() and text.count("ticker:") >= 20


def test_top_scalar_edit_keeps_the_trailing_comment(cfgfile):
    edit_many(cfgfile, e_set_top_scalar("cash_target_pct", 5), e_set_target("AZN.L", 10))
    line = next(l for l in cfgfile.read_text().splitlines() if l.startswith("cash_target_pct"))
    assert line.startswith("cash_target_pct: 5")


def test_set_target_alone_that_breaks_the_100_sum_is_rolled_back_untouched(cfgfile):
    before = cfgfile.read_text()
    with pytest.raises(ConfigError, match="sum to 100"):
        edit_many(cfgfile, e_set_target("AZN.L", 8))
    assert cfgfile.read_text() == before                                     # rolled back byte-for-byte
    assert cfgfile.with_suffix(".yaml.bak").read_text() == before


def test_a_balanced_batch_commits_in_one_transaction_and_preserves_comments(cfgfile):
    before = cfgfile.read_text()
    edit_many(cfgfile, e_set_target("AZN.L", 8), e_set_target("SHEL.L", 2))      # moves 2pp from AZN to SHEL: sum stays 100
    c = load_config(cfgfile)
    assert c.watch("AZN.L").target_weight_pct == 8 and c.watch("SHEL.L").target_weight_pct == 2
    after = cfgfile.read_text()
    assert after.count("#") == before.count("#")                                   # not one comment lost
    assert len(after.splitlines()) == len(before.splitlines())                     # replaced in place, nothing duplicated


def test_append_account_adds_one_line_and_refuses_duplicates_and_bad_kinds(cfgfile):
    edit_many(cfgfile, e_append_account({"id": "IWEB_GIA", "broker": "iWeb", "kind": "GIA"}))
    assert load_config(cfgfile).accounts["IWEB_GIA"].kind == "GIA"
    with pytest.raises(ConfigError, match="already exists"):
        edit_many(cfgfile, e_append_account({"id": "IWEB_GIA", "broker": "iWeb", "kind": "GIA"}))
    with pytest.raises(ConfigError, match="kind must be"):
        e_append_account({"id": "X", "kind": "PENSION"})
    with pytest.raises(ConfigError, match="letters, digits"):
        e_append_account({"id": "bad id!", "kind": "GIA"})


def test_apply_portfolio_setup_fresh_start_is_atomic_and_balanced(cfgfile):
    apply_portfolio_setup(cfgfile, accounts=[{"id": "NEW_ISA", "broker": "Test", "kind": "SS_ISA", "flexible": True}],
                          watch_items=[{"ticker": "TSLA", "name": "Tesla", "kind": "stock", "sleeve": "global_stock"}],
                          targets={"VWRP.L": 60, "TSLA": 10}, cash_pct=30, reset_other_targets=True, monthly=250,
                          whole_shares_only=True)
    c = load_config(cfgfile)
    assert c.targets == {"VWRP.L": 0.6, "TSLA": 0.1} and c.cash_target_pct == 30
    assert "NEW_ISA" in c.accounts and c.monthly_contribution_gbp == 250 and c.fractional_shares is False


def test_apply_portfolio_setup_refuses_an_unbalanced_allocation_and_changes_nothing(cfgfile):
    before = cfgfile.read_text()
    with pytest.raises(ConfigError, match="sum to 100"):
        apply_portfolio_setup(cfgfile, targets={"VWRP.L": 60}, cash_pct=10, reset_other_targets=True)
    assert cfgfile.read_text() == before


def test_whole_shares_switch_is_the_inverse_of_fractional_shares(cfgfile):
    set_whole_shares_only(cfgfile, True)
    assert load_config(cfgfile).fractional_shares is False
    set_whole_shares_only(cfgfile, False)
    assert load_config(cfgfile).fractional_shares is True


def test_append_watch_item_still_refuses_duplicates(cfgfile):
    with pytest.raises(ConfigError, match="already in the watchlist"):
        append_watch_item(cfgfile, {"ticker": "MSFT", "name": "Microsoft", "kind": "stock"})
