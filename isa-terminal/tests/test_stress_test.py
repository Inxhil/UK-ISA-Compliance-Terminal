"""Macro Shock Simulator: exact three-layer arithmetic (incl. look-through FX), handbook verdicts, and consistency with the
live recommender. Pure maths on hand-built portfolios, plus an end-to-end run on the demo desk."""
from __future__ import annotations

import shutil
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.config import StressPreset, load_config, parse_handbook_rules
from engine.desk import Desk
from engine.isa_engine import LONDON
from engine.portfolio import Portfolio, Position
from engine.stress_test import (Scenario, StressInputError, fx_effect, known_sectors, parse_pct, run_stress)

ROOT = Path(__file__).resolve().parent.parent

RULES_TXT = """```yaml handbook-rules
position: {max_single_position_pct: 15, max_sector_pct: 40, cap_applies_to: [stock, trust], underweight_trigger_pp: 2.0, overweight_trigger_pp: 3.0}
cash: {reserve_target_pct: 5, max_cash_drag_pct: 8}
drawdown:
  reference_ticker: "REF.L"
  tiers:
    - {drop_pct: 10, deploy_pct_of_reserve: 25}
    - {drop_pct: 20, deploy_pct_of_reserve: 35}
    - {drop_pct: 30, deploy_pct_of_reserve: 40}
risk: {max_drawdown_pct: 35}
```"""
CFG_TXT = """
cash_target_pct: 10
watchlist:
  - {ticker: WORLD.L, name: World ETF, kind: etf, target_weight_pct: 40, usd_exposure_pct: 60, look_through: {Technology: 40, Financial Services: 30, Healthcare: 30}}
  - {ticker: REF.L, name: Reference ETF, kind: etf, target_weight_pct: 0, usd_exposure_pct: 100, look_through: {Technology: 100}}
  - {ticker: UKCO.L, name: UK Co, kind: stock, target_weight_pct: 20, sector: Healthcare}
  - {ticker: USCO, name: US Co, kind: stock, target_weight_pct: 20, sector: Technology}
  - {ticker: MYST.L, name: Mystery fund, kind: etf, target_weight_pct: 10, look_through: {Energy: 100}}
"""


def mkcfg(tmp_path, text=CFG_TXT):
    p = tmp_path / "c.yaml"
    p.write_text(text)
    return load_config(p)


def mkpos(cfg, ticker, value, *, price=1.0, at_cost=False):
    w = cfg.watch(ticker)
    return Position(ticker, w.name, w.kind, value / price, price, price, value, value, 0.0, w.target_weight_pct / 100, w.sector, None, None, {}, at_cost)


def mkpf(cfg, values: dict[str, float], cash: float):
    total = sum(values.values()) + cash
    pos = tuple(Position(t, cfg.watch(t).name, cfg.watch(t).kind, 1, 1, v, v, v, v / total, cfg.watch(t).target_weight_pct / 100,
                         cfg.watch(t).sector, None, None, {}) for t, v in values.items())
    return Portfolio(pos, cash, total, sum(values.values()), sum(values.values()), {}, None, None, 1.0)


SNAPS = {"WORLD.L": SimpleNamespace(beta=1.0, sector=None, drawdown_52w_pct=None),
         "REF.L": SimpleNamespace(beta=1.0, sector=None, drawdown_52w_pct=-3.0),
         "UKCO.L": SimpleNamespace(beta=0.5, sector="Healthcare", drawdown_52w_pct=None),
         "USCO": SimpleNamespace(beta=1.5, sector="Technology", drawdown_52w_pct=None)}
QUOTES = {"UKCO.L": SimpleNamespace(currency="GBP"), "USCO": SimpleNamespace(currency="USD")}


@pytest.fixture
def env(tmp_path):
    cfg = mkcfg(tmp_path)
    return cfg, parse_handbook_rules(RULES_TXT)


def go(env, values, cash, sc, snaps=SNAPS, quotes=QUOTES):
    cfg, rules = env
    return run_stress(mkpf(cfg, values, cash), sc, rules=rules, config=cfg, snaps=snaps, quotes=quotes)


