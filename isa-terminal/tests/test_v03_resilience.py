"""v0.3 data resilience: per-provider circuit breakers (5-min 429 cooldown), batched Twelve Data history, the FEED badge, and
the guarantee that a feed problem can never lower the portfolio health score."""
from __future__ import annotations

import copy
import dataclasses
import json
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from engine.breaker import (ERROR_COOLDOWN_S, RATE_LIMIT_COOLDOWN_S, BreakerBoard, BreakerInfo, GuardedProvider, ProviderBreaker,
                            is_rate_limited)
from engine.copilot import health_text, portfolio_health, weekly_memo
from engine.desk import Desk
from engine.isa_engine import LONDON
from engine.market_intel import DataStatus, DataUnavailable, MarketIntel, feed_state
from engine.providers import (FinnhubClient, PlanLimit, ProviderChain, TwelveDataClient, parse_td_series, parse_td_series_batch,
                              period_to_outputsize)
from engine.ratelimit import CreditBudget

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


# ------------------------------------------------------------------------------------------------ breaker state machine
def test_a_429_opens_the_breaker_immediately_for_five_minutes_then_closes():
    clk = Clock()
    b = ProviderBreaker("TD", clock=clk)
    assert b.allow() and b.info().state == "CLOSED"
    b.trip_rate_limit()
    assert not b.allow() and b.info() == BreakerInfo("TD", "OPEN", RATE_LIMIT_COOLDOWN_S, "429") and RATE_LIMIT_COOLDOWN_S == 300
    clk.t += 299
    assert not b.allow() and b.seconds_left() == pytest.approx(1)
    clk.t += 2
    assert b.allow() and b.info().state == "CLOSED" and b.info().reason is None


def test_a_longer_retry_after_is_respected_never_shortened():
    clk = Clock()
    b = ProviderBreaker("FH", clock=clk)
    b.trip_rate_limit(retry_after=900)
    assert b.seconds_left() == pytest.approx(900)
    b2 = ProviderBreaker("FH", clock=clk)
    b2.trip_rate_limit(retry_after=10)
    assert b2.seconds_left() == pytest.approx(300)


def test_plain_errors_need_three_in_a_row_and_a_success_resets_the_count():
    clk = Clock()
    b = ProviderBreaker("YF", clock=clk)
    b.record_failure(); b.record_failure()
    assert b.allow()
    b.record_success()
    b.record_failure(); b.record_failure()
    assert b.allow()                                                       # the success broke the streak
    b.record_failure()
    assert not b.allow() and b.seconds_left() == pytest.approx(ERROR_COOLDOWN_S) and b.info().reason == "errors"


def test_a_failed_probe_after_the_cooldown_reopens_at_once():
    clk = Clock()
    b = ProviderBreaker("TD", clock=clk)
    b.trip_rate_limit()
    clk.t += 301
    assert b.allow()                                                       # half-open: one probe allowed
    b.record_failure()                                                     # ...and it failed
    assert not b.allow()
    b.record_success()
    assert b.allow() and b.info().reason is None


def test_breaker_clock_format():
    assert BreakerInfo("TD", "OPEN", 272.0, "429").clock == "4:32" and BreakerInfo("TD", "OPEN", 5.0, "429").clock == "0:05"


def test_the_board_persists_so_a_restart_does_not_rehammer_a_limited_api(tmp_path):
    clk = Clock()
    path = tmp_path / "breakers.json"
    BreakerBoard(path, clock=clk).get("TD").trip_rate_limit()
    saved = json.loads(path.read_text())
    assert set(saved) == {"TD"} and saved["TD"]["reason"] == "429" and path.stat().st_size < 200       # no secrets, tiny file
    clk.t += 120                                                           # "app restarted two minutes later"
    again = BreakerBoard(path, clock=clk)
    assert not again.get("TD").allow() and again.get("TD").seconds_left() == pytest.approx(180)
    assert [i.name for i in again.open_breakers()] == ["TD"] and again.get("FH").allow()
    clk.t += 400
    assert BreakerBoard(path, clock=clk).get("TD").allow()                 # expired entries are ignored


def test_a_corrupt_breaker_file_is_ignored_not_fatal(tmp_path):
    p = tmp_path / "breakers.json"
    p.write_text("{not json")
    assert BreakerBoard(p).get("TD").allow()
    p.write_text(json.dumps({"TD": {"open_until": "banana"}}))
    assert BreakerBoard(p).get("TD").allow()


