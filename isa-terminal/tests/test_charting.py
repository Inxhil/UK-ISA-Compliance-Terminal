"""Chart maths + renderer: weekly resampling, exact bar aggregation, indicators, rebasing, hit-testing and golden frames."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from engine.charting import (Y_AXIS_W, Palette, add_indicators, bin_to_width, build_compare, build_series, compare_text, crosshair_text,
                             fmt_vol, index_from_x, layout, period_pct, rebase, render_chart, render_compare, resample_weekly,
                             scrub, window)


def frame(n=300, seed=3, start="2024-01-01"):
    idx = pd.bdate_range(start, periods=n)
    rng = np.random.default_rng(seed)
    c = 100 + np.cumsum(rng.normal(0, 1, n))
    return pd.DataFrame({"Open": c - 0.3, "High": c + 1.0, "Low": c - 1.0, "Close": c, "Volume": rng.integers(1000, 9000, n).astype(float)}, index=idx)


# ------------------------------------------------------------------------------------------------ weekly aggregation
def test_weekly_candle_is_monday_open_max_high_min_low_friday_close_summed_volume():
    idx = pd.bdate_range("2026-03-02", periods=10)                     # Mon 2 Mar .. Fri 13 Mar = two full weeks
    df = pd.DataFrame({"Open": [10, 11, 12, 13, 14, 20, 21, 22, 23, 24.0], "High": [15, 16, 17, 18, 19, 25, 26, 27, 28, 29.0],
                       "Low": [5, 6, 7, 8, 9, 15, 16, 17, 18, 19.0], "Close": [11, 12, 13, 14, 15, 21, 22, 23, 24, 25.0],
                       "Volume": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10.0]}, index=idx)
    w = resample_weekly(df)
    assert len(w) == 2
    a, b = w.iloc[0], w.iloc[1]
    assert (a.Open, a.High, a.Low, a.Close, a.Volume, a._n) == (10, 19, 5, 15, 15, 5)           # Mon open .. Fri close
    assert (b.Open, b.High, b.Low, b.Close, b.Volume) == (20, 29, 15, 25, 40)
    assert w.index[0] == pd.Timestamp("2026-03-06") and w.index[1] == pd.Timestamp("2026-03-13")  # dated by the week's last trading day
    assert pd.Timestamp(a._start) == pd.Timestamp("2026-03-02")


def test_a_bank_holiday_week_uses_the_days_that_traded():
    idx = pd.DatetimeIndex(["2026-04-07", "2026-04-08", "2026-04-09", "2026-04-10"])                # Mon 6 Apr missing
    df = pd.DataFrame({"Open": [1, 2, 3, 4.0], "High": [5, 6, 7, 8.0], "Low": [0.5, 1, 2, 3.0], "Close": [2, 3, 4, 5.0], "Volume": [1, 1, 1, 1.0]}, index=idx)
    w = resample_weekly(df)
    assert len(w) == 1 and (w.iloc[0].Open, w.iloc[0].Close, w.iloc[0]._n) == (1, 5, 4) and w.iloc[0].High == 8 and w.iloc[0].Low == 0.5


def test_weekly_volume_stays_unknown_when_every_day_is_unknown():
    idx = pd.bdate_range("2026-03-02", periods=5)
    df = pd.DataFrame({"Open": 1.0, "High": 2.0, "Low": 0.5, "Close": 1.5, "Volume": np.nan}, index=idx)
    assert np.isnan(resample_weekly(df).iloc[0].Volume)                 # not 0


def test_weekly_toggle_only_applies_to_6m_and_longer():
    df = frame(1400)
    assert build_series(df, "1M", weekly=True).weekly is False and build_series(df, "1W", weekly=True).weekly is False
    for r in ("6M", "1Y", "5Y"):
        s = build_series(df, r, weekly=True, max_candles=400)
        assert s.weekly and s.label == "weekly bars"
    assert 50 <= len(build_series(df, "1Y", weekly=True, max_candles=400)) <= 53             # 252 days span 51 calendar weeks


# ------------------------------------------------------------------------------------------------ fitting to width
def test_binning_aggregates_exactly_and_never_exceeds_the_budget():
    df = frame(250)
    out = bin_to_width(df, 40)
    assert len(out) <= 40 and out["_n"].sum() == 250
    assert out["Volume"].sum() == pytest.approx(df["Volume"].sum())
    assert out["High"].max() == df["High"].max() and out["Low"].min() == df["Low"].min()
    assert out.iloc[-1].Close == df.iloc[-1].Close and out.iloc[0].Open == df.iloc[0].Open
    assert out.index[-1] == df.index[-1]                                          # the newest bar is never dropped or merged away


def test_binning_groups_from_the_newest_bar_so_the_right_edge_is_a_full_candle():
    df = frame(23)
    out = bin_to_width(df, 10)                                                    # k = 3 -> bins of 3 from the right; the OLDEST is partial
    assert list(out["_n"])[-1] == 3 and out["_n"].iloc[0] == 23 - 3 * (len(out) - 1)


def test_nothing_is_binned_when_it_already_fits():
    df = frame(30)
    assert len(bin_to_width(df, 100)) == 30 and (bin_to_width(df, 100)["_n"] == 1).all()


def test_build_series_windows_and_labels():
    df = frame(1400)
    assert [len(build_series(df, r, max_candles=2000)) for r in ("1W", "1M", "6M", "1Y", "5Y")] == [5, 21, 126, 252, 1260]
    s = build_series(df, "1Y", max_candles=60)
    assert len(s) <= 60 and s.label.endswith("-day bars") and sum(c.n for c in s.candles) == 252
    assert build_series(df, "1M", max_candles=60).label == "daily bars"
    assert build_series(pd.DataFrame(), "1Y").label == "no data" and len(build_series(None, "1Y")) == 0


def test_window_is_the_last_n_bars():
    df = frame(400)
    assert len(window(df, "1W")) == 5 and window(df, "1W").index[-1] == df.index[-1]


# ------------------------------------------------------------------------------------------------ indicators
def test_indicators_use_full_history_so_a_one_month_view_still_has_sma200():
    df = frame(400)
    s = build_series(df, "1M", max_candles=60)
    assert all(v is not None for v in s.sma200) and all(v is not None for v in s.sma50) and all(v is not None for v in s.bb_up)


def test_indicator_values():
    c = pd.Series(np.arange(1.0, 301.0), index=pd.bdate_range("2024-01-01", periods=300))
    df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1.0})
    d = add_indicators(df)
    assert d["SMA50"].iloc[-1] == pytest.approx(np.mean(np.arange(251.0, 301.0))) and np.isnan(d["SMA50"].iloc[48])
    assert d["SMA200"].iloc[-1] == pytest.approx(np.mean(np.arange(101.0, 301.0))) and np.isnan(d["SMA200"].iloc[198])
    last20 = np.arange(281.0, 301.0)
    assert d["BB_UP"].iloc[-1] == pytest.approx(last20.mean() + 2 * last20.std(ddof=0))      # population std (standard Bollinger)
    assert d["BB_LO"].iloc[-1] == pytest.approx(last20.mean() - 2 * last20.std(ddof=0))
    assert d["EMA20"].iloc[-1] < 300 and d["EMA20"].iloc[-1] > last20.mean() - 5


def test_indicators_are_computed_on_native_prices_not_rescaled():
    df = frame(260)
    a, b = add_indicators(df), add_indicators(df.assign(Close=df["Close"] * 100))
    assert (b["SMA50"] / a["SMA50"]).dropna().round(9).eq(100).all()


# ------------------------------------------------------------------------------------------------ normalised mode
def test_rebase_starts_at_zero_and_is_unit_free():
    assert rebase([100.0, 110.0, 90.0]) == pytest.approx([0.0, 10.0, -10.0])
    assert rebase([None, 50.0, 55.0]) == [None, 0.0, pytest.approx(10.0)]
    assert rebase([None, None]) == [None, None] and rebase([]) == []
    assert rebase([100.0, 150.0]) == pytest.approx(rebase([1.0, 1.5]))                              # pence vs pounds cannot matter


def test_compare_aligns_on_common_dates_and_both_start_at_zero():
    a = frame(300, seed=1)
    b = frame(300, seed=2).iloc[20:]                                              # benchmark history starts later
    cs = build_compare(a, b, "VUAG.L", "VWRP.L", "1Y", max_candles=500)
    assert cs.a[0] == 0.0 and cs.b[0] == 0.0 and len(cs) == 252
    common = a.index.intersection(b.index)[-252:]
    assert cs.dates[0] == common[0].date().isoformat() and cs.dates[-1] == common[-1].date().isoformat()
    exp = (a["Close"].loc[common[-1]] / a["Close"].loc[common[0]] - 1) * 100
    assert cs.final[0] == pytest.approx(exp)


def test_compare_handles_missing_or_disjoint_data_without_crashing():
    a = frame(50)
    assert len(build_compare(a, pd.DataFrame(), "A", "B")) == 0
    far = frame(50, start="2030-01-01")
    assert build_compare(a, far, "A", "B").label == "no overlapping dates"


def test_compare_in_pounds_and_dollars_is_unit_free():
    a = frame(260, seed=5)
    usd = a.assign(Close=a["Close"] * 1.27)                                       # same shape in another currency
    cs = build_compare(a, usd, "GBP series", "USD series", "1Y", max_candles=500)
    assert cs.a == pytest.approx(cs.b)


# ------------------------------------------------------------------------------------------------ readouts + hit testing
def test_crosshair_strip_contents_and_missing_volume_is_a_dash():
    df = frame(30)
    s = build_series(df, "1M", max_candles=100)
    t = crosshair_text(s, 0)
    assert t.startswith(s.candles[0].end) and "O " in t and "H " in t and "L " in t and "C " in t and "Vol " in t and "+0.0%" not in t[:5]
    c = s.candles[0]
    assert f"O {c.open:,.2f}" in t and f"C {c.close:,.2f}" in t
    nov = build_series(df.assign(Volume=np.nan), "1M", max_candles=100)
    assert crosshair_text(nov, 3).endswith("Vol —")
    assert crosshair_text(build_series(None), 0) == "—  no data"


def test_period_pct_is_measured_from_the_first_candle_open():
    s = build_series(frame(40), "1M", max_candles=100)
    exp = (s.candles[7].close / s.candles[0].open - 1) * 100
    assert period_pct(s.candles, 7) == pytest.approx(exp) and period_pct(s.candles, 99) is None
    assert f"{exp:+.1f}%" in crosshair_text(s, 7)


def test_weekly_and_binned_candles_show_their_date_span():
    s = build_series(frame(300), "1Y", weekly=True, max_candles=400)
    t = crosshair_text(s, 10)
    assert "→" in t and s.candles[10].end in t


def test_compare_readout():
    cs = build_compare(frame(100, seed=1), frame(100, seed=2), "AAA", "BBB", "6M", max_candles=200)
    t = compare_text(cs, 0)
    assert "AAA +0.0%" in t and "BBB +0.0%" in t and "vs benchmark +0.0pp" in t


@pytest.mark.parametrize("v,s", [(None, "—"), (float("nan"), "—"), (0.0, "0"), (950.0, "950"), (12_345.0, "12.35K"), (3_400_000.0, "3.40M"), (2.5e9, "2.50B")])
def test_fmt_vol(v, s):
    assert fmt_vol(v) == s


def test_mouse_column_maps_to_the_right_candle_and_axis_columns_map_to_none():
    n, width = 20, 80
    pw, step = layout(width, n)
    assert step == min(4, pw // n) and step >= 2
    assert index_from_x(Y_AXIS_W - 1, width, n) is None and index_from_x(0, width, n) is None
    for i in range(n):
        for dx in range(step):                                                   # the whole step span is the hit area
            assert index_from_x(Y_AXIS_W + i * step + dx, width, n) == i
    assert index_from_x(Y_AXIS_W + n * step + 5, width, n) is None


def test_scrubbing_clamps_and_starts_from_the_newest_candle():
    assert scrub(None, -1, 10) == 8 and scrub(None, +1, 10) == 9 and scrub(0, -1, 10) == 0 and scrub(9, +5, 10) == 9 and scrub(3, 2, 10) == 5
    assert scrub(None, 1, 0) == 0


# ------------------------------------------------------------------------------------------------ renderer
GOLD_DF = pd.DataFrame({"Open": [10, 12, 11, 9.0], "High": [13, 14, 12.5, 11.0], "Low": [9, 11, 8.0, 8.5], "Close": [12, 11, 9.5, 10.5],
                        "Volume": [100., 200., 400., 50.]}, index=pd.to_datetime(["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05"]))


def plain(rows):
    return [t.plain for t in rows]


def test_golden_candlestick_frame():
    s = build_series(GOLD_DF, "1W", max_candles=10)
    assert plain(render_chart(s, width=24, height=8, mode="candle")) == [
        '   14.00 ┤   │          ',
        '         ││  │  │       ',
        '         │█  █  │       ',
        '   11.00 ┤█  ▀  █  █    ',
        '         ││     ▀  █    ',
        '    8.00 ┤      │  │    ',
        '          03-02    03-05',
        '[candle · daily bars]   ']


def test_candle_glyphs_follow_the_open_close_geometry():
    t = render_chart(build_series(GOLD_DF, "1W", max_candles=10), width=24, height=8, mode="candle")
    rows = plain(t)
    col = lambda i: Y_AXIS_W + 3 * i
    cells = lambda i: "".join(r[col(i)] for r in rows[:6])
    assert cells(0) == " │██│ "            # up candle: wick, full-height body, wick
    assert cells(1) == "││█▀  "            # down candle whose body ends mid-cell -> an upper half-block
    assert cells(3) == "   ██│"
    up, down = Palette().up, Palette().down
    style_at = lambda row, c: next((sp.style for sp in t[row].spans if sp.start <= c < sp.end), None)
    assert str(style_at(2, col(0))) == up and str(style_at(2, col(1))) == down       # close>=open green, close<open red


def test_every_row_has_the_requested_width_and_the_requested_height():
    s = build_series(frame(300), "1Y", max_candles=80)
    for mode in ("candle", "line", "area"):
        rows = render_chart(s, width=90, height=20, mode=mode, overlays={"sma50", "sma200", "ema20", "bb", "volume", "avg_cost", "avg5y", "target"},
                            refs={"avg_cost": s.candles[-1].close, "avg5y": s.candles[0].close, "target": s.candles[-1].close * 1.1}, cursor=10)
        assert len(rows) == 20 and all(r.cell_len == 90 for r in rows), mode


def test_overlays_never_overwrite_candle_bodies():
    s = build_series(frame(300), "6M", max_candles=60)
    # SMA/EMA and an in-range reference line cannot widen the price scale, so both frames share the same geometry
    base = plain(render_chart(s, width=100, height=20, mode="candle"))
    over = plain(render_chart(s, width=100, height=20, mode="candle", overlays={"sma50", "ema20", "avg_cost"}, refs={"avg_cost": s.candles[-1].close}))
    assert base != over
    for b, o in zip(base[:18], over[:18]):
        for x, y in zip(b, o):
            if x in "█▀▄│":
                assert y == x


def test_volume_histogram_only_when_enabled_roomy_and_known():
    s = build_series(GOLD_DF, "1W", max_candles=10)
    assert not any("▁" in r or "█" in r for r in plain(render_chart(s, width=24, height=8, overlays={"volume"})[-1:]))
    big = plain(render_chart(s, width=40, height=16, overlays={"volume"}))
    assert any(r.startswith("Vol") for r in big) and sum(r.count("█") for r in big[-5:-2]) > 0
    nov = build_series(GOLD_DF.assign(Volume=np.nan), "1W", max_candles=10)
    assert not any(r.startswith("Vol") for r in plain(render_chart(nov, width=40, height=16, overlays={"volume"})))


def test_volume_bars_scale_to_the_window_maximum():
    s = build_series(GOLD_DF, "1W", max_candles=10)
    rows = plain(render_chart(s, width=40, height=16, overlays={"volume"}))
    vol_rows = rows[11:14]
    full = lambda i: "".join(r[Y_AXIS_W + 4 * i] for r in vol_rows)
    assert full(2) == "███" and full(3).strip(" ") != "███" and full(0).count("█") < 3          # candle 2 holds the max volume (400)


def test_cursor_is_a_background_tint_that_leaves_every_glyph_intact():
    s = build_series(frame(60), "1M", max_candles=21)
    a = render_chart(s, width=70, height=14, mode="candle")
    b = render_chart(s, width=70, height=14, mode="candle", cursor=4)
    assert plain(a) == plain(b)
    pw, step = layout(70, len(s))
    tinted = {c for r in range(12) for c in range(70) if any(sp.start <= c < sp.end and Palette().cursor_bg in str(sp.style) for sp in b[r].spans)}
    assert tinted == set(range(Y_AXIS_W + 4 * step, Y_AXIS_W + 5 * step))
    assert not any(Palette().cursor_bg in str(sp.style) for sp in a[3].spans)


def test_reference_lines_far_off_the_data_are_flagged_not_squashing_the_scale():
    s = build_series(GOLD_DF, "1W", max_candles=10)
    near = plain(render_chart(s, width=40, height=12, overlays={"target"}, refs={"target": 12.0}))
    assert any("┄" in r[Y_AXIS_W:] for r in near[:-2]) and "target 12.00" in near[-1] and "off-scale" not in near[-1]
    far = plain(render_chart(s, width=60, height=12, overlays={"target"}, refs={"target": 400.0}))
    assert "off-scale" in far[-1] and not any("┄" in r[Y_AXIS_W:] for r in far[:-2])
    assert "8.00" in "".join(far[:-2]) and "400.00" not in "".join(far[:-2])                     # the axis still shows the data
    missing = plain(render_chart(s, width=60, height=12, overlays={"avg_cost"}, refs={"avg_cost": None}))
    assert "avg cost —" in missing[-1]


def test_line_and_area_modes_draw_box_characters_and_fills():
    s = build_series(frame(80), "1M", max_candles=21)
    line = "".join(plain(render_chart(s, width=70, height=14, mode="line")))
    assert any(ch in line for ch in "╭╮╰╯") and "█" not in line
    area = "".join(plain(render_chart(s, width=70, height=14, mode="area")))
    assert area.count("█") > 100


def test_degenerate_inputs_degrade_to_a_message_not_an_exception():
    assert plain(render_chart(build_series(None), width=60, height=10))[0] == "no price history available"
    assert "too small" in plain(render_chart(build_series(frame(30), "1M"), width=14, height=10))[0]
    assert "too small" in plain(render_chart(build_series(frame(30), "1M"), width=60, height=4))[0]
    flat = pd.DataFrame({"Open": 5.0, "High": 5.0, "Low": 5.0, "Close": 5.0, "Volume": 1.0}, index=pd.bdate_range("2026-03-02", periods=10))
    assert len(render_chart(build_series(flat, "1M"), width=50, height=12)) == 12                  # zero-range price scale must not divide by zero
    one = frame(1)
    assert len(render_chart(build_series(one, "1M"), width=50, height=12)) == 12


def test_normalised_mode_draws_a_zero_line_and_both_series():
    cs = build_compare(frame(200, seed=1), frame(200, seed=2), "AAA.L", "VWRP.L", "6M", max_candles=100)
    rows = render_compare(cs, width=80, height=16, cursor=3)
    txt = plain(rows)
    assert len(rows) == 16 and all(r.cell_len == 80 for r in rows)
    assert any("┄" in r[Y_AXIS_W:] for r in txt[:14]) and "AAA.L" in txt[-1] and "VWRP.L" in txt[-1]
    assert any("%" in r[:Y_AXIS_W] for r in txt[:14])
    assert plain(render_compare(build_compare(None, None, "A", "B"), width=80, height=16))[0] == "no data"
