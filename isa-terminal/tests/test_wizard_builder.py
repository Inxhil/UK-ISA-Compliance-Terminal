"""Setup wizard v0.3: live ticker validation (VUAG -> VUAG.L, GBp/GBP scaling), share-count or £-value entry, optional ISA cost /
required GIA cost, running allocation total, remainder to cash, and atomic, backed-up, all-or-nothing writes."""
from __future__ import annotations

import csv
import os
import stat
from datetime import datetime
from decimal import Decimal as Dec
from pathlib import Path
from types import SimpleNamespace

import pytest

import setup_isa as W
from conftest import build_project
from engine import portfolio_builder as PB
from engine.config import load_config
from engine.isa_engine import LONDON
from engine.portfolio import load_holdings_csv

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=LONDON)


# ------------------------------------------------------------------------------------------------ a fake market
def Q(price_gbp, raw="GBP", currency="GBP", native=None, provider="YF", note=None):
    return SimpleNamespace(price_native=native if native is not None else (price_gbp if price_gbp is not None else 1.0), price_gbp=price_gbp,
                           currency=currency, raw_currency=raw, provider=provider, note=note, is_non_security=False, fx_rate=None)


class FakeMI:
    TABLE = {"VUAG.L": Q(92.50), "VWRP.L": Q(138.30), "AZN.L": Q(136.28, raw="GBp", native=136.28), "MSFT": Q(380.0, raw="USD", currency="USD", native=501.69),
             "BP": Q(27.0, raw="USD", currency="USD", native=36.0), "BP.L": Q(4.5, raw="GBp", native=4.5), "WEIRD.L": Q(None, raw="GBx", currency=None, note="unrecognised currency 'GBx'"),
             "SMT.L": Q(10.50, raw="GBp", native=10.5)}

    def __init__(self, offline=False):
        self.offline, self.asked = offline, []

    def quotes(self, tickers):
        self.asked += list(tickers)
        return {} if self.offline else {t: self.TABLE[t] for t in tickers if t in self.TABLE}

    def status(self):
        return SimpleNamespace(label="OFFLINE" if self.offline else "LIVE")

    def search(self, q):
        return [{"symbol": "VUAG.L", "description": "Vanguard S&P 500 UCITS ETF"}, {"symbol": "VUSA.L", "description": "Vanguard S&P 500 (Dist)"}] if q.lower().startswith("vu") else []

    def info(self, t):
        return SimpleNamespace(value={"quoteType": "ETF", "longName": "Vanguard S&P 500 UCITS ETF"} if t.startswith("VU") else {"quoteType": "EQUITY", "longName": t})


MI = FakeMI()
WATCH = {w.ticker: w for w in load_config(build_project(Path("/tmp/_wb_probe")) / "config.yaml").watchlist}


# ------------------------------------------------------------------------------------------------ pure helpers
@pytest.mark.parametrize("typed,sym", [("VUAG.L", "VUAG.L"), ("vuag.l", "VUAG.L"), ("LON:VUAG", "VUAG.L"), ("VUAG:LSE", "VUAG.L"), ("MSFT", "MSFT"), (" msft ", "MSFT")])
def test_validate_resolves_what_people_type(typed, sym):
    c = PB.validate_ticker(typed, FakeMI(), WATCH)
    assert c.ok and c.ticker == sym and c.price_gbp and not c.offline


def test_a_bare_uk_symbol_is_corrected_to_the_london_listing_and_says_so():
    c = PB.validate_ticker("VUAG", FakeMI(), WATCH)
    assert c.ok and c.ticker == "VUAG.L" and c.corrected_from == "VUAG" and "isn't a symbol on its own" in c.message and "VUAG.L" in c.message


def test_the_pence_conversion_is_verified_and_shown_case_sensitively():
    pence = PB.validate_ticker("AZN.L", FakeMI(), WATCH)
    assert pence.raw_currency == "GBp" and pence.price_gbp == 136.28 and "GBp" in pence.unit_line and "÷ 100" in pence.unit_line
    pounds = PB.validate_ticker("VUAG.L", FakeMI(), WATCH)
    assert pounds.raw_currency == "GBP" and "no conversion" in pounds.unit_line
    usd = PB.validate_ticker("MSFT", FakeMI(), WATCH)
    assert usd.currency == "USD" and "USD" in usd.unit_line


