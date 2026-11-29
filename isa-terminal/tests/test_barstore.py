"""SQLite bar store: exact round-trips, unknown-is-not-zero, top-up safety (splits, gaps, vendor changes), corruption and
threads - plus the MarketIntel integration (fresh / top-up / full / stale / demo)."""
from __future__ import annotations

import sqlite3
import threading

import numpy as np
import pandas as pd
import pytest

from engine.barstore import TOPUP_MAX_FULL_AGE_S, BarStore, merge_topup
from engine.market_intel import DataUnavailable, MarketIntel


def frame(n=300, end="2026-11-18", base=100.0, provider="YF", currency="GBp", volume=1000.0, divs=None):
    idx = pd.bdate_range(end=end, periods=n)
    c = base + np.arange(n) * 0.1
    df = pd.DataFrame({"Open": c - 0.2, "High": c + 1, "Low": c - 1, "Close": c, "Volume": volume}, index=idx)
    if divs is not None:
        df["Dividends"] = divs
    df.attrs.update({"provider": provider, "currency": currency, "type": "EQUITY"})
    return df


@pytest.fixture
def store(tmp_path):
    t = [1_000_000.0]
    s = BarStore(tmp_path / "bars.sqlite3", clock=lambda: t[0])
    s.t = t
    return s


# ------------------------------------------------------------------------------------------------ round trips
def test_roundtrip_is_exact_and_keeps_the_vendor_currency_raw(store):
    df = frame(currency="GBp", base=13628.0)
    assert store.put("AZN.L", df, full=True)
    got = store.get("AZN.L")
    pd.testing.assert_frame_equal(got[["Open", "High", "Low", "Close", "Volume"]], df[["Open", "High", "Low", "Close", "Volume"]], check_freq=False)
    assert got.attrs == {"provider": "YF", "currency": "GBp", "type": "EQUITY"}          # still pence: only currency.py converts
    assert got["Close"].iloc[-1] == pytest.approx(13628.0 + 299 * 0.1)


def test_unknown_volume_and_dividends_come_back_unknown_never_zero(store):
    df = frame().assign(Volume=np.nan)
    store.put("X", df, full=True)
    got = store.get("X")
    assert got["Volume"].isna().all() and "Dividends" not in got.columns                    # no column == unknown
    d2 = frame(divs=0.0)
    d2.loc[d2.index[-1], "Dividends"] = 0.42
    store.put("Y", d2, full=True)
    y = store.get("Y")
    assert "Dividends" in y.columns and y["Dividends"].iloc[-1] == 0.42 and y["Dividends"].iloc[0] == 0.0


def test_missing_ticker_and_empty_frames_are_not_cached(store):
    assert store.get("NOPE") is None and store.age_s("NOPE") is None
    assert store.put("E", frame().iloc[0:0], full=True) is False and store.put("N", None, full=True) is False


def test_full_replaces_the_series_and_topup_only_upserts(store):
    store.put("T", frame(300, base=100), full=True)
    store.put("T", frame(300, base=500), full=True)                                       # e.g. a split-adjusted refetch
    assert store.get("T")["Close"].iloc[0] == pytest.approx(500.0) and len(store.get("T")) == 300
    new = frame(10, end="2026-11-25", base=529.9)                                          # overlaps the last 3-4 stored days
    store.put("T", new, full=False)
    got = store.get("T")
    assert got.index[-1] == pd.Timestamp("2026-11-25") and len(got) > 300 and got["Close"].iloc[0] == pytest.approx(500.0)


def test_ages_use_the_injected_clock_and_full_age_only_resets_on_full(store):
    store.put("T", frame(), full=True)
    store.t[0] += 3600
    assert store.age_s("T") == pytest.approx(3600) and store.full_age_s("T") == pytest.approx(3600)
    store.put("T", frame(5, end="2026-11-25"), full=False)
    assert store.age_s("T") == pytest.approx(0) and store.full_age_s("T") == pytest.approx(3600)
    store.t[0] += TOPUP_MAX_FULL_AGE_S
    assert store.can_topup("T") is False                                                  # a weekly full refresh is mandatory
    store.put("T", frame(), full=True)
    assert store.can_topup("T") is True
    store.put("SHORT", frame(100), full=True)
    assert store.can_topup("SHORT") is False and store.can_topup("NOPE") is False


def test_stats(store):
    store.put("A", frame(10), full=True)
    store.put("B", frame(20), full=True)
    s = store.stats()
    assert s["series"] == 2 and s["bars"] == 30 and s["bytes"] > 0


# ------------------------------------------------------------------------------------------------ merge_topup
def test_topup_accepts_a_consistent_continuation_and_new_rows_win_on_overlap():
    stored = frame(300)
    new = frame(20, end="2026-12-02", base=stored["Close"].iloc[-6] - 0.0)                  # overlaps; continues the series
    new = new.copy()
    new["Close"] = np.where(new.index.isin(stored.index), stored["Close"].reindex(new.index).fillna(0) * 1.001, new["Close"])
    out = merge_topup(stored, new)
    assert out is not None and out.index.is_monotonic_increasing and out.index[-1] == pd.Timestamp("2026-12-02")
    overlap = stored.index.intersection(new.index)
    assert len(out) == len(stored) + len(new.index.difference(stored.index)) and out.loc[overlap, "Close"].equals(new.loc[overlap, "Close"])
    assert out.attrs["currency"] == "GBp"