def H(res, t):
    return next(h for h in res.holdings if h.ticker == t)


# ------------------------------------------------------------------------------------------------ layer 1
def test_neutral_scenario_changes_nothing_to_the_penny(env):
    r = go(env, {"WORLD.L": 4000, "USCO": 2000, "UKCO.L": 3000}, 1000, Scenario())
    assert r.total_after == r.total_before == 10000 and r.change_gbp == 0 and r.layers.interaction_gbp == 0
    assert all(h.value_after == h.value_before for h in r.holdings)


def test_layer1_market_shock_scales_by_beta_and_leaves_cash_alone(env):
    r = go(env, {"WORLD.L": 4000, "USCO": 2000, "UKCO.L": 3000}, 1000, Scenario(market_pct=-20))
    assert H(r, "WORLD.L").value_after == pytest.approx(4000 * 0.80)             # beta 1.0
    assert H(r, "USCO").value_after == pytest.approx(2000 * (1 - 0.30))          # beta 1.5 -> -30%
    assert H(r, "UKCO.L").value_after == pytest.approx(3000 * (1 - 0.10))        # beta 0.5 -> -10%
    assert r.cash_gbp == 1000 and r.total_after == pytest.approx(3200 + 1400 + 2700 + 1000)


def test_missing_beta_defaults_to_one_and_is_flagged_config_beta_beats_provider(env):
    r = go(env, {"MYST.L": 1000, "WORLD.L": 1000}, 0, Scenario(market_pct=-10), snaps={"WORLD.L": SNAPS["WORLD.L"]})
    assert H(r, "MYST.L").beta == 1.0 and H(r, "MYST.L").beta_assumed and r.beta_assumed == ("MYST.L",)
    cfg, rules = env
    over = load_config_from(cfg, "WORLD.L", "beta: 2.0")
    r2 = run_stress(mkpf(over, {"WORLD.L": 1000}, 0), Scenario(market_pct=-10), rules=rules, config=over, snaps=SNAPS, quotes={})
    assert H(r2, "WORLD.L").beta == 2.0 and not H(r2, "WORLD.L").beta_assumed and H(r2, "WORLD.L").value_after == pytest.approx(800)


def load_config_from(cfg, ticker, extra):
    p = cfg.root / "o.yaml"
    p.write_text(CFG_TXT.replace(f"{{ticker: {ticker},", f"{{{extra}, ticker: {ticker},"))
    return load_config(p)


def test_a_loss_cannot_exceed_100_percent_and_is_flagged(env):
    snaps = {**SNAPS, "USCO": SimpleNamespace(beta=2.5, sector="Technology", drawdown_52w_pct=None)}
    r = go(env, {"USCO": 1000}, 0, Scenario(market_pct=-50), snaps=snaps)
    assert H(r, "USCO").r_total == -1.0 and H(r, "USCO").value_after == 0 and H(r, "USCO").clamped and r.notes


# ------------------------------------------------------------------------------------------------ layer 2
def test_layer2_sector_shock_uses_look_through_weights(env):
    r = go(env, {"WORLD.L": 1000, "USCO": 1000, "UKCO.L": 1000}, 0, Scenario(sectors={"Technology": -25}))
    assert H(r, "WORLD.L").r_sector == pytest.approx(0.40 * -0.25)               # 40% tech look-through
    assert H(r, "USCO").r_sector == pytest.approx(-0.25)                          # a single tech stock
    assert H(r, "UKCO.L").r_sector == 0                                           # healthcare stock untouched
    assert H(r, "WORLD.L").value_after == pytest.approx(1000 * (1 - 0.10))


def test_sector_names_match_case_insensitively_and_typos_are_reported_not_ignored(env):
    r = go(env, {"WORLD.L": 1000}, 0, Scenario(sectors={"technology": -25, "Tech": -10}))
    assert H(r, "WORLD.L").r_sector == pytest.approx(-0.10) and r.unused_sectors == ("Tech",)


def test_other_and_unclassified_sectors_are_never_shocked(env):
    r = go(env, {"MYST.L": 1000}, 0, Scenario(sectors={"Other": -50, "Unclassified": -50, "Cash": -50}), snaps={})
    assert H(r, "MYST.L").r_sector == 0