def test_an_unrecognised_currency_code_is_refused_not_guessed():
    c = PB.validate_ticker("WEIRD.L", FakeMI(), WATCH)
    assert not c.ok and "refuses to guess" in c.message and "GBx" in c.message and c.price_gbp is None


def test_an_ambiguous_symbol_offers_both_listings():
    c = PB.validate_ticker("BP", FakeMI(), WATCH)
    assert c.ok and c.ticker == "BP" and c.alternatives == ("BP.L",) and "also a listing: BP.L" in c.message


def test_an_unknown_symbol_fails_with_suggestions_from_search():
    c = PB.validate_ticker("VUAGG", FakeMI(), WATCH)
    assert not c.ok and c.ticker is None and "no data provider has a price" in c.message
    c2 = PB.validate_ticker("VUXX", FakeMI(), WATCH)
    assert not c2.ok and "VUAG.L" in c2.message and c2.alternatives[0] == "VUAG.L"


def test_offline_validation_says_it_could_not_verify_and_still_uses_your_universe_to_correct():
    c = PB.validate_ticker("VUAG", FakeMI(offline=True), WATCH)
    assert c.ok and c.offline and c.ticker == "VUAG.L" and "not verified" in c.message and "matches VUAG.L in your watchlist" in c.message
    c2 = PB.validate_ticker("ZZZZ", FakeMI(offline=True), WATCH)
    assert c2.ok and c2.offline and c2.ticker == "ZZZZ"


@pytest.mark.parametrize("bad", ["", "   ", "CASH", "bad!sym", "x" * 40])
def test_invalid_symbols_are_rejected_before_any_lookup(bad):
    mi = FakeMI()
    c = PB.validate_ticker(bad, mi, WATCH)
    assert not c.ok and "valid ticker" in c.message and mi.asked == []


def test_no_market_object_means_unverified_but_still_corrected_from_the_watchlist():
    c = PB.validate_ticker("VUAG", None, WATCH)
    assert c.ok and c.offline and c.ticker == "VUAG.L"


def test_a_feed_that_raises_is_treated_as_unable_to_verify_not_a_crash():
    class Boom(FakeMI):
        def quotes(self, t):
            raise RuntimeError("network down")
    c = PB.validate_ticker("MSFT", Boom(), WATCH)
    assert c.ok and c.offline


def test_a_new_ticker_comes_with_a_ready_config_entry():
    c = PB.validate_ticker("BP.L", FakeMI(), WATCH)
    assert c.item["ticker"] == "BP.L" and c.item["kind"] in ("stock", "etf", "trust") and c.item["sleeve"]
    assert PB.validate_ticker("VWRP.L", FakeMI(), WATCH).item == {}                  # already in the universe


def test_units_from_value_is_exact_and_whole_share_mode_reports_the_leftover():
    assert PB.units_from_value(Dec("1000"), 92.5) == (Dec("10.810811"), Dec("-0.00")) or PB.units_from_value(Dec("1000"), 92.5)[0] == Dec("10.810811")
    u, left = PB.units_from_value(Dec("1000"), 92.5, whole_only=True)
    assert u == 10 and left == Dec("75.00")
    with pytest.raises(PB.BuilderError):
        PB.units_from_value(Dec("100"), 0)


@pytest.mark.parametrize("cost,price,flag", [("136.28", 136.28, False), ("13628", 136.28, True), ("1.3628", 136.28, True), ("100", 136.28, False), ("20000", 136.28, True), ("5000", 136.28, False),
                                             ("1", None, False), ("50", 1.0, True)])
def test_cost_scale_warning_flags_pence_pound_mixups(cost, price, flag):
    assert bool(PB.cost_scale_warning(Dec(cost), price)) is flag


