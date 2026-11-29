"""In-app trade logging: exact average-cost / cash / allowance arithmetic, previews and warnings, breach confirmation, and
all-or-nothing atomic commits with backups and rollback."""
from __future__ import annotations

import csv
import os
from datetime import date
from decimal import Decimal as Dec
from pathlib import Path

import pytest

from engine import trade_log as tl
from engine.config import AccountCfg
from engine.isa_engine import AccountSpec, compute_isa_status, parse_ledger_csv
from engine.portfolio import load_holdings_csv
from engine.trade_log import TradeError, TradeRequest, commit_plan, plan_trade, read_books

TODAY = date(2026, 11, 18)
ACCOUNTS = {
    "ISA": AccountCfg("ISA", "Broker", "SS_ISA", True),
    "FIX": AccountCfg("FIX", "Broker", "SS_ISA", False),
    "LISA": AccountCfg("LISA", "Broker", "LISA", False),
    "GIA": AccountCfg("GIA", "Broker", "GIA", False),
}
HOLD = """account,ticker,quantity,avg_cost_gbp,as_of,note
ISA,VWRP.L,10,100.00,2026-11-01,core
ISA,MYST,5,,2026-11-01,cost unknown
ISA,CASH,1000.00,1,2026-11-01,uninvested cash
GIA,MSFT,10,300.00,2026-11-01,bed and isa candidate
GIA,CASH,500.00,1,2026-11-01,
LISA,VWRP.L,1,100.00,2026-11-01,
"""
LEDGER = """date,account,type,amount_gbp,note
2026-05-01,ISA,deposit,5000.00,monthly
2026-07-20,ISA,withdrawal,800.00,flexible withdrawal
2026-05-02,LISA,deposit,1000.00,quarterly
"""


@pytest.fixture
def proj(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "holdings.csv").write_text(HOLD)
    (d / "contributions.csv").write_text(LEDGER)
    return d


def paths(d: Path):
    return dict(holdings_csv=d / "holdings.csv", contributions_csv=d / "contributions.csv", trades_csv=d / "trades.csv", journal_csv=d / "journal.csv")


def books(d):
    return read_books(d / "holdings.csv", d / "contributions.csv", d / "trades.csv")


def req(kind, account="ISA", **kw):
    base = dict(kind=kind, account=account, when=date(2026, 11, 18))
    base.update(kw)
    return TradeRequest(**base)


def row(plan, account, ticker):
    return next((r for r in plan.holdings_rows if r["account"] == account and r["ticker"] == ticker), None)


def plan(d, r, **kw):
    return plan_trade(r, books(d), ACCOUNTS, today=TODAY, **kw)


# ------------------------------------------------------------------------------------------------ BUY
def test_buy_a_new_ticker_creates_the_row_debits_cash_and_includes_fees_in_the_cost(proj):
    p = plan(proj, req("BUY", ticker="VUAG.L", quantity=Dec("4"), price_gbp=Dec("92.50"), fees_gbp=Dec("1.00")))
    r = row(p, "ISA", "VUAG.L")
    assert r["quantity"] == "4" and Dec(r["avg_cost_gbp"]) == Dec("92.75") and r["as_of"] == "2026-11-18"          # (370 + 1) / 4
    assert Dec(row(p, "ISA", "CASH")["quantity"]) == Dec("629.00") and p.cash_before == 1000 and p.cash_after == Dec("629.00")
    assert p.trade_row == {"date": "2026-11-18", "account": "ISA", "ticker": "VUAG.L", "side": "BUY", "quantity": "4", "price_gbp": "92.5",
                           "fees_gbp": "1", "total_gbp": "371", "note": ""}
    assert p.ledger_row is None and not p.breach and any("£371.00" in x for x in p.preview)