# ------------------------------------------------------------------------------------------------ layer 3
@pytest.mark.parametrize("dfx,w,expected", [(-15, 1.0, 1 / 0.85 - 1), (-15, 0.62, (1 / 0.85 - 1) * 0.62), (+15, 1.0, 1 / 1.15 - 1), (0, 1.0, 0.0), (-8, 0.0, 0.0)])
def test_fx_effect_matches_the_specified_formula(dfx, w, expected):
    assert fx_effect(dfx, w) == pytest.approx(expected)


def test_sterling_falling_raises_the_sterling_value_of_usd_exposure(env):
    r = go(env, {"WORLD.L": 1000, "USCO": 1000, "UKCO.L": 1000}, 0, Scenario(gbpusd_pct=-15))
    assert H(r, "WORLD.L").r_fx == pytest.approx((1 / 0.85 - 1) * 0.60)          # config look-through 60% USD
    assert H(r, "USCO").r_fx == pytest.approx(1 / 0.85 - 1) and H(r, "USCO").usd_basis == "usd-listed"
    assert H(r, "UKCO.L").r_fx == 0 and H(r, "UKCO.L").usd_basis == "non-usd-listed"
    assert r.layers.layer3_gbp > 0 and r.change_gbp > 0


def test_a_sterling_rally_hurts_usd_exposure(env):
    r = go(env, {"USCO": 1000}, 0, Scenario(gbpusd_pct=+15))
    assert H(r, "USCO").value_after == pytest.approx(1000 / 1.15)


def test_unknown_usd_exposure_is_listed_not_guessed_as_zero(env):
    r = go(env, {"MYST.L": 1000, "WORLD.L": 1000}, 0, Scenario(gbpusd_pct=-15))
    assert H(r, "MYST.L").usd_weight is None and H(r, "MYST.L").r_fx == 0 and r.usd_unknown == ("MYST.L",)
    assert r.usd_before_pct == pytest.approx(60 * 1000 / 2000)                    # only the known holding counts


def test_stock_currency_code_is_case_sensitive():
    from engine.stress_test import _usd_weight
    from engine.config import WatchItem
    w = WatchItem("X", "X", "stock")
    assert _usd_weight(w, "stock", SimpleNamespace(currency="USD")) == (1.0, "usd-listed")
    assert _usd_weight(w, "stock", SimpleNamespace(currency="usd")) == (0.0, "non-usd-listed")      # not collapsed to USD
    assert _usd_weight(w, "stock", SimpleNamespace(currency=None)) == (None, "unknown")
    assert _usd_weight(WatchItem("E", "E", "etf"), "etf", SimpleNamespace(currency="USD")) == (None, "unknown")


# ------------------------------------------------------------------------------------------------ composition
def test_layers_compose_multiplicatively_and_the_interaction_term_closes_the_gap(env):
    sc = Scenario(market_pct=-20, sectors={"Technology": -25}, gbpusd_pct=-15)
    r = go(env, {"USCO": 1000}, 0, sc)
    h = H(r, "USCO")
    expected = (1 - 0.30) * (1 - 0.25) * (1 / 0.85) - 1                            # beta 1.5, tech -25, usd-listed
    assert h.r_total == pytest.approx(expected) and h.value_after == pytest.approx(1000 * (1 + expected))
    L = r.layers
    assert L.layer1_gbp + L.layer2_gbp + L.layer3_gbp + L.interaction_gbp == pytest.approx(r.change_gbp)
    assert L.layer1_gbp == pytest.approx(-300) and L.layer2_gbp == pytest.approx(-250)


def test_run_is_deterministic(env):
    sc = Scenario(market_pct=-20, sectors={"Technology": -25}, gbpusd_pct=-15)
    a = go(env, {"WORLD.L": 4000, "USCO": 2000}, 500, sc)
    assert a == go(env, {"WORLD.L": 4000, "USCO": 2000}, 500, sc)