def test_parsers():
    assert PB.parse_wrapper("1") == "ISA" and PB.parse_wrapper("lisa") == "LISA" and PB.parse_wrapper("", "GIA") == "GIA"
    with pytest.raises(PB.BuilderError):
        PB.parse_wrapper("pension")
    assert PB.parse_decimal("£1,234.50") == Dec("1234.50") and PB.parse_decimal("") is None
    for bad in ("abc", "0", "-5", "nan"):
        with pytest.raises(PB.BuilderError):
            PB.parse_decimal(bad)
    assert PB.parse_decimal("0", positive=False) == 0


def test_account_ids_are_short_and_unique():
    assert PB.account_id("Trading 212", "ISA", []) == "T212_ISA" and PB.account_id("Interactive Investor", "GIA", []) == "II_GIA"
    assert PB.account_id("Hargreaves Lansdown", "LISA", []) == "HL_LISA"
    assert PB.account_id("Vanguard", "ISA", ["VANG_ISA"]) == "VANG_ISA2" and PB.account_id("", "GIA", []) == "ACC_GIA"


def test_allocation_status_and_the_running_line():
    s = PB.allocation_status({"A": 40, "B": 20}, 5)
    assert (s.allocated, s.remainder, s.over, s.complete) == (65, 35, False, False) and "Allocated: 65% / 100%" in s.line and "35% unallocated" in s.line
    assert PB.allocation_status({"A": 95}, 5).complete and PB.allocation_status({"A": 101}, 0).over and "OVER by 1%" in PB.allocation_status({"A": 101}).line


def test_suggested_targets_always_total_exactly_100_with_the_cash_sleeve():
    t, c = PB.suggest_targets({"A": 3000.0, "B": 3333.0, "C": 1234.0}, 500.0)
    assert round(sum(t.values()) + c, 6) == 100.0 and all(v % 0.5 == 0 for v in t.values()) and c % 0.5 == 0
    assert PB.suggest_targets({}, 0.0) == ({}, 0.0)
    t2, c2 = PB.suggest_targets({"A": 100.0}, 0.0)
    assert t2 == {"A": 100.0} and c2 == 0.0


def test_merge_draft_weights_the_cost_and_unknown_is_contagious():
    ds: list = []
    PB.merge_draft(ds, PB.HoldingDraft("X", "T", Dec(10), Dec(100), "a", 1000.0))
    PB.merge_draft(ds, PB.HoldingDraft("X", "T", Dec(10), Dec(120), "b", 1200.0))
    assert len(ds) == 1 and ds[0].quantity == 20 and ds[0].cost_gbp == 110 and ds[0].value_gbp == 2200 and ds[0].note == "a; b"
    PB.merge_draft(ds, PB.HoldingDraft("X", "T", Dec(5), None, "", None))
    assert ds[0].cost_gbp is None and ds[0].value_gbp is None


def test_draft_rows_blank_means_unknown_and_cash_rows_use_unit_cost():
    rows = PB.draft_rows([PB.HoldingDraft("A", "T", Dec("1.5"), None, "n")], {"A": Dec("12.345"), "B": Dec(0)}, ["account", "ticker", "quantity", "avg_cost_gbp", "as_of", "note"], "2026-11-18")
    assert rows[0]["avg_cost_gbp"] == "" and rows[0]["quantity"] == "1.5" and rows[1] == {"account": "A", "ticker": "CASH", "quantity": "12.35", "avg_cost_gbp": "1",
                                                                                          "as_of": "2026-11-18", "note": "uninvested cash"} and len(rows) == 2


# ------------------------------------------------------------------------------------------------ scripted builder
@pytest.fixture
def proj(tmp_path):
    return build_project(tmp_path / "p")


def run(proj, **ans):
    return W.run_portfolio_builder(proj, answers=ans, interactive=False, out=lambda s: None, now=NOW, mi=FakeMI())


def rows(proj):
    return list(csv.DictReader(open(proj / "data" / "holdings.csv", encoding="utf-8")))