def test_buy_more_of_a_holding_uses_the_exact_weighted_average(proj):
    p = plan(proj, req("BUY", ticker="VWRP.L", quantity=Dec("5"), price_gbp=Dec("112.00"), fees_gbp=Dec("0")))
    r = row(p, "ISA", "VWRP.L")
    assert r["quantity"] == "15" and Dec(r["avg_cost_gbp"]) == (Dec(10) * 100 + Dec(5) * 112) / 15 == Dec(r["avg_cost_gbp"]).quantize(Dec("0.000001"))
    assert row(p, "LISA", "VWRP.L")["quantity"] == "1"                                                  # other accounts untouched


def test_thirds_do_not_drift_the_average_cost_is_rounded_once_at_six_places(proj):
    p = plan(proj, req("BUY", ticker="VWRP.L", quantity=Dec("3"), price_gbp=Dec("100.01"), fees_gbp=Dec("0.01")))
    assert Dec(row(p, "ISA", "VWRP.L")["avg_cost_gbp"]) == Dec("100.003077")        # (10*100 + 3*100.01 + 0.01) / 13 = 100.0030769...


def test_buying_into_a_holding_with_unknown_cost_keeps_it_unknown_and_says_so(proj):
    p = plan(proj, req("BUY", ticker="MYST", quantity=Dec("1"), price_gbp=Dec("10")))
    assert row(p, "ISA", "MYST")["avg_cost_gbp"] == "" and row(p, "ISA", "MYST")["quantity"] == "6"
    assert any("cost basis" in w and "unknown" in w for w in p.warnings)


def test_a_buy_without_enough_cash_is_refused_unless_cash_adjustment_is_off(proj):
    with pytest.raises(TradeError, match="Not enough cash in ISA"):
        plan(proj, req("BUY", ticker="VWRP.L", quantity=Dec("20"), price_gbp=Dec("100")))
    p = plan(proj, req("BUY", ticker="VWRP.L", quantity=Dec("20"), price_gbp=Dec("100"), adjust_cash=False))
    assert Dec(row(p, "ISA", "CASH")["quantity"]) == Dec("1000.00") and p.cash_after is None


def test_a_price_a_hundred_times_the_quote_is_refused_as_pence_in_pounds(proj):
    with pytest.raises(TradeError, match="pence"):
        plan(proj, req("BUY", ticker="AZN.L", quantity=Dec("1"), price_gbp=Dec("13628")), last_price_gbp=136.28)
    with pytest.raises(TradeError, match="pence"):
        plan(proj, req("BUY", ticker="AZN.L", quantity=Dec("100"), price_gbp=Dec("1.3628"), adjust_cash=False), last_price_gbp=136.28)
    p = plan(proj, req("BUY", ticker="AZN.L", quantity=Dec("1"), price_gbp=Dec("120")), last_price_gbp=136.28)       # 12% off: allowed, no warning
    assert not p.warnings
    p = plan(proj, req("BUY", ticker="AZN.L", quantity=Dec("1"), price_gbp=Dec("90")), last_price_gbp=136.28)
    assert any("away from the latest quote" in w for w in p.warnings)


# ------------------------------------------------------------------------------------------------ SELL
def test_partial_sale_keeps_the_average_cost_and_credits_net_proceeds(proj):
    p = plan(proj, req("SELL", ticker="VWRP.L", quantity=Dec("4"), price_gbp=Dec("120"), fees_gbp=Dec("2")))
    r = row(p, "ISA", "VWRP.L")
    assert r["quantity"] == "6" and r["avg_cost_gbp"] == "100.00"
    assert Dec(row(p, "ISA", "CASH")["quantity"]) == Dec("1478.00") and p.realised_gain_gbp is None
    assert any("does not free any subscription allowance" in x for x in p.preview)


def test_selling_everything_removes_the_row_but_never_the_cash_row(proj):
    p = plan(proj, req("SELL", ticker="VWRP.L", quantity=Dec("10"), price_gbp=Dec("110")))
    assert row(p, "ISA", "VWRP.L") is None and row(p, "ISA", "CASH") is not None and any("closed" in x for x in p.preview)