# ------------------------------------------------------------------------------------------------ handbook verdicts
@pytest.mark.parametrize("market,status", [(-34.9, "WITHIN"), (-35.0, "BREACH"), (-40, "BREACH"), (-10, "WITHIN"), (+10, "WITHIN")])
def test_tolerance_boundary_is_at_or_beyond(env, market, status):
    r = go(env, {"WORLD.L": 10000}, 0, Scenario(market_pct=market), snaps={"WORLD.L": SNAPS["WORLD.L"], "REF.L": SNAPS["REF.L"]})
    assert r.tolerance.status == status and r.tolerance.limit == 35


def test_tolerance_not_set_is_reported_as_such_never_defaulted(tmp_path):
    cfg = mkcfg(tmp_path)
    rules = parse_handbook_rules(RULES_TXT.replace("risk: {max_drawdown_pct: 35}\n", ""))
    r = run_stress(mkpf(cfg, {"WORLD.L": 1000}, 0), Scenario(market_pct=-50), rules=rules, config=cfg, snaps=SNAPS, quotes={})
    assert r.tolerance.status == "NOT SET" and r.tolerance not in r.triggers


def test_drawdown_tiers_cumulative_and_penny_exact(env):
    # REF.L is 3% below its high now; a -10% shock (beta 1) -> 1 - 0.97*0.90 = 12.7% below: tier 1 only
    r = go(env, {"REF.L": 8765.44}, 1234.56, Scenario(market_pct=-10))
    d = r.drawdown
    assert (d.tiers_before, d.tiers_after) == (0, 1) and d.drawdown_after_pct == pytest.approx(12.7)
    assert d.cumulative_pct == 25 and d.unlocked_gbp == Decimal("308.64") and d.reserve_gbp == Decimal("1234.56")
    assert r.drawdown_check.status == "TRIGGER" and "Tier 1 of 3" in r.drawdown_check.headline and r.drawdown_check.new is True
    # -25%: 1 - 0.97*0.75 = 27.25% -> tiers 1+2 = 60% of the reserve = 740.736 -> 740.74 (half-up to the penny)
    d2 = go(env, {"REF.L": 8765.44}, 1234.56, Scenario(market_pct=-25)).drawdown
    assert d2.tiers_after == 2 and d2.cumulative_pct == 60 and d2.unlocked_gbp == Decimal("740.74") and d2.next_tier_pct == 30
    # -40%: all three tiers release the whole reserve, exactly
    d3 = go(env, {"REF.L": 8765.44}, 1234.56, Scenario(market_pct=-40)).drawdown
    assert d3.tiers_after == 3 and d3.unlocked_gbp == d3.reserve_gbp == Decimal("1234.56") and d3.next_tier_pct is None


def test_drawdown_not_triggered_below_the_first_tier_and_no_reserve_means_zero_pounds(env):
    r = go(env, {"REF.L": 9000}, 1000, Scenario(market_pct=-5))
    assert r.drawdown_check.status == "WITHIN" and r.drawdown.unlocked_gbp == Decimal("0.00") and r.drawdown.tiers_after == 0
    r0 = go(env, {"REF.L": 10000}, 0, Scenario(market_pct=-40))
    assert r0.drawdown.tiers_after == 3 and r0.drawdown.unlocked_gbp == Decimal("0.00")


def test_a_rally_cannot_produce_a_negative_drawdown(env):
    d = go(env, {"REF.L": 10000}, 0, Scenario(market_pct=+30)).drawdown
    assert d.drawdown_after_pct == 0 and d.tiers_after == 0


def test_reference_assumptions_are_disclosed(env):
    r = go(env, {"WORLD.L": 1000}, 100, Scenario(market_pct=-30), snaps={"WORLD.L": SNAPS["WORLD.L"]})
    assert any("52-week high is unknown" in a for a in r.drawdown.assumed) and any("beta assumed" in a for a in r.drawdown.assumed)


def test_single_position_cap_applies_to_the_kinds_the_handbook_lists_not_all(env):
    # an ETF at 60% is exempt (core sleeve); a stock at 30% is not
    r = go(env, {"WORLD.L": 6000, "USCO": 3000}, 1000, Scenario())
    caps = [c for c in r.checks if c.rule == "R-CAP-01"]
    assert [c.subject for c in caps] == ["USCO"] and caps[0].new is False          # already over before any shock