def test_rate_limit_detection():
    class YFRateLimitError(Exception):
        pass
    assert is_rate_limited(YFRateLimitError("Too Many Requests. Rate limited. Try after a while."))
    assert is_rate_limited(Exception("HTTP Error 429: Too Many Requests")) and is_rate_limited(Exception("API rate limit reached"))
    assert not is_rate_limited(Exception("connection reset")) and not is_rate_limited(DataUnavailable("empty history"))


# ------------------------------------------------------------------------------------------------ guarded provider
class Inner:
    name = "inner"
    used = {"X"}

    def __init__(self, exc=None):
        self.exc, self.calls = exc, 0

    def history(self, t, period="5y"):
        self.calls += 1
        if self.exc:
            raise self.exc
        return f"hist:{t}:{period}"

    def gilt(self):
        self.calls += 1
        raise RuntimeError("BoE down")


def test_guard_passes_results_through_and_closes_the_breaker():
    br = ProviderBreaker("YF")
    g = GuardedProvider(Inner(), br, DataUnavailable)
    assert g.history("A", "1mo") == "hist:A:1mo" and g.name == "inner" and g.used == {"X"}


def test_a_rate_limit_opens_the_breaker_and_later_calls_fail_fast_without_touching_the_provider():
    class YFRateLimitError(Exception):
        pass
    inner = Inner(YFRateLimitError("Too Many Requests"))
    br = ProviderBreaker("YF")
    g = GuardedProvider(inner, br, DataUnavailable)
    with pytest.raises(YFRateLimitError):
        g.history("A")
    assert inner.calls == 1 and not br.allow()
    for _ in range(5):
        with pytest.raises(DataUnavailable, match="cooling down"):
            g.history("A")
    assert inner.calls == 1                                                # no rate-limit loop: the provider was not called again


def test_generic_errors_count_toward_the_threshold_but_data_unavailable_is_neutral():
    br = ProviderBreaker("YF")
    neutral = GuardedProvider(Inner(DataUnavailable("empty history")), br, DataUnavailable)
    for _ in range(5):
        with pytest.raises(DataUnavailable):
            neutral.history("A")
    assert br.allow()                                                      # an unknown ticker is not a sick provider
    broken = GuardedProvider(Inner(ConnectionError("reset")), br, DataUnavailable)
    for _ in range(3):
        with pytest.raises(ConnectionError):
            broken.history("A")
    assert not br.allow()


def test_the_bank_of_england_gilt_call_is_not_charged_to_yahoo():
    br = ProviderBreaker("YF")
    g = GuardedProvider(Inner(), br, DataUnavailable)
    for _ in range(4):
        with pytest.raises(RuntimeError):
            g.gilt()
    assert br.allow()


# ------------------------------------------------------------------------------------------------ batched Twelve Data history
BATCH = json.loads((FIX / "td_time_series_batch.json").read_text())


class Http:
    """Records every request; answers with the recorded REAL batch response (or a canned body)."""

    def __init__(self, body=None, status=200):
        self.body, self.status, self.calls = body, status, []

    def __call__(self, url, params, headers, timeout):
        self.calls.append((url, dict(params), dict(headers)))
        return self.status, (self.body if self.body is not None else BATCH)


def td(http, *, per_minute=8, clock=None, breaker=None):
    clk = clock or Clock()
    return TwelveDataClient("fake-td-key-0123456789", CreditBudget(per_minute, daily=780, reserve=1, clock=clk), http, clock=clk,
                            breaker=breaker or ProviderBreaker("TD", clock=clk))


def test_real_batch_response_parses_into_one_frame_per_symbol():
    frames, errs = parse_td_series_batch(BATCH, ["MSFT", "NVDA"])
    assert not errs and set(frames) == {"MSFT", "NVDA"}
    f = frames["MSFT"]
    assert list(f.columns) == ["Open", "High", "Low", "Close", "Volume"] and f.index.is_monotonic_increasing and len(f) == 3
    assert f.attrs["provider"] == "TD" and f.attrs["currency"] == "USD" and "Dividends" not in f.columns
    assert f["Close"].iloc[-1] == pytest.approx(492.85001) and f["Volume"].iloc[-1] == 12489400


def test_one_bad_symbol_in_a_batch_does_not_discard_the_others():
    body = {"MSFT": BATCH["MSFT"], "NOPE": {"code": 400, "message": "**symbol** not found: NOPE", "status": "error"}}
    frames, errs = parse_td_series_batch(body, ["MSFT", "NOPE", "GONE"])
    assert set(frames) == {"MSFT"} and "400" in errs["NOPE"] and errs["GONE"] == "missing from the response"