@pytest.mark.parametrize("ticker,qty,msg", [("VWRP.L", "11", "cannot sell"), ("NOPE", "1", "hold no NOPE")])
def test_selling_more_than_held_or_something_not_held_is_refused(proj, ticker, qty, msg):
    with pytest.raises(TradeError, match=msg):
        plan(proj, req("SELL", ticker=ticker, quantity=Dec(qty), price_gbp=Dec("100")))


def test_gia_sale_reports_the_section_104_gain_and_flags_a_cgt_disposal(proj):
    p = plan(proj, req("SELL", account="GIA", ticker="MSFT", quantity=Dec("4"), price_gbp=Dec("350"), fees_gbp=Dec("5")))
    assert p.realised_gain_gbp == Dec("195.00")                                            # 1400 - 5 - 4*300
    assert any("CGT disposal" in x for x in p.preview)
    loss = plan(proj, req("SELL", account="GIA", ticker="MSFT", quantity=Dec("2"), price_gbp=Dec("250")))
    assert loss.realised_gain_gbp == Dec("-100.00") and any("loss" in x for x in loss.preview)


def test_gia_sale_of_a_holding_with_no_cost_is_refused(proj):
    (proj / "holdings.csv").write_text(HOLD.replace("GIA,MSFT,10,300.00", "GIA,MSFT,10,"))
    with pytest.raises(TradeError, match="no average cost"):
        plan(proj, req("SELL", account="GIA", ticker="MSFT", quantity=Dec("1"), price_gbp=Dec("300")))


def test_gia_rebuy_within_30_days_of_a_sale_warns_that_matching_is_not_modelled(proj):
    (proj / "trades.csv").write_text("date,account,ticker,side,quantity,price_gbp,fees_gbp,total_gbp,note\n2026-11-01,GIA,MSFT,SELL,2,310,0,620,\n")
    p = plan(proj, req("BUY", account="GIA", ticker="MSFT", quantity=Dec("1"), price_gbp=Dec("300"), adjust_cash=False))
    assert any("30 days" in w and "NOT modelled" in w and "2026-11-01" in w for w in p.warnings)
    (proj / "trades.csv").write_text("date,account,ticker,side,quantity,price_gbp,fees_gbp,total_gbp,note\n2026-09-01,GIA,MSFT,SELL,2,310,0,620,\n")
    assert not plan(proj, req("BUY", account="GIA", ticker="MSFT", quantity=Dec("1"), price_gbp=Dec("300"), adjust_cash=False)).warnings
    (proj / "trades.csv").write_text("date,account,ticker,side,quantity,price_gbp,fees_gbp,total_gbp,note\n2026-11-10,ISA,MSFT,SELL,2,310,0,620,\n")
    assert not plan(proj, req("BUY", account="GIA", ticker="MSFT", quantity=Dec("1"), price_gbp=Dec("300"), adjust_cash=False)).warnings   # another account


def test_a_sale_with_no_cash_row_creates_one(proj):
    (proj / "holdings.csv").write_text("account,ticker,quantity,avg_cost_gbp,as_of,note\nISA,VWRP.L,10,100,2026-11-01,\n")
    p = plan(proj, req("SELL", ticker="VWRP.L", quantity=Dec("1"), price_gbp=Dec("110")))
    assert Dec(row(p, "ISA", "CASH")["quantity"]) == Dec("110.00") and row(p, "ISA", "CASH")["avg_cost_gbp"] == "1"


# ------------------------------------------------------------------------------------------------ DEPOSIT / WITHDRAW
def test_isa_deposit_previews_allowance_headroom_and_writes_a_ledger_row(proj):
    p = plan(proj, req("DEPOSIT", amount_gbp=Dec("1000"), note="monthly"))
    assert p.ledger_row == {"date": "2026-11-18", "account": "ISA", "type": "deposit", "amount_gbp": "1000.00", "note": "monthly"}
    assert Dec(row(p, "ISA", "CASH")["quantity"]) == Dec("2000.00") and not p.breach
    assert any("allowance used" in x for x in p.preview)