BASE = dict(builder_mode="fresh",
            accounts=[{"id": "MY_ISA", "broker": "My Broker", "wrapper": "ISA", "flexible": True}, {"id": "MY_LISA", "broker": "My Broker", "wrapper": "LISA"},
                      {"id": "MY_GIA", "broker": "My Broker", "wrapper": "GIA"}],
            holdings=[{"account": "MY_ISA", "ticker": "VUAG", "shares": "10"},                      # bare symbol -> VUAG.L, no cost
                      {"account": "MY_ISA", "ticker": "AZN.L", "value": "1362.80"},              # £ value -> shares
                      {"account": "MY_LISA", "ticker": "VWRP.L", "shares": "5", "cost": "120"},
                      {"account": "MY_GIA", "ticker": "MSFT", "shares": "3", "cost": "300"}],
            cash={"MY_ISA": "250"})


def test_fresh_start_writes_holdings_config_and_clears_the_sample(proj):
    sample_cfg = load_config(proj / "config.yaml")
    assert set(sample_cfg.accounts) >= {"T212_ISA", "HL_GIA"}
    res = run(proj, **BASE, targets="current")
    assert res.fresh and [h.ticker for h in res.holdings] == ["VUAG.L", "AZN.L", "VWRP.L", "MSFT"]
    hr = {(r["account"], r["ticker"]): r for r in rows(proj)}
    assert hr[("MY_ISA", "VUAG.L")]["quantity"] == "10" and hr[("MY_ISA", "VUAG.L")]["avg_cost_gbp"] == ""        # ISA cost optional -> unknown
    assert hr[("MY_ISA", "AZN.L")]["quantity"] == "10" and "estimated from £1,362.80 at £136.28" in hr[("MY_ISA", "AZN.L")]["note"]   # 1362.80 / 136.28 = 10
    assert hr[("MY_LISA", "VWRP.L")]["avg_cost_gbp"] == "120" and hr[("MY_GIA", "MSFT")]["avg_cost_gbp"] == "300"
    assert hr[("MY_ISA", "CASH")]["quantity"] == "250" and hr[("MY_ISA", "CASH")]["avg_cost_gbp"] == "1" and len(hr) == 5
    cfg = load_config(proj / "config.yaml")                                                              # valid: weights + cash == 100
    assert set(cfg.accounts) == {"MY_ISA", "MY_LISA", "MY_GIA"} and cfg.accounts["MY_ISA"].flexible and cfg.accounts["MY_GIA"].kind == "GIA"
    assert abs(sum(w.target_weight_pct for w in cfg.watchlist) + cfg.cash_target_pct - 100) < 1e-9
    assert {"VUAG.L", "AZN.L", "VWRP.L"} <= set(cfg.targets) and "MSFT" not in cfg.targets                 # GIA stock: not part of the ISA weights
    assert (proj / "data" / "holdings.csv.bak").exists() and (proj / "config.yaml.bak").exists()
    assert (proj / "data" / "contributions.csv").read_text().strip() == "date,account,type,amount_gbp,note"      # sample ledger cleared


def test_the_holdings_load_back_through_the_normal_loader(proj):
    run(proj, **BASE, targets="current")
    cfg = load_config(proj / "config.yaml")
    hs = load_holdings_csv(cfg.holdings_csv, cfg.accounts)
    assert {(h.account, h.ticker): h.avg_cost_gbp for h in hs}[("MY_ISA", "VUAG.L")] is None


def test_allocation_weights_follow_live_values_and_the_remainder_lands_in_cash(proj):
    run(proj, **BASE, targets="current")
    cfg = load_config(proj / "config.yaml")
    total = 10 * 92.50 + 1362.80 + 5 * 138.30 + 250
    assert cfg.watch("VUAG.L").target_weight_pct == pytest.approx(round(925 / total * 200) / 2, abs=0.5)
    assert cfg.cash_target_pct == pytest.approx(round(250 / total * 200) / 2, abs=0.5)


def test_explicit_targets_with_the_remainder_assigned_to_cash(proj):
    res = run(proj, **BASE, targets={"VUAG.L": 40, "AZN.L": 20, "VWRP.L": 10}, remainder_to_cash=True)
    cfg = load_config(proj / "config.yaml")
    assert res.cash_pct == 30 and cfg.cash_target_pct == 30 and cfg.watch("VUAG.L").target_weight_pct == 40
    assert "Allocated: 100% / 100%" in " ".join(res.actions)