def test_a_missing_volume_column_is_unknown_not_zero():
    j = {"meta": {"currency": "", "symbol": "GBP/USD"}, "status": "ok", "values": [{"datetime": "2026-11-27", "open": "1.3", "high": "1.31", "low": "1.29", "close": "1.3"}]}
    assert pd.isna(parse_td_series(j)["Volume"].iloc[0])


def test_history_many_is_one_request_costing_one_credit_per_symbol_with_the_key_only_in_a_header():
    http = Http()
    c = td(http)
    frames, errs = c.history_many(["MSFT", "NVDA"], 3)
    assert len(http.calls) == 1 and not errs and set(frames) == {"MSFT", "NVDA"}
    url, params, headers = http.calls[0]
    assert url.endswith("/time_series") and params["symbol"] == "MSFT,NVDA" and params["outputsize"] == 3
    assert "fake-td-key" not in json.dumps(params) and "fake-td-key" not in url and headers["Authorization"].startswith("apikey ")
    assert c.budget.available() == 8 - 1 - 2                                # reserve 1 + two credits spent


def test_history_many_only_sends_as_many_symbols_as_the_budget_allows_in_priority_order():
    http = Http({"MSFT": BATCH["MSFT"], "NVDA": BATCH["NVDA"]})
    c = td(http, per_minute=3)                                              # 3 per minute - 1 reserve = 2 spendable
    frames, _ = c.history_many(["MSFT", "NVDA", "AAPL", "GOOGL"], 3)
    assert http.calls[0][1]["symbol"] == "MSFT,NVDA" and set(frames) == {"MSFT", "NVDA"}


def test_history_many_maps_class_b_tickers_and_skips_what_td_does_not_serve():
    c = td(Http({"MSFT": BATCH["MSFT"], "BRK.B": BATCH["NVDA"]}))
    frames, _ = c.history_many(["MSFT", "BRK-B", "^FTSE", "GBPUSD=X"], 3)
    assert set(frames) == {"MSFT", "BRK-B"}                                 # indices never go through the batch; BRK-B -> BRK.B -> BRK-B


def test_a_top_level_429_on_a_batch_raises_trips_the_breaker_and_stops_the_loop():
    clk = Clock()
    http = Http({"code": 429, "message": "You have run out of API credits for the current minute.", "status": "error"})
    br = ProviderBreaker("TD", clock=clk)
    c = td(http, clock=clk, breaker=br)
    with pytest.raises(DataUnavailable, match="rate limit"):
        c.history_many(["MSFT", "NVDA"], 3)
    assert not br.allow() and br.info().reason == "429" and len(http.calls) == 1
    for _ in range(4):
        with pytest.raises(DataUnavailable, match="cooling down"):
            c.history_many(["MSFT", "NVDA"], 3)
    assert len(http.calls) == 1                                             # five attempts, ONE request


def test_a_bad_api_key_on_a_batch_is_not_swallowed_as_a_per_symbol_error():
    c = td(Http({"code": 401, "message": "**apikey** parameter is incorrect or not specified.", "status": "error"}))
    with pytest.raises(DataUnavailable):
        c.history_many(["MSFT", "NVDA"], 3)


def test_finnhub_429_trips_its_own_breaker_and_does_not_affect_twelve_data():
    clk = Clock()
    board = BreakerBoard(clock=clk)

    def http(url, params, headers, timeout):
        return 429, {"error": "API limit reached. Please try again later."}
    fh = FinnhubClient("fake-fh-key-0123456789", CreditBudget(50, clock=clk), http, breaker=board.get("FH"))
    with pytest.raises(DataUnavailable, match="rate limit"):
        fh.quote("MSFT")
    assert not board.get("FH").allow() and board.get("TD").allow()
    with pytest.raises(DataUnavailable, match="cooling down"):
        fh.quote("MSFT")


def test_three_network_errors_open_the_breaker_for_two_minutes():
    clk = Clock()

    def boom(url, params, headers, timeout):
        raise TimeoutError("timed out")
    br = ProviderBreaker("TD", clock=clk)
    c = td(boom, clock=clk, breaker=br)
    for _ in range(3):
        with pytest.raises(DataUnavailable, match="network error"):
            c.history_many(["MSFT", "NVDA"], 3)
    assert not br.allow() and br.seconds_left() == pytest.approx(ERROR_COOLDOWN_S)


def test_period_maps_to_a_bar_count():
    assert period_to_outputsize("1mo") == 35 and period_to_outputsize("5y") == 1300 and period_to_outputsize("weird") == 1300


