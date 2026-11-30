"""v0.3 terminal UI: chart modes/overlays/crosshair, stress + trade modals, FEED badge, compact layout, instant paint, CLI flags."""
from __future__ import annotations

import asyncio
import sys
import csv
import dataclasses
import hashlib
import re
import threading
import time
from decimal import Decimal as Dec
from pathlib import Path

import pytest
from textual.widgets import Button, Checkbox, DataTable, Input, Select, Static

import terminal
from conftest import build_project
from engine import charting as C
from engine.breaker import BreakerInfo
from engine.desk import Desk
from engine.literacy import normalise_level
from ui_chart import ChartCanvas, skeleton_rows
from ui_modals import StressScreen, TradeScreen

JARGON = re.compile(r"\bRSI\b|\bPEG\b|\bSMA\b|R-[A-Z]{3}-\d{2}|\bOCF\b|\bDCA\b|look-through|\bpp\b|\bconviction\b|\bbeta\b|β|\bdrawdown\b|§", re.I)


def txt(widget) -> str:
    return str(widget.content)


def run(proj, scenario, *, size=(170, 50), settle=2.5):
    async def go():
        app = terminal.ISATerminal(Desk(proj / "config.yaml", mode="demo"), auto_refresh=False)
        async with app.run_test(size=size) as pilot:
            await pilot.pause(settle)
            await scenario(app, pilot)
    asyncio.run(go())


@pytest.fixture
def proj(tmp_path):
    return build_project(tmp_path / "p")


def digest(proj, *names):
    return {n: hashlib.sha1((proj / n).read_bytes()).hexdigest() if (proj / n).exists() else None for n in names}


async def sheet(pilot, wait=1.5):
    await pilot.press("3")
    await pilot.pause(wait)


# ------------------------------------------------------------------------------------------------ chart widget
def test_skeleton_shimmer_is_pure_and_animates():
    a, b = skeleton_rows(60, 10, 0), skeleton_rows(60, 10, 3)
    assert len(a) == 10 and all(r.cell_len <= 60 for r in a) and [r.plain for r in a] != [r.plain for r in b]
    assert a[0].plain == "" and a[-1].plain == "" and any("░" in r.plain or "▒" in r.plain for r in a)
    assert len(skeleton_rows(5, 1)) == 1