def test_an_unallocated_remainder_always_ends_in_cash_so_the_config_stays_valid(proj):
    run(proj, **BASE, targets={"VUAG.L": 50})
    cfg = load_config(proj / "config.yaml")
    assert cfg.cash_target_pct == 50 and cfg.watch("VUAG.L").target_weight_pct == 50


def test_over_allocation_is_refused_and_no_file_changes(proj):
    before = {f: (proj / f).read_bytes() for f in ("config.yaml", "data/holdings.csv", "data/contributions.csv")}
    with pytest.raises(PB.BuilderError, match="over-allocated by 10%"):
        run(proj, **BASE, targets={"VUAG.L": 70, "AZN.L": 40})
    assert {f: (proj / f).read_bytes() for f in before} == before and not (proj / "config.yaml.bak").exists()


@pytest.mark.parametrize("bad,match", [
    ({"holdings": [{"account": "MY_GIA", "ticker": "MSFT", "shares": "3"}]}, "GIA needs a cost"),
    ({"holdings": [{"account": "MY_ISA", "ticker": "AZN.L", "shares": "1", "cost": "13628"}]}, "PENCE"),
    ({"holdings": [{"account": "MY_ISA", "ticker": "BP", "shares": "1"}]}, "ambiguous"),
    ({"holdings": [{"account": "MY_ISA", "ticker": "NOSUCH", "shares": "1"}]}, "no data provider has a price"),
    ({"holdings": [{"account": "MY_ISA", "ticker": "WEIRD.L", "shares": "1"}]}, "refuses to guess"),
    ({"holdings": [{"account": "NOPE", "ticker": "VUAG.L", "shares": "1"}]}, "unknown account"),
    ({"holdings": [{"account": "MY_ISA", "ticker": "VUAG.L"}]}, "number of shares or a £ value"),
    ({"holdings": [{"account": "MY_ISA", "ticker": "VUAG.L", "shares": "0"}]}, "greater than zero"),
])
def test_bad_scripted_input_fails_loudly_and_touches_nothing(proj, bad, match):
    before = {f: (proj / f).read_bytes() for f in ("config.yaml", "data/holdings.csv", "data/contributions.csv")}
    with pytest.raises(PB.BuilderError, match=match):
        run(proj, **{**BASE, **bad})
    assert {f: (proj / f).read_bytes() for f in before} == before


def test_whole_share_mode_floors_a_value_conversion_and_sets_the_planner_switch(proj):
    run(proj, **{**BASE, "holdings": [{"account": "MY_ISA", "ticker": "VUAG.L", "value": "1000"}]}, whole_shares=True, targets="current")
    assert rows(proj)[0]["quantity"] == "10"                                        # 1000 / 92.50 = 10.81 -> 10
    assert load_config(proj / "config.yaml").fractional_shares is False


def test_offline_mode_saves_as_typed_with_a_warning(proj):
    res = W.run_portfolio_builder(proj, answers={**BASE, "verify": False, "holdings": [{"account": "MY_ISA", "ticker": "VUAG.L", "shares": "2"}]},
                                  interactive=False, out=lambda s: None, now=NOW, mi=None)
    assert [h.ticker for h in res.holdings] == ["VUAG.L"] and rows(proj)[0]["quantity"] == "2"


def test_add_mode_keeps_everything_else_and_replaces_only_what_you_re_entered(proj):
    before = rows(proj)
    cfg0 = load_config(proj / "config.yaml")
    res = W.run_portfolio_builder(proj, answers={"builder_mode": "add", "holdings": [{"account": "T212_ISA", "ticker": "VWRP.L", "shares": "99", "cost": "110"}],
                                                 "cash": {"T212_ISA": "5"}}, interactive=False, out=lambda s: None, now=NOW, mi=FakeMI())
    after = {(r["account"], r["ticker"]): r for r in rows(proj)}
    assert after[("T212_ISA", "VWRP.L")]["quantity"] == "99" and after[("T212_ISA", "CASH")]["quantity"] == "5"
    untouched = [r for r in before if (r["account"], r["ticker"]) not in {("T212_ISA", "VWRP.L"), ("T212_ISA", "CASH")}]
    assert all(after[(r["account"], r["ticker"])] == r for r in untouched) and len(after) == len(before)
    cfg = load_config(proj / "config.yaml")
    assert cfg.targets == cfg0.targets and set(cfg.accounts) == set(cfg0.accounts)