def test_a_flexible_withdrawal_frees_room_and_replacing_it_restores_the_count(proj):
    # ISA: S=5000, W=800 (flexible) -> net 4200, plus the £1,000 LISA subscription (it counts INSIDE the £20,000) = £5,200 used.
    # Putting the £800 back takes the total to £6,000 - the preview shows exactly that.
    p = plan(proj, req("DEPOSIT", amount_gbp=Dec("800")))
    assert any("£5,200.00 → £6,000.00" in x for x in p.preview)


def test_replacement_credit_appears_only_when_withdrawals_exceed_this_years_subscriptions(proj):
    (proj / "contributions.csv").write_text("date,account,type,amount_gbp,note\n2026-05-01,ISA,deposit,500.00,x\n2026-07-20,ISA,withdrawal,800.00,carried-over money\n")
    p = plan(proj, req("DEPOSIT", amount_gbp=Dec("300")))
    assert any("£300.00 of this re-subscribes a flexible withdrawal" in x for x in p.preview)
    p2 = plan(proj, req("DEPOSIT", amount_gbp=Dec("800")))                      # 300 uses the credit, 500 is new allowance
    assert any("£300.00 of this re-subscribes" in x for x in p2.preview)
    (proj / "contributions.csv").write_text("date,account,type,amount_gbp,note\n2026-05-01,FIX,deposit,500.00,x\n2026-07-20,FIX,withdrawal,800.00,y\n")
    assert not any("re-subscribes" in x for x in plan(proj, req("DEPOSIT", account="FIX", amount_gbp=Dec("300"))).preview)   # not flexible


def test_a_deposit_past_the_allowance_is_a_critical_breach_never_capped_and_needs_confirmation(proj):
    big = req("DEPOSIT", amount_gbp=Dec("16000"))
    p = plan(proj, big)
    assert p.breach and p.needs_confirmation and any("CRITICAL BREACH" in w and "not capped" in w for w in p.warnings)
    before = {f: (proj / f).read_bytes() for f in ("holdings.csv", "contributions.csv")}
    with pytest.raises(TradeError, match="breach"):
        commit_plan(p, **paths(proj))
    assert {f: (proj / f).read_bytes() for f in before} == before and not (proj / "holdings.csv.bak").exists()      # nothing written
    ok = plan(proj, TradeRequest(**{**big.__dict__, "confirm_breach": True}))
    commit_plan(ok, **paths(proj))
    st = compute_isa_status(parse_ledger_csv(proj / "contributions.csv"), {a.id: AccountSpec(a.id, a.kind, a.flexible, a.broker) for a in ACCOUNTS.values()}, as_of=TODAY)
    assert st.has_breach and st.breach > 0                                                          # the engine reports it; the amount was not capped
    assert any(r["amount_gbp"] == "16000.00" for r in csv.DictReader(open(proj / "contributions.csv")))


def test_lisa_deposit_over_the_sublimit_is_a_breach(proj):
    p = plan(proj, req("DEPOSIT", account="LISA", amount_gbp=Dec("3500")))
    assert p.breach and any("LISA sub-limit" in w for w in p.warnings)
    assert not plan(proj, req("DEPOSIT", account="LISA", amount_gbp=Dec("3000"))).breach


def test_withdrawals_explain_flexible_lisa_and_non_flexible_accounts(proj):
    flex = plan(proj, req("WITHDRAW", amount_gbp=Dec("300")))
    assert any("Flexible ISA: replacement credit" in x for x in flex.preview) and Dec(row(flex, "ISA", "CASH")["quantity"]) == Dec("700.00")
    assert flex.ledger_row["type"] == "withdrawal"
    (proj / "holdings.csv").write_text(HOLD + "LISA,CASH,400.00,1,2026-11-01,\nFIX,CASH,400.00,1,2026-11-01,\n")
    assert any("no replacement room (a LISA is never flexible)" in x for x in plan(proj, req("WITHDRAW", account="LISA", amount_gbp=Dec("100"))).preview)
    assert any("not flagged flexible" in x for x in plan(proj, req("WITHDRAW", account="FIX", amount_gbp=Dec("100"))).preview)