def test_a_shock_can_push_a_name_over_the_cap_and_is_marked_new(env):
    # USCO is 14% today (under the 15% cap). Sterling -20% lifts its sterling value 25% while cash and the UK stock stand still
    r = go(env, {"USCO": 1400, "UKCO.L": 4000}, 4600, Scenario(gbpusd_pct=-20))
    usco = next(c for c in r.checks if c.rule == "R-CAP-01" and c.subject == "USCO")
    assert usco.new is True and usco.value == pytest.approx(1750 / 10350 * 100) and usco.value > 15 and usco.limit == 15
    assert "R-CAP-01 USCO 16.9% > 15% single-position cap" in usco.headline
    assert next(c for c in r.checks if c.subject == "UKCO.L").new is False         # the UK stock was already over


def test_sector_cap_uses_post_shock_look_through_exposure(env):
    # Technology is 35% today (REF.L 100% tech + 40% of WORLD.L). A Healthcare crash shrinks the OTHER slices, so tech's
    # share rises past 40% - and the tech slice of WORLD.L itself must not shrink with it.
    r = go(env, {"WORLD.L": 2500, "REF.L": 2500, "UKCO.L": 3000}, 2000, Scenario(sectors={"Healthcare": -50}))
    sec = [c for c in r.checks if c.rule == "R-CAP-02"]
    assert H(r, "WORLD.L").value_after == pytest.approx(2500 * (1 - 0.3 * 0.5)) and H(r, "UKCO.L").value_after == pytest.approx(1500)
    assert sec and sec[0].subject == "Technology" and sec[0].new is True
    assert sec[0].value == pytest.approx((2500 + 1000) / (2125 + 2500 + 1500 + 2000) * 100)


def test_drift_is_reported_in_percentage_points_against_target(env):
    r = go(env, {"WORLD.L": 4000, "USCO": 2000, "UKCO.L": 2000, "MYST.L": 1000}, 1000, Scenario(market_pct=-30))
    assert H(r, "WORLD.L").drift_pp == pytest.approx((H(r, "WORLD.L").weight_after - 0.40) * 100)
    assert any(c.rule == "R-REB-01" and "pp vs target" in c.headline for c in r.checks)


def test_cash_weight_rising_past_the_drag_limit_is_a_rule_trigger(env):
    r = go(env, {"WORLD.L": 9000}, 700, Scenario(market_pct=-30))                   # cash 7.2% -> 10.1%
    c = [x for x in r.checks if x.rule == "R-CSH-01"]
    assert c and c[0].new is True and c[0].value > 8


def test_weights_after_shock_sum_to_one_with_cash(env):
    r = go(env, {"WORLD.L": 4000, "USCO": 2000, "UKCO.L": 3000}, 1000, Scenario(market_pct=-20, gbpusd_pct=-15))
    assert sum(h.weight_after for h in r.holdings) + r.cash_gbp / r.total_after == pytest.approx(1.0)
    assert sum(h.weight_before for h in r.holdings) + r.cash_gbp / r.total_before == pytest.approx(1.0)


# ------------------------------------------------------------------------------------------------ inputs
@pytest.mark.parametrize("text,v", [("-20", -20), ("−20%", -20), ("+5", 5), (" 12.5 % ", 12.5), ("", 0), (None, 0), (".5", 0.5), ("0", 0)])
def test_parse_pct_accepts_common_forms(text, v):
    assert parse_pct(text) == v


@pytest.mark.parametrize("bad", ["abc", "--5", "5%%", "1e3", "12,5", "- 5 5"])
def test_parse_pct_rejects_garbage_loudly(bad):
    with pytest.raises(StressInputError):
        parse_pct(bad)


@pytest.mark.parametrize("sc", [Scenario(market_pct=-100), Scenario(market_pct=-120), Scenario(gbpusd_pct=-100),
                                Scenario(sectors={"Technology": -100}), Scenario(market_pct=float("nan")), Scenario(market_pct=float("-inf"))])