def test_a_failure_while_writing_restores_config_holdings_and_the_ledger(proj, monkeypatch):
    before = {f: (proj / f).read_bytes() for f in ("config.yaml", "data/holdings.csv", "data/contributions.csv")}
    monkeypatch.setattr(W, "write_opening_ledger", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        run(proj, **BASE, targets="current")
    assert {f: (proj / f).read_bytes() for f in before} == before


def test_a_real_ledger_is_never_cleared_and_the_accounts_it_uses_are_kept(proj):
    (proj / "data" / "contributions.csv").write_text("date,account,type,amount_gbp,note\n2026-05-01,HL_ISA,deposit,3000.00,mine\n")
    res = run(proj, **BASE, targets="current")
    assert "HL_ISA" in load_config(proj / "config.yaml").accounts and any("HL_ISA" in w and "contributions.csv" in w for w in res.warnings)
    assert "mine" in (proj / "data" / "contributions.csv").read_text()


def test_a_cash_sleeve_that_differs_from_the_handbook_is_reported_not_silently_changed(proj):
    hb = (proj / "handbook.md").read_text()
    res = run(proj, **BASE, targets={"VUAG.L": 40, "AZN.L": 20, "VWRP.L": 10}, remainder_to_cash=True)
    assert any("cash.reserve_target_pct 5%" in w and "was not changed" in w for w in res.warnings) and (proj / "handbook.md").read_text() == hb


def test_nothing_to_do_without_input(proj):
    assert W.run_portfolio_builder(proj, interactive=False, out=lambda s: None).skipped


# ------------------------------------------------------------------------------------------------ interactive conversation
class Talk:
    def __init__(self, typed):
        self.typed, self.out, self.prompts = list(typed), [], []

    def input(self, prompt=""):
        self.prompts.append(prompt)
        return self.typed.pop(0)

    def say(self, s):
        self.out.append(s)

    @property
    def text(self):
        return "\n".join(self.out + self.prompts)


def test_a_guided_conversation_end_to_end(proj):
    t = Talk([
        "1",                                        # start fresh
        "1", "Trading 212", "n",                    # ISA, a new account (id T212_ISA), not flexible
        "vuag", "",                                 # bare 'vuag' -> "Use VUAG.L instead?" Enter = yes
        "2", "1000", "",                            # enter by £ value; cost skipped (optional in an ISA)
        "azn.l", "1", "10",                         # 10 shares
        "13628", "n",                               # cost typed in PENCE -> warned -> "use anyway?" no
        "136.28",                                   # ...and re-entered in pounds
        "",                                         # no more tickers in this account
        "200",                                      # £200 cash in the ISA
        "3", "Hargreaves Lansdown",                 # a GIA (new account HL_GIA)
        "MSFT", "1", "2", "250",                    # 2 shares at £250
        "", "",                                     # done with tickers; no cash
        "",                                         # no more accounts
        "",                                         # use today's weights as targets (default yes)
        "n",                                        # not whole-shares-only
        "",                                         # "Set the handbook to match your cash target?" (default yes)
    ])
    res = W.run_portfolio_builder(proj, interactive=True, input_fn=t.input, out=t.say, now=NOW, mi=FakeMI())
    txt = t.text
    assert "→ new account T212_ISA" in txt and "→ new account HL_GIA" in txt
    assert "'vuag' isn't a symbol on its own; VUAG.L (London) matches" in txt and "Use VUAG.L instead of 'vuag'? [Y/n]" in txt
    assert "unit audit: YF · 13,628.00 GBp (pence) ÷ 100 = £136.28" in txt and "Did you enter PENCE?" in txt
    assert "≈ 10.810811 shares at £92.50" in txt and "Allocated: 100% / 100%" in txt
    hr = {(r["account"], r["ticker"]): r for r in rows(proj)}
    assert hr[("T212_ISA", "VUAG.L")]["quantity"] == "10.810811" and hr[("T212_ISA", "VUAG.L")]["avg_cost_gbp"] == ""
    assert hr[("T212_ISA", "AZN.L")]["quantity"] == "10" and hr[("T212_ISA", "AZN.L")]["avg_cost_gbp"] == "136.28"      # the pence attempt was NOT saved
    assert hr[("T212_ISA", "CASH")]["quantity"] == "200" and hr[("HL_GIA", "MSFT")]["avg_cost_gbp"] == "250" and len(hr) == 4
    cfg = load_config(proj / "config.yaml")
    assert set(cfg.accounts) == {"T212_ISA", "HL_GIA"} and cfg.fractional_shares is True and res.fresh
    assert abs(sum(w.target_weight_pct for w in cfg.watchlist) + cfg.cash_target_pct - 100) < 1e-9 and set(cfg.targets) == {"VUAG.L", "AZN.L"}
    from engine.config import load_handbook_rules
    assert load_handbook_rules(proj / "handbook.md").cash.reserve_target_pct == cfg.cash_target_pct          # the handbook now agrees
    assert (proj / "handbook.md.bak").exists() and "Set the handbook to" in t.text


def test_a_gia_holding_needs_its_cost_or_is_left_out_on_request(proj):
    t = Talk(["1", "3", "My GIA Broker",
              "MSFT", "1", "2", "",             # blank cost -> refused
              "skip",                           # ...type 'skip' -> the holding is left out
              "BP.L", "1", "1", "5",            # 1 share, cost £5 (BP.L trades at £4.50)
              "", "", "", "", "n"])
    res = W.run_portfolio_builder(proj, interactive=True, input_fn=t.input, out=t.say, now=NOW, mi=FakeMI())
    assert "a GIA holding needs its cost" in t.text and "MSFT left out" in t.text
    assert [(h.ticker, h.cost_gbp) for h in res.holdings] == [("BP.L", Dec("5"))]
    assert not [r for r in rows(proj) if r["ticker"] == "MSFT"]
    with pytest.raises(PB.BuilderError):                                                   # scripted use fails loudly instead
        run(proj, builder_mode="fresh", accounts=[{"id": "G", "broker": "B", "wrapper": "GIA"}], holdings=[{"account": "G", "ticker": "MSFT", "shares": "1"}])


def test_over_100_in_a_typed_allocation_asks_again_then_offers_the_remainder_to_cash(proj):
    t = Talk(["1",                                  # fresh
              "1", "Broker", "n",                   # ISA, new account
              "VUAG.L", "1", "10", "",              # 10 shares, cost skipped
              "VWRP.L", "1", "5", "",               # 5 shares, cost skipped
              "",                                   # no more tickers
              "",                                   # no cash
              "",                                   # no more accounts
              "n",                                  # don't use today's weights
              "70", "50",                           # 120% -> rejected, start again
              "40", "30",                           # 70% -> the remainder question
              "y",                                  # assign the remaining 30% to cash
              "n",                                  # not whole shares only
              "n"])                                 # do NOT set the handbook to match
    res = W.run_portfolio_builder(proj, interactive=True, input_fn=t.input, out=t.say, now=NOW, mi=FakeMI())
    assert "that's more than 100%" in t.text and "Allocated: 70% / 100%" in t.text and "OVER by 20%" in t.text
    assert res.cash_pct == 30 and res.targets == {"VUAG.L": 40.0, "VWRP.L": 30.0}
    assert load_config(proj / "config.yaml").cash_target_pct == 30
    assert not (proj / "handbook.md.bak").exists() and any("The handbook was not changed" in w for w in res.warnings)


def test_sync_handbook_flag_sets_the_cash_reserve_and_warns_when_it_exceeds_the_drag_limit(proj):
    res = run(proj, **BASE, targets={"VUAG.L": 40, "AZN.L": 20, "VWRP.L": 10}, remainder_to_cash=True, sync_handbook=True)
    from engine.config import load_handbook_rules
    assert load_handbook_rules(proj / "handbook.md").cash.reserve_target_pct == res.cash_pct and (proj / "handbook.md.bak").exists()
    assert any("handbook.md cash.reserve_target_pct 5% →" in a for a in res.actions)
    assert any("max_cash_drag_pct" in w for w in res.warnings)                  # 30% cash is above the 8% drag limit


def test_no_targets_and_no_prices_is_explained_not_left_as_a_silent_100_percent_cash(proj):
    res = run(proj, **BASE)                                                      # no `targets`: nothing to derive weights from
    assert res.cash_pct == 100 and any("no target weights were set" in w and "100%" in w for w in res.warnings)


# ------------------------------------------------------------------------------------------------ keys + writes
def test_env_keys_are_written_owner_only_from_the_first_byte_and_never_backed_up(tmp_path, monkeypatch):
    seen = {}
    real = os.replace

    def spy(src, dst):
        seen["mode"] = stat.S_IMODE(os.stat(src).st_mode)               # the temp file's mode at the moment of the swap
        return real(src, dst)
    monkeypatch.setattr(os, "replace", spy)
    env = tmp_path / ".env"
    W.write_env_keys(env, {"TWELVEDATA_API_KEY": "td0123456789abcdefABCDEF012345"})
    posix = os.name != "nt"                                         # permission bits only mean something on POSIX
    assert (not posix or (seen["mode"] == 0o600 and stat.S_IMODE(env.stat().st_mode) == 0o600)) and not (tmp_path / ".env.bak").exists()
    W.write_env_keys(env, {"FINNHUB_API_KEY": "fh0123456789abcdefABCDEF0123456789abcd"})
    assert (not posix or stat.S_IMODE(env.stat().st_mode) == 0o600) and env.read_text(encoding="utf-8").count("API_KEY=") == 2


def test_existing_env_lines_and_comments_survive_a_key_update(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# my notes\nOTHER=1\nTWELVEDATA_API_KEY=old\n")
    W.write_env_keys(env, {"TWELVEDATA_API_KEY": "new0123456789abcdefABCD"})
    assert env.read_text() == "# my notes\nOTHER=1\nTWELVEDATA_API_KEY=new0123456789abcdefABCD\n"


# ------------------------------------------------------------------------------------------------ command line
def test_main_builds_a_portfolio_from_flags_then_runs_the_wizard_steps(proj):
    rc = W.main(["--non-interactive", "--no-verify", "--fresh", "--account-new", "MY_ISA:MyBroker:ISA:flexible", "--holding", "MY_ISA:VUAG.L:10:90",
                 "--cash", "MY_ISA:100", "--target-current", "--level", "beginner", "--remaining", "9000", "--account", "MY_ISA"], root=proj, out=lambda s: None)
    assert rc == 0
    cfg = load_config(proj / "config.yaml")
    assert cfg.experience_level == "beginner" and "MY_ISA" in cfg.accounts and rows(proj)[0]["ticker"] == "VUAG.L"
    assert "11000.00" in (proj / "data" / "contributions.csv").read_text()                    # allowance step ran against the NEW account
    assert any(r["ticker"] == "VUAG.L" for r in rows(proj))                                     # and did not wipe the holdings just entered


def test_main_reports_bad_builder_flags_with_exit_code_1(proj, capsys):
    assert W.main(["--non-interactive", "--no-verify", "--holding", "NOPE_ACC:VUAG.L:1"], root=proj, out=lambda s: None) == 1
    assert "unknown account" in capsys.readouterr().err
    assert W.main(["--non-interactive", "--holding", "bad-spec"], root=proj, out=lambda s: None) == 1
    assert "expected" in capsys.readouterr().err


def test_main_interactive_offers_the_builder_first_and_n_skips_it(proj):
    seq = iter(["n"])
    asked = []

    def inp(prompt=""):
        asked.append(prompt)
        try:
            return next(seq)
        except StopIteration:
            raise KeyboardInterrupt
    assert W.main([], root=proj, input_fn=inp, getpass_fn=lambda p: "", out=lambda s: None) == 130
    assert "Enter your own holdings now" in asked[0] and "Y/n" in asked[0]                    # the sample portfolio is detected -> default yes
