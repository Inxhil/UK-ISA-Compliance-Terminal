"""R-DAT-01: hand-maintained fund data must be re-checked; stale or undated data is flagged, never assumed fresh."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from engine.config import HandbookRules, load_config, parse_handbook_rules
from engine.freshness import StaleFund, stale_funds
from engine.isa_engine import LONDON
from engine.literacy import render_signal, rule_summary
from engine.recommender import generate_signals
from test_recommender import CFG, NOW, ctx

ROOT = Path(__file__).resolve().parent.parent


def cfg(tmp_path, extra=""):
    p = tmp_path / "c.yaml"
    p.write_text(f"""cash_target_pct: 0
watchlist:
  - {{ticker: FUND.L, name: F, kind: etf, target_weight_pct: 40, ter_pct: 0.2, factsheet_as_of: 2026-07-01, look_through: {{Technology: 100}}}}
  - {{ticker: UNDATED.L, name: U, kind: etf, target_weight_pct: 30, look_through: {{Energy: 100}}}}
  - {{ticker: BARE.L, name: B, kind: etf, target_weight_pct: 10}}
  - {{ticker: TRUST.L, name: T, kind: trust, target_weight_pct: 10, ter_pct: 0.4, factsheet_as_of: 2026-11-01}}
  - {{ticker: STOCK, name: S, kind: stock, target_weight_pct: 10, sector: Technology}}
{extra}""")
    return load_config(p)


def test_age_boundary_is_strictly_greater_than_the_limit(tmp_path):
    c = cfg(tmp_path)
    assert [s.ticker for s in stale_funds(c, ["FUND.L"], date(2026, 7, 1) + __import__("datetime").timedelta(days=120), 120)] == []
    s = stale_funds(c, ["FUND.L"], date(2026, 7, 1) + __import__("datetime").timedelta(days=121), 120)
    assert s == [StaleFund("FUND.L", "2026-07-01", 121)]


def test_undated_hand_maintained_data_is_reported_never_assumed_fresh(tmp_path):
    s = stale_funds(cfg(tmp_path), ["UNDATED.L"], date(2026, 11, 18), 120)
    assert s == [StaleFund("UNDATED.L", None, None)] and "no refresh date recorded" in s[0].describe(120)


def test_funds_with_nothing_hand_maintained_and_single_stocks_are_never_flagged(tmp_path):
    assert stale_funds(cfg(tmp_path), ["BARE.L", "STOCK", "UNKNOWN.L"], date(2030, 1, 1), 120) == []


def test_a_future_dated_refresh_is_not_stale_and_order_is_oldest_first(tmp_path):
    c = cfg(tmp_path)
    assert stale_funds(c, ["TRUST.L"], date(2026, 10, 1), 120) == []
    out = stale_funds(c, ["TRUST.L", "FUND.L", "UNDATED.L"], date(2027, 6, 1), 120)
    assert [s.ticker for s in out] == ["UNDATED.L", "FUND.L", "TRUST.L"]                  # undated first, then oldest


def test_duplicates_in_the_ticker_list_are_reported_once(tmp_path):
    assert len(stale_funds(cfg(tmp_path), ["FUND.L", "FUND.L"], date(2027, 6, 1), 120)) == 1


def test_the_signal_fires_on_held_funds_cites_the_rule_and_lists_them():
    late = datetime(2027, 3, 31, 12, tzinfo=LONDON)                                       # 133 days after the 2026-11-18 refresh
    sig = [s for s in generate_signals(ctx(now=late)) if s.id == "DATA:FACTSHEET"]
    assert len(sig) == 1 and sig[0].action == "DATA NOTICE" and sig[0].severity == "LOW" and sig[0].rules == ("R-DAT-01",)
    assert "133 Days Old" in sig[0].detail and "Limit 120" in sig[0].detail
    assert any("last refreshed 2026-11-18 (133 days ago; limit 120)" in r for r in sig[0].rationale)
    assert set(sig[0].metrics["stale"]) <= {w.ticker for w in CFG.watchlist if w.is_fund}


def test_no_signal_while_the_data_is_fresh():
    assert not [s for s in generate_signals(ctx(now=NOW)) if s.id == "DATA:FACTSHEET"]


def test_the_limit_comes_from_the_handbook_not_the_code():
    late = datetime(2027, 3, 31, 12, tzinfo=LONDON)
    base = ctx(now=late)
    relaxed = parse_handbook_rules("```yaml handbook-rules\nfreshness: {max_age_days: 400}\n```")
    c2 = type(base)(**{**base.__dict__, "rules": relaxed})
    assert not [s for s in generate_signals(c2) if s.id == "DATA:FACTSHEET"]


def test_wording_by_level_never_leaks_jargon_to_a_beginner():
    late = datetime(2027, 3, 31, 12, tzinfo=LONDON)
    s = next(x for x in generate_signals(ctx(now=late)) if x.id == "DATA:FACTSHEET")
    r = HandbookRules()
    beg, mid, adv = (render_signal(s, lv, r) for lv in ("beginner", "intermediate", "advanced"))
    assert "R-DAT-01" not in beg.headline and "R-DAT-01" not in beg.meaning and beg.meaning
    assert adv.rules_line == "R-DAT-01" and "120 days" in mid.rules_line and "R-DAT-01" not in mid.rules_line
    assert rule_summary("R-DAT-01", r).startswith("Fund details kept by hand")