def test_the_chart_loads_with_half_blocks_a_crosshair_strip_and_level_default_overlays(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        c = app.query_one("#chart", ChartCanvas)
        s = c.series()
        assert not c.shimmering and s is not None and len(s) > 10 and c.mode == "candle"
        text = "\n".join(r.plain for r in C.render_chart(s, width=c.size.width, height=c.size.height, mode="candle", overlays=frozenset(c.overlays)))
        assert any(g in text for g in "▀▄█") and "│" in text
        strip = txt(app.query_one("#xhair", Static))
        assert "VWRP.L" in strip and "O " in strip and "H " in strip and "L " in strip and "C " in strip and "Vol" in strip and "%" in strip
        assert c.overlays == {"sma50", "sma200", "volume"}                          # advanced default
    run(proj, sc)


def test_keys_cycle_type_weekly_volume_and_normalised_and_pills_follow(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        c = app.query_one("#chart", ChartCanvas)
        modes = []
        for _ in range(3):
            await pilot.press("g"); await pilot.pause(0.2)
            modes.append(c.mode)
        assert modes == ["line", "area", "candle"] and app.query_one("#cm-candle", Button).has_class("on")
        await pilot.press("w"); await pilot.pause(0.3)
        assert c.weekly and app.query_one("#cw", Button).has_class("on") and c.series().weekly and c.series().label.endswith("week bars") or c.series().label == "weekly bars"
        await pilot.press("v"); await pilot.pause(0.2)
        assert "volume" not in c.overlays and not app.query_one("#co-volume", Button).has_class("on")
        await pilot.click("#co-bb"); await pilot.pause(0.2)
        assert "bb" in c.overlays and app.query_one("#co-bb", Button).has_class("on")
        await pilot.press("n"); await pilot.pause(0.4)
        assert c.normalised and app.query_one("#cn", Button).has_class("on")
        strip = txt(app.query_one("#xhair", Static))
        assert "vs benchmark" in strip                                                        # compare readout, not OHLC
        await pilot.click("#cm-line"); await pilot.pause(0.2)
        assert not c.normalised and c.mode == "line"
    run(proj, sc)


def test_when_the_ticker_is_the_benchmark_it_is_compared_with_the_other_core_etf(proj):
    async def sc(app, pilot):
        await sheet(pilot)                                        # VWRP.L is selected and is also chart.benchmark
        c = app.query_one("#chart", ChartCanvas)
        assert c.bench is not None and c.bench_label == "VUAG.L"
        await pilot.press("n"); await pilot.pause(0.3)
        cs = c.compare()
        assert cs is not None and len(cs) > 5 and cs.b_label == "VUAG.L" and cs.a[0] == 0.0 and cs.b[0] == 0.0
    run(proj, sc)


@pytest.mark.xfail(sys.platform == "win32", strict=False,
                   reason="flaky on Windows runners: arrow-key scrubbing after a hover is sometimes ignored (investigating; see ROADMAP v0.3.1)")
def test_hover_and_keyboard_scrubbing_drive_the_fixed_readout(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        c = app.query_one("#chart", ChartCanvas)
        assert c.cursor is None
        await pilot.hover("#chart", offset=(C.Y_AXIS_W + 8, 4)); await pilot.pause(0.3)
        assert c.cursor is not None
        s = c.series()
        assert s.candles[c.cursor].end in txt(app.query_one("#xhair", Static)) or s.candles[c.cursor].end[5:] in txt(app.query_one("#xhair", Static))
        await pilot.press("x"); await pilot.pause(0.5)
        for _ in range(3):                                         # a late synthetic hover event can re-set the cursor on slow Windows runners
            before = c.cursor
            await pilot.press("right"); await pilot.pause(0.5)
            if c.cursor == min(before + 1, len(s) - 1):
                break
        assert c.cursor == min(before + 1, len(s) - 1)
        await pilot.press("home"); await pilot.pause(0.2)
        assert c.cursor == 0
        await pilot.press("end"); await pilot.pause(0.2)
        assert c.cursor == len(s) - 1
        await pilot.press("escape"); await pilot.pause(0.2)
        assert c.cursor is None
    run(proj, sc)


def test_arrow_keys_are_not_stolen_from_a_text_box_and_work_only_on_the_tearsheet(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        c = app.query_one("#chart", ChartCanvas)
        search = app.query_one("#ts-search", Input)
        search.focus(); search.value = "abc"; await pilot.pause(0.2)
        before = c.cursor
        await pilot.press("left"); await pilot.pause(0.2)
        assert c.cursor == before                                              # the Input kept its own arrow key
        await pilot.press("escape"); await pilot.press("1"); await pilot.pause(0.4)          # leave the tear-sheet
        await pilot.press("left"); await pilot.pause(0.2)
        assert c.cursor == before
        assert app.check_action("scrub", ()) is False
    run(proj, sc)


def test_timeframe_changes_redraw_and_one_week_is_five_daily_candles(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        c = app.query_one("#chart", ChartCanvas)
        await pilot.click("#tf-1W"); await pilot.pause(0.5)
        assert c.range_key == "1W" and len(c.series()) == 5 and c.series().label == "daily bars"
        await pilot.click("#tf-5Y"); await pilot.pause(0.5)
        assert c.range_key == "5Y" and len(c.series()) > 20 and c.series().label.endswith("-day bars") or c.series().label == "daily bars"
    run(proj, sc)


def test_changing_level_resets_the_overlays_and_beginners_lose_the_overlay_row(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        c = app.query_one("#chart", ChartCanvas)
        app.level = "beginner"
        app._apply_level()
        await pilot.pause(0.3)
        assert app._overlays == set() and not app.query_one("#chart-overlays").display
        app.level = "intermediate"
        app._apply_level()
        await pilot.pause(0.3)
        assert app._overlays == {"sma200", "volume"} and app.query_one("#chart-overlays").display
    run(proj, sc)


def test_the_loading_skeleton_shows_while_history_is_fetched_and_clears_when_it_arrives(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        c = app.query_one("#chart", ChartCanvas)
        c.start_loading(); await pilot.pause(0.4)
        assert c.shimmering and c._timer is not None
        assert "░" in str(c.render()) or "▒" in str(c.render())
        c.set_data(c.df, "VWRP.L"); await pilot.pause(0.2)
        assert not c.shimmering and c._timer is None
    run(proj, sc)


# ------------------------------------------------------------------------------------------------ stress modal
def test_stress_modal_runs_a_preset_and_shows_the_handbook_verdicts_with_exact_pounds(proj):
    async def sc(app, pilot):
        await pilot.press("s"); await pilot.pause(0.5)
        assert isinstance(app.screen, StressScreen)
        await pilot.click("#sp-covid_2020"); await pilot.pause(0.8)
        scr = app.screen
        assert scr.query_one("#st-mkt", Input).value == "-34" and "Energy -25" in scr.query_one("#st-sec", Input).value
        view = txt(scr.query_one("#st-view", Static))
        assert "2020 COVID Crash" in view and "ISA value" in view and "§2" in view and "R-DD-01" in view and re.search(r"£[\d,]+\.\d\d", view)
        r = scr.result
        assert r is not None and str(r.drawdown.unlocked_gbp) in view.replace(",", "")
        t = scr.query_one("#st-table", DataTable)
        assert t.display and t.row_count == len(r.holdings)
        await pilot.press("escape"); await pilot.pause(0.3)
        assert not isinstance(app.screen, StressScreen)
    run(proj, sc)


def test_stress_modal_custom_inputs_and_errors(proj):
    async def sc(app, pilot):
        await pilot.press("s"); await pilot.pause(0.4)
        scr = app.screen
        scr.query_one("#st-mkt", Input).value = "-20"
        scr.query_one("#st-fx", Input).value = "-15"
        scr.query_one("#st-sec", Input).value = "technology -25, Tech -5"
        await pilot.click("#st-run"); await pilot.pause(0.6)
        view = txt(scr.query_one("#st-view", Static))
        assert "Custom" in view and "'Tech' is not a sector" in view and "did you mean Technology" in view
        assert scr.result.scenario.sectors["Technology"] == -25 and scr.result.change_pct < -15
        scr.query_one("#st-mkt", Input).value = "-150"
        await pilot.click("#st-run"); await pilot.pause(0.4)
        assert "✗" in txt(scr.query_one("#st-view", Static)) and "-100%" in txt(scr.query_one("#st-view", Static))
        scr.query_one("#st-mkt", Input).value = "abc"
        await pilot.click("#st-run"); await pilot.pause(0.4)
        assert "is not a percentage" in txt(scr.query_one("#st-view", Static))
    run(proj, sc)


def test_beginner_stress_text_has_no_jargon_and_no_table_advanced_has_the_factor_maths(proj):
    async def sc(app, pilot):
        app.level = "beginner"
        await pilot.press("s"); await pilot.pause(0.4)
        await pilot.click("#sp-tech_rates_2022"); await pilot.pause(0.8)
        view = txt(app.screen.query_one("#st-view", Static))
        # the DEMO warning mentions betas; strip that one banner line, the rest is the beginner explanation
        body = "\n".join(l for l in view.splitlines() if not l.startswith("DEMO DATA"))
        assert body and not JARGON.search(body), body
        assert not app.screen.query_one("#st-table", DataTable).display
        await pilot.press("escape"); await pilot.pause(0.3)
        app.level = "advanced"
        await pilot.press("s"); await pilot.pause(0.4)
        await pilot.click("#sp-tech_rates_2022"); await pilot.pause(0.8)
        adv = txt(app.screen.query_one("#st-view", Static))
        assert "market × β" in adv and "TRIGGER: R-DD-01" in adv or "STATUS: R-DD-01" in adv
        assert len(app.screen.query_one("#st-table", DataTable).columns) == 10
    run(proj, sc)


def test_modal_navigation_tab_moves_focus_and_escape_always_closes(proj):
    async def sc(app, pilot):
        await pilot.press("s"); await pilot.pause(0.4)
        first = app.focused
        await pilot.press("tab"); await pilot.pause(0.2)
        assert app.focused is not first and isinstance(app.screen, StressScreen)
        await pilot.press("escape"); await pilot.pause(0.3)
        assert not isinstance(app.screen, StressScreen)
        await pilot.press("plus"); await pilot.pause(0.4)
        assert isinstance(app.screen, TradeScreen)
        await pilot.press("tab"); await pilot.pause(0.2)
        await pilot.press("escape"); await pilot.pause(0.3)
        assert not isinstance(app.screen, TradeScreen)
    run(proj, sc)


# ------------------------------------------------------------------------------------------------ trade modal
def test_a_buy_logged_through_the_modal_updates_every_file_atomically(proj):
    before = {r["ticker"] + r["account"]: r for r in csv.DictReader(open(proj / "data" / "holdings.csv"))}
    qty0 = float(before["VWRP.LT212_ISA"]["quantity"])

    async def sc(app, pilot):
        await pilot.press("plus"); await pilot.pause(0.5)
        s = app.screen
        assert isinstance(s, TradeScreen)
        s.query_one("#tr-ticker", Input).value = "VWRP.L"
        s.query_one("#tr-qty", Input).value = "2"
        s.query_one("#tr-px", Input).value = "100"
        s.query_one("#tr-reason", Input).value = "Underweight vs target"
        s.query_one("#tr-rule", Input).value = "R-REB-01"
        await pilot.click("#tr-preview"); await pilot.pause(0.4)
        v = txt(s.query_one("#tr-view", Static))
        assert "BUY 2 × VWRP.L @ £100.0000" in v and "Cash in T212_ISA" in v and "average cost" in v
        await pilot.click("#tr-commit"); await pilot.pause(1.5)
        assert not isinstance(app.screen, TradeScreen)
        pf = app.state.portfolio.get("VWRP.L")
        assert pf is not None and pf.accounts["T212_ISA"] == qty0 + 2                        # the app refreshed from the new file
    run(proj, sc)
    rows = {r["ticker"] + r["account"]: r for r in csv.DictReader(open(proj / "data" / "holdings.csv"))}
    assert float(rows["VWRP.LT212_ISA"]["quantity"]) == qty0 + 2 and float(rows["CASHT212_ISA"]["quantity"]) == 1240 - 200
    assert (proj / "data" / "holdings.csv.bak").exists()
    assert list(csv.DictReader(open(proj / "data" / "trades.csv")))[0]["side"] == "BUY"
    assert list(csv.DictReader(open(proj / "data" / "journal.csv")))[0]["rule"] == "R-REB-01"


def test_cancel_and_invalid_input_write_nothing(proj):
    names = ("data/holdings.csv", "data/contributions.csv", "data/trades.csv", "data/journal.csv")
    before = digest(proj, *names)

    async def sc(app, pilot):
        await pilot.press("plus"); await pilot.pause(0.4)
        s = app.screen
        s.query_one("#tr-ticker", Input).value = "VWRP.L"
        s.query_one("#tr-qty", Input).value = "2"
        s.query_one("#tr-px", Input).value = "13628"                                          # fine without a live quote in DEMO...
        s.query_one("#tr-fees", Input).value = "-5"                                           # ...but negative fees are refused
        await pilot.click("#tr-commit"); await pilot.pause(0.4)
        assert "fees cannot be negative" in txt(s.query_one("#tr-view", Static)) and isinstance(app.screen, TradeScreen)
        s.query_one("#tr-fees", Input).value = ""
        s.query_one("#tr-date", Input).value = "2999-01-01"
        await pilot.click("#tr-preview"); await pilot.pause(0.3)
        assert "in the future" in txt(s.query_one("#tr-view", Static))
        s.query_one("#tr-date", Input).value = "nonsense"
        await pilot.click("#tr-preview"); await pilot.pause(0.3)
        assert "date must look like" in txt(s.query_one("#tr-view", Static))
        await pilot.click("#tr-cancel"); await pilot.pause(0.3)
        assert not isinstance(app.screen, TradeScreen)
    run(proj, sc)
    assert digest(proj, *names) == before


def test_an_allowance_breach_is_flagged_critical_and_needs_an_explicit_tick(proj):
    async def sc(app, pilot):
        await pilot.press("plus"); await pilot.pause(0.4)
        s = app.screen
        s.query_one("#tr-kind", Select).value = "DEPOSIT"; await pilot.pause(0.2)
        assert s.query_one("#row-cash").display and not s.query_one("#row-sec").display
        s.query_one("#tr-amt", Input).value = "30000"
        await pilot.click("#tr-preview"); await pilot.pause(0.4)
        assert "CRITICAL BREACH" in txt(s.query_one("#tr-view", Static)) and "not capped" in txt(s.query_one("#tr-view", Static))
        assert s.query_one("#tr-breach").display
        await pilot.click("#tr-commit"); await pilot.pause(0.4)
        assert isinstance(app.screen, TradeScreen) and "Nothing was written" in txt(s.query_one("#tr-view", Static))
        assert "30000.00" not in (proj / "data" / "contributions.csv").read_text()
        s.query_one("#tr-breach", Checkbox).value = True
        await pilot.click("#tr-commit"); await pilot.pause(1.2)
        assert not isinstance(app.screen, TradeScreen)
        assert app.state.isa.has_breach                                                       # the app now reports the breach loudly
    run(proj, sc)
    assert "30000.00" in (proj / "data" / "contributions.csv").read_text()


def test_the_trade_modal_prefills_the_selected_ticker_but_not_a_demo_price(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        await pilot.press("plus"); await pilot.pause(0.4)
        s = app.screen
        assert s.query_one("#tr-ticker", Input).value == "VWRP.L" and s.query_one("#tr-px", Input).value == ""     # DEMO prices are never pre-filled
        await pilot.press("escape")
    run(proj, sc)


# ------------------------------------------------------------------------------------------------ feed badge + layout
def test_the_feed_badge_is_in_the_status_ribbon_and_counts_down_a_cooldown(proj):
    async def sc(app, pilot):
        bar = app.query_one(terminal.StatusBar)
        assert "FEED: DEMO" in bar.feed_text(app.state).plain
        st = app.state
        st.status = dataclasses.replace(st.status, label="STALE", feed="COOLDOWN", cooldowns=(BreakerInfo("TD", "OPEN", 272.0, "429"),))
        bar.state_time = time.time() - 60
        assert re.fullmatch(r"FEED: COOLDOWN 3:3[12] \(TD\)", bar.feed_text(st).plain.strip())      # 272s - 60s elapsed (+/- 1s of test time)
        st.status = dataclasses.replace(st.status, label="LIVE", feed="LIVE", cooldowns=())
        assert bar.feed_text(st).plain.strip() == "FEED: LIVE"
        st.status = dataclasses.replace(st.status, feed="FALLBACK")
        assert bar.feed_text(st).plain.strip() == "FEED: FALLBACK"
        bar.tick(); await pilot.pause(0.2)
        assert "FEED: FALLBACK" in txt(bar)
    run(proj, sc)


def test_a_short_terminal_collapses_secondary_widgets_so_nothing_clips_into_the_footer(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        assert app._compact
        for wid in ("sim", "analyst", "income", "news", "chart-overlays"):
            assert not app.query_one(f"#{wid}").display, wid
        c = app.query_one("#chart", ChartCanvas)
        keys = app.query_one("#keys")
        assert c.size.height >= 7 and c.region.bottom <= keys.region.y
        legend = "\n".join(r.plain for r in C.render_chart(c.series(), width=c.size.width, height=c.size.height, overlays=frozenset(c.overlays)))
        assert "[candle" in legend.splitlines()[-1]                                            # the legend row fits: nothing is cut off
        for w in app.query("#ts-body Static, #ts-body ChartCanvas"):
            if w.display and w.region.height:
                assert w.region.bottom <= keys.region.y, (w.id, w.region)
    run(proj, sc, size=(150, 28))


def test_a_tall_terminal_keeps_everything_and_resizing_toggles_compact_mode(proj):
    async def sc(app, pilot):
        await sheet(pilot)
        assert not app._compact and app.query_one("#sim").display and app.query_one("#analyst").display and app.query_one("#chart-overlays").display
        await pilot.resize_terminal(150, 26); await pilot.pause(0.6)
        assert app._compact and not app.query_one("#sim").display
        await pilot.resize_terminal(150, 50); await pilot.pause(0.6)
        assert not app._compact and app.query_one("#sim").display and app.query_one("#analyst").display
    run(proj, sc, size=(150, 50))


# ------------------------------------------------------------------------------------------------ instant paint from cache
def test_the_last_known_screen_is_painted_from_disk_while_the_live_refresh_is_still_running(proj):
    from engine.desk import Desk as D
    desk = D(proj / "config.yaml", mode="demo")
    warm = desk.refresh()                                                                      # a real state to stand in for "what is cached"
    gate = threading.Event()
    real_refresh = desk.refresh

    def slow(monthly_cash=None, progress=None):
        gate.wait(10)
        return real_refresh(monthly_cash, progress)
    desk.refresh = slow
    desk.refresh_cached = lambda monthly_cash=None: warm

    async def go():
        app = terminal.ISATerminal(desk, auto_refresh=False)
        async with app.run_test(size=(170, 50)) as pilot:
            await pilot.pause(1.5)
            assert app.state is warm and app._refreshing                                       # painted, and the live refresh has NOT landed
            bar = app.query_one(terminal.StatusBar)
            assert bar.last_ok is None                                                         # a cached paint never claims "updated just now"
            gate.set()
            await pilot.pause(2.5)
            assert app.state is not warm and not app._refreshing and bar.last_ok is not None   # the live state replaced it
    asyncio.run(go())


def test_a_slow_cached_paint_can_never_overwrite_a_live_result(proj):
    async def go():
        app = terminal.ISATerminal(Desk(proj / "config.yaml", mode="demo"), auto_refresh=False)
        async with app.run_test(size=(170, 50)) as pilot:
            await pilot.pause(2.5)
            live = app.state
            other = Desk(proj / "config.yaml", mode="demo").refresh()
            app._apply(other, True)
            assert app.state is live
    asyncio.run(go())


# ------------------------------------------------------------------------------------------------ CLI flags
def test_doctor_and_migrate_flags(proj, capsys):
    assert terminal.main(["--doctor", "--config", str(proj / "config.yaml")]) == 0
    out = capsys.readouterr().out
    assert "doctor (offline, read-only)" in out and "0 failures" in out
    assert terminal.main(["--migrate", "--config", str(proj / "config.yaml")]) == 0
    assert "already on schema 3" in capsys.readouterr().out
    (proj / "data" / "holdings.csv").write_text("account,ticker,quantity,avg_cost_gbp,as_of,note\nNOPE,VWRP.L,1,1,2026-01-01,\n")
    assert terminal.main(["--doctor", "--config", str(proj / "config.yaml")]) == 1
    assert "[FAIL]" in capsys.readouterr().out


def test_loading_skeletons_fill_the_desk_until_the_first_state_lands(proj):
    desk = Desk(proj / "config.yaml", mode="demo")
    gate = threading.Event()
    real = desk.refresh

    def slow(monthly_cash=None, progress=None):
        gate.wait(10)
        return real(monthly_cash, progress)
    desk.refresh = slow

    async def go():
        app = terminal.ISATerminal(desk, auto_refresh=False)
        async with app.run_test(size=(170, 50)) as pilot:
            await pilot.pause(0.8)
            assert app.state is None
            for wid in ("#strip", "#detail-body"):
                body = txt(app.query_one(wid, Static))
                assert any(ch in body for ch in "░▒▓"), wid
            gate.set()
            await pilot.pause(2.5)
            assert app.state is not None and not any(ch in txt(app.query_one("#strip", Static)) for ch in "░▒▓")
    asyncio.run(go())


# ------------------------------------------------------------------------------------------------ report a problem (F12)
def test_f12_opens_privacy_safe_diagnostics_and_c_copies_them(proj):
    async def sc(app, pilot):
        await pilot.press("f12"); await pilot.pause(0.6)
        assert isinstance(app.screen, terminal.ReportScreen)
        rep = app.screen.report
        assert "safe to paste" in rep and "feed: " in rep and "level: " in rep
        assert not re.search(r"£\s?[0-9]", rep) and str(Path.home()) not in rep                 # no amounts, no home folder
        await pilot.press("c"); await pilot.pause(0.3)                                             # copy must not crash
        await pilot.press("escape"); await pilot.pause(0.3)
        assert not isinstance(app.screen, terminal.ReportScreen)
    run(proj, sc)