# ------------------------------------------------------------------------------------------------ chain failover + FEED state
class FakeYF:
    name = "YF"

    def __init__(self):
        self.calls = []

    def history(self, t, period="5y"):
        self.calls.append((t, period))
        idx = pd.bdate_range(end="2026-11-27", periods=5)
        df = pd.DataFrame({"Open": 1.0, "High": 2.0, "Low": 0.5, "Close": 1.5, "Volume": 10.0}, index=idx)
        df.attrs.update({"provider": "YF", "currency": "USD"})
        return df


def test_when_twelve_data_is_cooling_down_history_falls_back_to_yahoo_and_the_chain_records_it():
    clk = Clock()
    br = ProviderBreaker("TD", clock=clk)
    br.trip_rate_limit()
    yf = FakeYF()
    chain = ProviderChain(td=td(Http(), clock=clk, breaker=br), yf=yf)
    df = chain.history("MSFT", "1y")
    assert df.attrs["provider"] == "YF" and yf.calls == [("MSFT", "1y")] and chain.fallbacks and "cooling down" in chain.fallbacks[0]
    chain.reset_cycle()
    assert chain.fallbacks == []


def test_a_plan_restriction_is_routing_not_a_fallback():
    chain = ProviderChain(yf=FakeYF())
    chain._note("TD history AZN.L: Twelve Data 403: available starting with the Grow plan")
    chain._note("TD does not serve AZN.L on this plan")
    assert chain.fallbacks == [] and len(chain.log) == 2
    chain._note("TD history MSFT: Twelve Data network error: TimeoutError")
    assert len(chain.fallbacks) == 1


@pytest.mark.parametrize("label,cool,fb,want", [
    ("LIVE", [], 0, "LIVE"), ("LIVE", [], 2, "FALLBACK"), ("STALE", [], 0, "FALLBACK"), ("LIVE", [object()], 0, "COOLDOWN"),
    ("STALE", [object()], 3, "COOLDOWN"), ("OFFLINE", [], 0, "OFFLINE"), ("OFFLINE", [object()], 0, "COOLDOWN"),
    ("DEMO", [], 0, "DEMO"), ("DEMO", [object()], 5, "DEMO")])
def test_feed_state_truth_table_and_demo_always_wins(label, cool, fb, want):
    assert feed_state(label, cool, fb) == want


def test_feed_badge_text():
    s = DataStatus("LIVE", feed="LIVE")
    assert s.feed_badge == "FEED: LIVE"
    s = DataStatus("STALE", feed="COOLDOWN", cooldowns=(BreakerInfo("TD", "OPEN", 272, "429"), BreakerInfo("FH", "OPEN", 30, "429")))
    assert s.feed_badge == "FEED: COOLDOWN 0:30 (FH/TD)"
    assert DataStatus("DEMO", feed="DEMO").feed_badge == "FEED: DEMO"


class Live:
    def __init__(self):
        self.fail = False
        self.batches = []

    def history(self, t, period="5y"):
        if self.fail:
            raise DataUnavailable("down")
        idx = pd.bdate_range(end="2026-11-18", periods=300)
        df = pd.DataFrame({"Open": 1.0, "High": 2.0, "Low": 0.5, "Close": 1.5, "Volume": 10.0}, index=idx)
        df.attrs.update({"provider": "YF", "currency": "USD"})
        return df

    def metadata(self, t):
        return {"currency": "USD", "instrumentType": "EQUITY"}

    def prefetch_history(self, tickers, size):
        self.batches.append((list(tickers), size))
        if self.fail:
            raise DataUnavailable("down")
        out = {}
        for t in tickers:
            df = self.history(t)
            out[t] = df if size > 100 else df.iloc[-35:]
        return out


def test_status_reports_each_feed_state(tmp_path):
    clk = Clock()
    live = Live()
    mi = MarketIntel(tmp_path, live=live, mode="auto", clock=clk, ttl={"history": 3600})
    mi.begin_cycle()
    mi.history("MSFT")
    assert mi.status().feed == "LIVE" and mi.status().feed_badge == "FEED: LIVE"
    clk.t += 7200
    live.fail = True
    mi.begin_cycle()
    mi.history("MSFT")                                                      # stored bars served because the live call failed
    st = mi.status()
    assert st.label == "STALE" and st.feed == "FALLBACK"
    mi.breakers.get("TD").trip_rate_limit()
    assert mi.status().feed == "COOLDOWN" and mi.status().feed_badge.startswith("FEED: COOLDOWN 5:00 (TD)")
    d = MarketIntel(tmp_path / "d", mode="demo")
    d.begin_cycle()
    d.history("VWRP.L")
    assert d.status().feed == "DEMO"