def test_impossible_shocks_are_refused_not_clamped(env, sc):
    with pytest.raises(StressInputError):
        go(env, {"WORLD.L": 1000}, 0, sc)


def test_preset_becomes_a_scenario():
    p = StressPreset("x", "X", -25, {"Technology": -10}, -15, "note")
    s = Scenario.from_preset(p)
    assert (s.name, s.market_pct, dict(s.sectors), s.gbpusd_pct, s.preset_id, s.note) == ("X", -25, {"Technology": -10}, -15, "x", "note")


def test_known_sectors_lists_look_through_and_single_stock_sectors(env):
    names = known_sectors(env[0])
    assert {"Technology", "Healthcare", "Energy", "Financial Services"} <= set(names) and not set(names) & {"Cash", "Other"}


# ------------------------------------------------------------------------------------------------ end-to-end on the demo desk
@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    d = tmp_path_factory.mktemp("stress")
    for f in ("config.yaml", "handbook.md"):
        shutil.copy(ROOT / (f if f != "config.yaml" or not (ROOT / "config.example.yaml").exists() else "config.example.yaml"), d / f)
    shutil.copytree(ROOT / "data", d / "data", ignore=shutil.ignore_patterns("samples"))
    desk = Desk(d / "config.yaml", mode="demo", now_fn=lambda: datetime(2026, 11, 18, 15, 36, tzinfo=LONDON))
    return desk.refresh()


def test_every_shipped_preset_runs_on_the_demo_portfolio(demo):
    st = demo
    assert len(st.config.stress_presets) == 3
    for p in st.config.stress_presets:
        r = run_stress(st.portfolio, Scenario.from_preset(p), rules=st.rules, config=st.config, snaps=st.snaps, quotes=st.quotes)
        assert r.total_before == pytest.approx(st.portfolio.total_gbp) and r.total_after > 0
        assert r.drawdown_check.rule == "R-DD-01" and r.tolerance.limit == 35
        assert 0 <= r.usd_before_pct <= 100 and not r.unused_sectors
        assert H(r, "VUAG.L").usd_weight == 1.0 and H(r, "VUAG.L").usd_basis == "config"


def test_gbp_drop_preset_cushions_the_unhedged_us_etf_in_sterling(demo):
    st = demo
    p = next(x for x in st.config.stress_presets if x.id == "ukmini_2022")
    r = run_stress(st.portfolio, Scenario.from_preset(p), rules=st.rules, config=st.config, snaps=st.snaps, quotes=st.quotes)
    v = H(r, "VUAG.L")
    assert v.r_fx == pytest.approx(1 / (1 - 0.08) - 1) and v.r_fx > 0 and v.r_total > v.r_market


def test_zero_shock_cap_checks_agree_with_the_live_recommender(demo):
    """The simulator must apply the same R-CAP-01 / R-CAP-02 logic as the live signals (no second opinion)."""
    st = demo
    r = run_stress(st.portfolio, Scenario(), rules=st.rules, config=st.config, snaps=st.snaps, quotes=st.quotes)
    sim_pos = {c.subject for c in r.checks if c.rule == "R-CAP-01"}
    live_pos = {s.ticker for s in st.signals if s.action == "TRIM WARNING" and "R-CAP-01" in s.rules}
    assert sim_pos == live_pos
    sim_sec = {c.subject for c in r.checks if c.rule == "R-CAP-02"}
    live_sec = {s.metrics["sector"] for s in st.signals if "R-CAP-02" in s.rules and s.id.startswith("SECTOR")}
    assert sim_sec == live_sec


# ------------------------------------------------------------------------------------------------ experience levels
JARGON = __import__("re").compile(r"\bRSI\b|\bPEG\b|\bSMA\b|R-[A-Z]{3}-\d{2}|\bOCF\b|\bDCA\b|look-through|\bpp\b|\bconviction\b|\bbeta\b|β|\bdrawdown\b|§", __import__("re").I)