def test_cannot_withdraw_more_cash_than_the_account_holds(proj):
    with pytest.raises(TradeError, match="Only £1,000.00 cash"):
        plan(proj, req("WITHDRAW", amount_gbp=Dec("1000.01")))


def test_gia_cash_movements_are_not_isa_subscriptions(proj):
    p = plan(proj, req("DEPOSIT", account="GIA", amount_gbp=Dec("20000")))
    assert p.ledger_row is None and not p.breach and any("not an ISA subscription" in x for x in p.preview)
    assert Dec(row(p, "GIA", "CASH")["quantity"]) == Dec("20500.00")


# ------------------------------------------------------------------------------------------------ validation
@pytest.mark.parametrize("kw,msg", [
    (dict(account="NOPE", kind="DEPOSIT", amount_gbp=Dec(1)), "unknown account"),
    (dict(kind="DEPOSIT", amount_gbp=Dec(0)), "greater than zero"),
    (dict(kind="DEPOSIT", amount_gbp=Dec(10), when=date(2026, 11, 19)), "future"),
    (dict(kind="BUY", ticker="", quantity=Dec(1), price_gbp=Dec(1)), "ticker"),
    (dict(kind="BUY", ticker="CASH", quantity=Dec(1), price_gbp=Dec(1)), "ticker"),
    (dict(kind="BUY", ticker="A B", quantity=Dec(1), price_gbp=Dec(1)), "ticker"),
    (dict(kind="BUY", ticker="X", quantity=Dec(0), price_gbp=Dec(1)), "quantity"),
    (dict(kind="BUY", ticker="X", quantity=Dec(1), price_gbp=Dec(0)), "price"),
    (dict(kind="BUY", ticker="X", quantity=Dec(1), price_gbp=Dec(1), fees_gbp=Dec(-1)), "fees"),
    (dict(kind="TRANSFER", amount_gbp=Dec(1)), "kind must be"),
    (dict(kind="DEPOSIT", amount_gbp=Dec(1), rule="whatever"), "rule must look like"),
])
def test_bad_requests_fail_loudly_before_anything_is_planned(proj, kw, msg):
    with pytest.raises(TradeError, match=msg):
        plan(proj, req(**{**{"kind": "DEPOSIT"}, **kw}) if "kind" not in kw else req(kw.pop("kind"), **kw))


def test_numbers_parse_with_pound_signs_and_commas_and_reject_garbage():
    assert tl.D("£1,234.50") == Dec("1234.50")
    with pytest.raises(TradeError, match="not a number"):
        tl.D("twelve")


def test_free_text_cannot_become_a_spreadsheet_formula_or_break_a_row():
    assert tl.clean_text("=HYPERLINK(1)") == "'=HYPERLINK(1)" and tl.clean_text("-5") == "'-5"
    assert tl.clean_text("line1\nline2\r\n\tx") == "line1 line2 x" and len(tl.clean_text("x" * 500)) == 160


# ------------------------------------------------------------------------------------------------ commit
def test_commit_writes_all_four_files_with_backups_and_everything_reads_back(proj):
    p = plan(proj, req("BUY", ticker="VUAG.L", quantity=Dec("2"), price_gbp=Dec("90"), reason="Underweight vs target", rule="R-REB-01", note="first buy"))
    res = commit_plan(p, **paths(proj))
    assert {x.name for x in res.written} == {"holdings.csv", "trades.csv", "journal.csv"}
    assert (proj / "holdings.csv.bak").read_text() == HOLD                                         # the previous version is preserved
    h = {(r.account, r.ticker): r for r in load_holdings_csv(proj / "holdings.csv", ACCOUNTS)}
    assert h[("ISA", "VUAG.L")].quantity == 2 and h[("ISA", "VUAG.L")].avg_cost_gbp == 90 and h[("ISA", "CASH")].quantity == 820
    t = list(csv.DictReader(open(proj / "trades.csv")))
    assert len(t) == 1 and t[0]["side"] == "BUY" and t[0]["note"] == "first buy"
    j = list(csv.DictReader(open(proj / "journal.csv")))
    assert j == [{"date": "2026-11-18", "account": "ISA", "ticker": "VUAG.L", "action": "BUY", "reason": "Underweight vs target", "rule": "R-REB-01"}]
    assert not list(proj.glob("*.tmp"))