def test_prefetch_fills_the_store_in_batches_and_skips_what_is_fresh(tmp_path):
    clk = Clock()
    live = Live()
    mi = MarketIntel(tmp_path, live=live, mode="auto", clock=clk, ttl={"history": 3600})
    assert mi.prefetch_history(["MSFT", "NVDA", "AAPL"]) == 3
    assert live.batches == [(["MSFT", "NVDA", "AAPL"], 1300)]               # ONE batched request, full history
    assert mi.prefetch_history(["MSFT", "NVDA", "AAPL"]) == 0 and len(live.batches) == 1       # fresh: nothing to do
    assert mi.history("NVDA").source == "cache" and len(mi.history("NVDA").df) == 300
    clk.t += 7200                                                           # stale -> a one-month top-up batch, verified by overlap
    assert mi.prefetch_history(["MSFT", "NVDA"]) == 2 and live.batches[-1] == (["MSFT", "NVDA"], 35)


def test_a_failing_batch_never_raises_and_leaves_the_per_ticker_path_intact(tmp_path):
    live = Live()
    live.fail = True
    mi = MarketIntel(tmp_path, live=live, mode="auto")
    assert mi.prefetch_history(["MSFT"]) == 0
    assert MarketIntel(tmp_path / "x", mode="demo").prefetch_history(["MSFT"]) == 0
    assert MarketIntel(tmp_path / "y", live=object(), mode="auto").prefetch_history(["MSFT"]) == 0          # provider without batching


# ------------------------------------------------------------------------------------------------ health is decoupled from the feed
@pytest.fixture(scope="module")
def state(tmp_path_factory):
    d = tmp_path_factory.mktemp("health")
    shutil.copy(ROOT / ("config.example.yaml" if (ROOT / "config.example.yaml").exists() else "config.yaml"), d / "config.yaml")
    shutil.copy(ROOT / "handbook.md", d / "handbook.md")
    shutil.copytree(ROOT / "data", d / "data", ignore=shutil.ignore_patterns("samples", "*.example.csv"))
    for f in (ROOT / "data").glob("*.example.csv"):
        shutil.copy(f, d / "data" / f.name.replace(".example", ""))
    return Desk(d / "config.yaml", mode="demo", now_fn=lambda: datetime(2026, 11, 18, 15, 36, tzinfo=LONDON)).refresh()


@pytest.mark.parametrize("label", ["LIVE", "STALE", "DEMO", "OFFLINE"])
def test_the_health_score_is_identical_whatever_the_feed_is_doing(state, label):
    base = portfolio_health(state)
    st = copy.copy(state)
    st.status = dataclasses.replace(state.status, label=label, feed={"LIVE": "LIVE", "STALE": "FALLBACK", "DEMO": "DEMO", "OFFLINE": "OFFLINE"}[label])
    h = portfolio_health(st)
    assert h.score == base.score and h.grade == base.grade and h.score is not None
    assert not any("data" in c.name.lower() or "feed" in c.name.lower() for c in h.components)


def test_with_no_prices_at_all_health_is_not_scored_rather_than_zero(state):
    pf = state.portfolio
    dead = dataclasses.replace(pf, positions=tuple(dataclasses.replace(p, price_gbp=None, valued_at_cost=True) for p in pf.positions))
    st = copy.copy(state)
    st.portfolio = dead
    h = portfolio_health(st)
    assert h.score is None and h.grade == "n/a" and "data-feed problem" in h.note
    txt = health_text(st)
    assert "not scored" in txt and "0/100" not in txt
    assert "not scored" in weekly_memo(st)


def test_some_unpriced_holdings_still_score_and_say_so(state):
    pf = state.portfolio
    pos = list(pf.positions)
    pos[0] = dataclasses.replace(pos[0], price_gbp=None, valued_at_cost=True)
    st = copy.copy(state)
    st.portfolio = dataclasses.replace(pf, positions=tuple(pos))
    h = portfolio_health(st)
    assert h.score is not None and "valued at cost" in h.note and "valued at cost" in health_text(st)


def test_an_empty_portfolio_is_not_scored(state):
    st = copy.copy(state)
    st.portfolio = dataclasses.replace(state.portfolio, positions=())
    h = portfolio_health(st)
    assert h.score is None and "No holdings" in h.note
