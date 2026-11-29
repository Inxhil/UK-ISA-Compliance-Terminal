"""The instant-paint pass: disk only, no network, never DEMO, and it never leaks into a concurrent live worker."""
from __future__ import annotations

import threading

import pytest

from conftest import build_project
from engine.desk import Desk
from engine.market_intel import MarketIntel
from test_market_intel import FakeProvider

ZERO_TTL = {"quote": 0, "fx": 0, "history": 0, "info": 0, "news": 0, "gilt": 0, "meta": 0}


def test_cache_only_reads_the_cache_makes_no_live_call_and_marks_old_data_stale(tmp_path):
    live = FakeProvider()
    mi = MarketIntel(tmp_path, live=live, mode="auto", ttl=ZERO_TTL)
    warm = mi.quotes(["VWRP.L", "AZN.L"])
    assert warm and live.calls["closes"] == 1
    mi.begin_cycle()
    with mi.cache_only():
        cold = mi.quotes(["VWRP.L", "AZN.L"])
    assert live.calls["closes"] == 1                                                  # not one more provider call
    assert {t: q.price_gbp for t, q in cold.items()} == {t: q.price_gbp for t, q in warm.items()}
    assert all(q.source == "stale" for q in cold.values()) and mi.status().label == "STALE" and mi.status().feed == "FALLBACK"


def test_cache_only_never_invents_demo_data_when_nothing_is_cached(tmp_path):
    live = FakeProvider()
    live.fail = True
    mi = MarketIntel(tmp_path, live=live, mode="auto")
    with mi.cache_only():
        assert mi.quotes(["VWRP.L"]) == {} and mi.history("VWRP.L") is None
    mi.begin_cycle()
    assert mi.quotes(["VWRP.L"])["VWRP.L"].source == "demo"                          # the ordinary pass still falls back, labelled DEMO
    assert mi.status().label == "DEMO"


def test_the_flag_is_per_thread_so_a_live_worker_is_unaffected(tmp_path):
    live = FakeProvider()
    mi = MarketIntel(tmp_path, live=live, mode="auto", ttl=ZERO_TTL)
    inside, release, result = threading.Event(), threading.Event(), {}

    def cached_pass():
        with mi.cache_only():
            inside.set()
            release.wait(5)
            result["flag_in_thread"] = mi._cache_only

    t = threading.Thread(target=cached_pass)
    t.start()
    inside.wait(5)
    got = mi.quotes(["VWRP.L"])                                                       # main thread, while the other is inside cache_only()
    release.set()
    t.join()
    assert got["VWRP.L"].source == "live" and live.calls["closes"] == 1 and result["flag_in_thread"] is True and mi._cache_only is False


@pytest.fixture
def proj(tmp_path):
    return build_project(tmp_path / "p")


def test_desk_refresh_cached_is_none_in_demo_and_with_an_empty_cache(proj):
    assert Desk(proj / "config.yaml", mode="demo").refresh_cached() is None
    live = FakeProvider()
    live.fail = True
    desk = Desk(proj / "config.yaml", mode="live", mi=MarketIntel(proj / ".cache", live=live, mode="live"))
    assert desk.refresh_cached() is None and live.calls["closes"] == 0


def test_desk_refresh_cached_returns_the_last_known_state_labelled_stale_without_touching_the_network(proj):
    live = FakeProvider()
    mi = MarketIntel(proj / ".cache", live=live, mode="auto", ttl=ZERO_TTL)
    desk = Desk(proj / "config.yaml", mode="auto", mi=mi)
    first = desk.refresh()
    assert first.data_label in ("LIVE", "STALE") and live.calls["closes"] >= 1
    calls = dict(live.calls)
    st = desk.refresh_cached()
    assert st is not None and live.calls == calls                                     # no provider call of any kind
    # the fake provider lacks most of the 20 tickers, which legitimately trips the feed-wide breaker (COOLDOWN); either way it is NOT live/demo
    assert st.data_label == "STALE" and st.status.feed in ("FALLBACK", "COOLDOWN") and st.status.feed not in ("LIVE", "DEMO")
    assert {t: q.price_gbp for t, q in st.quotes.items() if q.price_gbp} == {t: q.price_gbp for t, q in first.quotes.items() if q.price_gbp}
    assert st.portfolio.total_gbp == pytest.approx(first.portfolio.total_gbp)