def _scenarios():
    return [Scenario(), Scenario(market_pct=-20), Scenario(market_pct=-40, sectors={"Technology": -25}, gbpusd_pct=-15),
            Scenario(market_pct=+15, gbpusd_pct=+10), Scenario(sectors={"Tech": -10}), Scenario(market_pct=-30, gbpusd_pct=-8)]


def test_beginner_wording_has_no_jargon_rule_ids_or_units_for_any_scenario(env):
    from engine.literacy import stress_view
    cfg, rules = env
    for sc in _scenarios():
        for values, cash in (({"WORLD.L": 4000, "USCO": 2000, "UKCO.L": 3000, "REF.L": 500}, 500), ({"USCO": 1400, "UKCO.L": 4000}, 4600)):
            r = go(env, values, cash, sc)
            for tone, text in stress_view(r, "beginner", rules):
                assert not JARGON.search(text), (sc.name, text)


def test_levels_change_wording_never_numbers(env):
    from engine.literacy import stress_view
    cfg, rules = env
    r = go(env, {"WORLD.L": 4000, "USCO": 2000, "UKCO.L": 3000, "REF.L": 800}, 200, Scenario(market_pct=-40, sectors={"Technology": -20}, gbpusd_pct=-15))
    beg, mid, adv = (" ".join(t for _, t in stress_view(r, lv, rules)) for lv in ("beginner", "intermediate", "advanced"))
    assert f"{abs(r.change_pct):.1f}%" in beg and f"{abs(r.change_pct):.1f}%" in mid and f"{r.change_pct:+.1f}%" in adv
    assert "R-DD-01" in adv and "R-DD-01" not in mid and "R-DD-01" not in beg
    assert "market × β" in adv and "market × β" not in mid
    assert "BREACH" in adv and "tolerance" in mid


def test_every_view_ends_with_the_not_advice_line_and_never_imperative(env):
    from engine.literacy import stress_view
    cfg, rules = env
    r = go(env, {"WORLD.L": 4000, "USCO": 2000}, 500, Scenario(market_pct=-30))
    for lv in ("beginner", "intermediate", "advanced"):
        lines = stress_view(r, lv, rules)
        assert "not" in lines[-1][1] and ("advice" in lines[-1][1])
        text = " ".join(t for _, t in lines).lower()
        assert not any(w in text for w in ("you should", "you must", "sell ", "buy now", "we recommend"))


# ------------------------------------------------------------------------------------------------ co-pilot + sector text
def test_parse_sector_text_matches_names_flags_typos_and_rejects_garbage():
    from engine.stress_test import parse_sector_text
    known = ["Technology", "Energy", "Financial Services"]
    out, warns = parse_sector_text("technology -25, Energy: -10; financial services=5%", known)
    assert out == {"Technology": -25.0, "Energy": -10.0, "Financial Services": 5.0} and warns == []
    out, warns = parse_sector_text("Tech -5", known)
    assert out == {"Tech": -5.0} and "did you mean Technology" in warns[0]
    assert parse_sector_text("", known) == ({}, []) and parse_sector_text(None, known) == ({}, [])
    for bad in ("Technology", "-25", "Energy -10, oops"):
        with pytest.raises(StressInputError):
            parse_sector_text(bad, known)


def test_the_copilot_lists_runs_and_explains_scenarios_in_rule_language(demo):
    from engine.copilot import CoPilot, HELP
    from engine.desk import Desk
    st = demo
    assert "stress" in HELP
    cp = CoPilot.__new__(CoPilot)
    cp.desk = SimpleNamespace(last=st)
    lst = cp.respond("stress", st)
    assert "covid_2020" in lst and "tech_rates_2022" in lst and "ukmini_2022" in lst
    out = cp.respond("stress covid", st)
    assert "COVID" in out and "R-DD-01" in out and "§2" in out and "DEMO DATA" in out
    custom = cp.respond("stress -20 gbp -10", st)
    assert "Custom" in custom and "ISA value" in custom
    assert "couldn't read" in cp.respond("stress banana", st) and "-100%" in cp.respond("stress -120", st)
    assert not any(w in out.lower() for w in ("you should", "you must", "we recommend"))