def test_topup_rejected_after_a_split_gap_or_vendor_change():
    stored = frame(300)
    split = frame(20, end="2026-11-25", base=stored["Close"].iloc[-1] / 2)                 # prices halved: restated history
    assert merge_topup(stored, split) is None
    far = frame(20, end="2027-03-01", base=stored["Close"].iloc[-1])                        # no overlap: a gap in the data
    assert merge_topup(stored, far) is None
    ok = frame(20, end="2026-11-25", base=stored["Close"].iloc[-15])
    assert merge_topup(stored, ok.assign(Close=stored["Close"].reindex(ok.index).fillna(ok["Close"]))) is not None
    other_vendor = ok.copy(); other_vendor.attrs["provider"] = "TD"
    assert merge_topup(stored, other_vendor) is None
    other_ccy = ok.copy(); other_ccy.attrs["currency"] = "GBP"                              # a pence/pounds flip must never be merged
    assert merge_topup(stored, other_ccy) is None
    assert merge_topup(None, ok) is None and merge_topup(stored, ok.iloc[0:0]) is None


# ------------------------------------------------------------------------------------------------ robustness
def test_a_corrupt_database_is_moved_aside_and_rebuilt(tmp_path):
    p = tmp_path / "bars.sqlite3"
    p.write_bytes(b"this is definitely not a sqlite file" * 100)
    s = BarStore(p)
    assert s.get("ANY") is None and s.put("A", frame(10), full=True) and len(s.get("A")) == 10
    assert list(tmp_path.glob("bars.sqlite3.corrupt-*"))                                    # kept for inspection, not deleted


def test_a_read_error_degrades_to_not_cached(store, monkeypatch):
    store.put("A", frame(10), full=True)
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")))
    assert store.get("A") is None and store.age_s("A") is None and store.put("A", frame(10), full=True) is False


def test_concurrent_writers_and_readers_do_not_corrupt_or_raise(tmp_path):
    s = BarStore(tmp_path / "c.sqlite3")
    errors = []

    def work(k):
        try:
            for i in range(15):
                s.put(f"T{k}", frame(60, base=k * 10 + i), full=(i % 5 == 0))
                got = s.get(f"T{k}")
                assert got is not None and len(got) >= 60
        except Exception as exc:                                                            # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors and s.stats()["series"] == 8


# ------------------------------------------------------------------------------------------------ MarketIntel integration
class Live:
    """A live provider that records the period each history call asked for."""
    name = "fake"

    def __init__(self):
        self.periods, self.fail, self.split = [], False, False
        self.end = "2026-11-18"

    def history(self, t, period="5y"):
        self.periods.append(period)
        if self.fail:
            raise DataUnavailable("down")
        n = 35 if period == "1mo" else 300
        base = 13000.0
        df = frame(n, end=self.end, base=base - (n - 300) * 0.1 if period == "1mo" else base, currency="GBp")
        if self.split:
            df[["Open", "High", "Low", "Close"]] = df[["Open", "High", "Low", "Close"]] / 2
        return df

    def metadata(self, t):
        return {"currency": "GBp", "instrumentType": "EQUITY"}


@pytest.fixture
def intel(tmp_path):
    t = [2_000_000.0]
    live = Live()
    mi = MarketIntel(tmp_path, live=live, mode="auto", clock=lambda: t[0], ttl={"history": 3600})
    return mi, live, t


def test_first_fetch_is_full_second_within_ttl_never_calls_the_provider(intel):
    mi, live, t = intel
    h = mi.history("AZN.L")
    assert live.periods == ["5y"] and h.source == "live" and len(h.df) == 300
    assert h.df["Close"].iloc[-1] == pytest.approx((13000.0 + 299 * 0.1) / 100)           # pence converted on the way OUT only
    assert mi.bars.get("AZN.L")["Close"].iloc[-1] == pytest.approx(13000.0 + 299 * 0.1)   # raw pence stored
    h2 = mi.history("AZN.L")
    assert live.periods == ["5y"] and h2.source == "cache"


def test_after_the_ttl_a_one_month_topup_extends_the_series(intel):
    mi, live, t = intel
    mi.history("AZN.L")
    t[0] += 7200
    live.end = "2026-11-25"                                                                # a week of new bars
    h = mi.history("AZN.L")
    assert live.periods == ["5y", "1mo"] and h.source == "live" and h.df.index[-1] == pd.Timestamp("2026-11-25") and len(h.df) > 300


def test_a_split_in_the_topup_forces_a_full_refetch_and_replaces_the_series(intel):
    mi, live, t = intel
    mi.history("AZN.L")
    t[0] += 7200
    live.split = True
    h = mi.history("AZN.L")
    assert live.periods == ["5y", "1mo", "5y"] and len(h.df) == 300
    assert mi.bars.get("AZN.L")["Close"].iloc[-1] == pytest.approx((13000.0 + 299 * 0.1) / 2)


def test_a_weekly_full_refresh_is_enforced(intel):
    mi, live, t = intel
    mi.history("AZN.L")
    t[0] += TOPUP_MAX_FULL_AGE_S + 10
    mi.history("AZN.L")
    assert live.periods == ["5y", "5y"]


def test_a_failing_provider_serves_the_stored_bars_as_stale(intel):
    mi, live, t = intel
    mi.history("AZN.L")
    t[0] += 7200
    live.fail = True
    h = mi.history("AZN.L")
    assert h.source == "stale" and len(h.df) == 300 and mi.status().label == "STALE"


def test_no_stored_bars_and_a_dead_feed_gives_none_not_invented_data(intel):
    mi, live, t = intel
    live.fail = True
    assert mi.history("NEVER.L") is None


def test_demo_mode_never_touches_the_store(tmp_path):
    mi = MarketIntel(tmp_path, mode="demo")
    h = mi.history("VWRP.L")
    assert h.source == "demo" and mi.bars.stats()["series"] == 0