def test_a_deposit_updates_contributions_and_holdings_and_appends_not_replaces(proj):
    before = (proj / "contributions.csv").read_text()
    commit_plan(plan(proj, req("DEPOSIT", amount_gbp=Dec("250.50"), note="top up")), **paths(proj))
    assert (proj / "contributions.csv").read_text().startswith(before.rstrip("\n")) and "2026-11-18,ISA,deposit,250.50,top up" in (proj / "contributions.csv").read_text()
    assert (proj / "contributions.csv.bak").read_text() == before


def test_the_trade_ledger_is_append_only_across_commits(proj):
    for q in ("1", "2"):
        commit_plan(plan(proj, req("BUY", ticker="VWRP.L", quantity=Dec(q), price_gbp=Dec("100"))), **paths(proj))
    t = list(csv.DictReader(open(proj / "trades.csv")))
    assert [r["quantity"] for r in t] == ["1", "2"]


def test_no_journal_row_without_a_reason_and_unknown_columns_survive(proj):
    (proj / "holdings.csv").write_text(HOLD.replace("as_of,note", "as_of,note,extra").replace("core", "core,KEEP-ME").replace("\n2026", "\n2026"))
    (proj / "holdings.csv").write_text("account,ticker,quantity,avg_cost_gbp,as_of,note,extra\nISA,VWRP.L,10,100,2026-11-01,core,KEEP\nISA,CASH,1000,1,2026-11-01,,\n")
    commit_plan(plan(proj, req("BUY", ticker="VWRP.L", quantity=Dec("1"), price_gbp=Dec("100"))), **paths(proj))
    assert not (proj / "journal.csv").exists()
    rows = list(csv.DictReader(open(proj / "holdings.csv")))
    assert rows[0]["extra"] == "KEEP" and rows[0]["note"] == "core" and rows[0]["quantity"] == "11"


def test_a_failure_part_way_restores_every_file_and_leaves_no_temp_files(proj, monkeypatch):
    original = {f: (proj / f).read_bytes() for f in ("holdings.csv", "contributions.csv")}
    p = plan(proj, req("DEPOSIT", amount_gbp=Dec("100"), reason="top up"))
    real = tl.atomic_write
    calls = []

    def flaky(path, text, **kw):
        calls.append(Path(path).name)
        if Path(path).name == "journal.csv":
            raise OSError("disk full")
        return real(path, text, **kw)
    monkeypatch.setattr(tl, "atomic_write", flaky)
    with pytest.raises(OSError):
        commit_plan(p, **paths(proj))
    assert calls == ["holdings.csv", "contributions.csv", "journal.csv"]
    assert {f: (proj / f).read_bytes() for f in original} == original and not (proj / "journal.csv").exists()
    assert not list(proj.glob("*.tmp"))


def test_atomic_write_never_leaves_a_half_written_file(proj, monkeypatch):
    target = proj / "holdings.csv"
    before = target.read_bytes()
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("rename failed")))
    with pytest.raises(OSError):
        tl.atomic_write(target, "garbage")
    assert target.read_bytes() == before and not list(proj.glob("*.tmp"))


def test_atomic_write_creates_missing_files_and_directories(tmp_path):
    p = tmp_path / "new" / "dir" / "file.csv"
    tl.atomic_write_csv(p, ("a", "b"), [{"a": "1", "b": "2"}])
    assert p.read_text() == "a,b\n1,2\n" and not p.with_suffix(".csv.bak").exists()
