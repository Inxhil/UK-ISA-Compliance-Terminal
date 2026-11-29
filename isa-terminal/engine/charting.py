"""Chart maths and a pure text renderer for the tear-sheet (no I/O, no Textual).

Data side: indicators (SMA50/200, EMA20, Bollinger), windows (1W/1M/6M/1Y/5Y), weekly aggregation (Mon open / max high /
min low / Fri close) and fitting any number of bars to a column budget by exact OHLC aggregation (never by dropping bars).
All prices stay in the series' native major units (CLAUDE.md §2.6: indicators are computed on native, un-converted history);
ratio views (``rebase``) are unit-free, so a GBP ETF and a USD stock can be compared on one axis.

Render side: ``render_chart`` / ``render_compare`` return ``rich.text.Text`` rows. Candles use half-blocks (``▀ ▄ █``) for
the body - two price levels per terminal row - and a thin ``│`` for the wick; line mode uses box-drawing corners; area
mode fills below the line; volume is an eighth-block histogram. Overlays never overwrite a candle body, and the cursor is a
background tint, so a readout never obscures the data.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
import pandas as pd
from rich.text import Text

RANGE_BARS = {"1W": 5, "1M": 21, "6M": 126, "1Y": 252, "5Y": 1260}      # trading days shown (daily history is the only source)
RANGE_ORDER = tuple(RANGE_BARS)
WEEKLY_OK = frozenset({"6M", "1Y", "5Y"})                               # weekly candles make no sense for a 5-bar / 1-month view
MODES = ("candle", "line", "area")
OVERLAYS = ("sma50", "sma200", "ema20", "bb", "volume", "avg_cost", "avg5y", "target")
_AGG = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
_LAST = ("SMA50", "SMA200", "EMA20", "BB_UP", "BB_LO", "BB_MID")


@dataclass(frozen=True)
class Palette:
    up: str = "#00D26A"
    down: str = "#FF4D4D"
    line: str = "#00BFFF"
    area: str = "#14566B"
    sma50: str = "#FFB000"
    sma200: str = "#C586FF"
    ema20: str = "#FFFFFF"
    bb: str = "#6C7A89"
    ref_cost: str = "#FFD866"
    ref_avg: str = "#7EE7C5"
    ref_target: str = "#FF9F43"
    bench: str = "#FFB000"
    zero: str = "#6C7A89"
    axis: str = "#6C7A89"
    text: str = "#C8D0DA"
    vol_up: str = "#0B6B3A"
    vol_down: str = "#7A2A2A"
    cursor_bg: str = "#2A3140"


PALETTE = Palette()


# ------------------------------------------------------------------------------------------------ data
@dataclass(frozen=True)
class Candle:
    start: str                 # ISO date of the first source bar in this candle
    end: str                   # ISO date of the last source bar (the candle's date)
    open: float
    high: float
    low: float
    close: float
    volume: float | None       # None = unknown (never 0)
    n: int = 1                 # source bars aggregated into this candle


@dataclass(frozen=True)
class ChartSeries:
    candles: tuple[Candle, ...]
    sma50: tuple[float | None, ...]
    sma200: tuple[float | None, ...]
    ema20: tuple[float | None, ...]
    bb_up: tuple[float | None, ...]
    bb_lo: tuple[float | None, ...]
    label: str                 # "daily bars" | "weekly bars" | "3-day bars" | "2-week bars"
    range_key: str
    weekly: bool
    bars_per_candle: int

    def __len__(self) -> int:
        return len(self.candles)


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """SMA50/200, EMA20 and Bollinger(20, 2σ) on the FULL native daily Close (so a 1M view still has a valid SMA200)."""
    out = df.copy()
    c = out["Close"]
    out["SMA50"] = c.rolling(50, min_periods=50).mean()
    out["SMA200"] = c.rolling(200, min_periods=200).mean()
    out["EMA20"] = c.ewm(span=20, adjust=False, min_periods=20).mean()
    mid = c.rolling(20, min_periods=20).mean()
    sd = c.rolling(20, min_periods=20).std(ddof=0)
    out["BB_MID"], out["BB_UP"], out["BB_LO"] = mid, mid + 2 * sd, mid - 2 * sd
    return out


def window(df: pd.DataFrame, range_key: str) -> pd.DataFrame:
    n = RANGE_BARS.get(range_key, RANGE_BARS["1Y"])
    return df.iloc[-n:]


def _aggregate(df: pd.DataFrame, keys) -> pd.DataFrame:
    """Group consecutive bars by ``keys`` (aligned to df) into OHLCV candles. Index = last source date; ``_start``/``_n`` kept."""
    g = df.groupby(keys, sort=True)
    out = g.agg({**{k: v for k, v in _AGG.items()}, **{c: "last" for c in _LAST if c in df.columns}})
    out["Volume"] = g["Volume"].apply(lambda s: s.sum(min_count=1)) if "Volume" in df.columns else np.nan
    idx = pd.Series(df.index, index=df.index)
    out["_start"] = idx.groupby(keys, sort=True).first().values
    out["_n"] = g["Close"].size().values
    out.index = pd.DatetimeIndex(idx.groupby(keys, sort=True).last().values)
    return out


def resample_weekly(df: pd.DataFrame) -> pd.DataFrame:
    """Daily -> weekly candles: first trading day's Open, max High, min Low, last trading day's Close, summed Volume.

    Weeks run Monday..Friday (period ``W-FRI``); a holiday-shortened week simply uses the days that traded.
    """
    d = df.dropna(subset=["Close"])
    if d.empty:
        return d.assign(_start=pd.NaT, _n=0)
    return _aggregate(d, d.index.to_period("W-FRI"))


def bin_to_width(df: pd.DataFrame, max_candles: int) -> pd.DataFrame:
    """Aggregate consecutive bars so that at most ``max_candles`` remain (grouped from the newest bar backwards)."""
    d = df.dropna(subset=["Close"])
    n = len(d)
    if n <= max(1, max_candles):
        out = d.copy()
        out["_start"], out["_n"] = (d["_start"] if "_start" in d else d.index), (d["_n"] if "_n" in d else 1)
        return out
    k = math.ceil(n / max_candles)
    keys = (n - 1 - np.arange(n)) // k
    # rows from different aggregation levels may already carry _start/_n; fold them correctly
    base = d.copy()
    if "_start" not in base:
        base["_start"], base["_n"] = base.index, 1
    g = base.groupby(keys, sort=False)
    out = g.agg({**_AGG, **{c: "last" for c in _LAST if c in base.columns}})
    out["Volume"] = g["Volume"].apply(lambda s: s.sum(min_count=1)) if "Volume" in base.columns else np.nan
    out["_start"] = g["_start"].first().values
    out["_n"] = g["_n"].sum().values
    out.index = pd.DatetimeIndex(pd.Series(base.index, index=base.index).groupby(keys, sort=False).last().values)
    return out.sort_index()


def _opt(x) -> float | None:
    return None if x is None or (isinstance(x, float) and math.isnan(x)) or pd.isna(x) else float(x)


def _bars_label(weekly: bool, per: int) -> str:
    if weekly:
        return "weekly bars" if per <= 5 else f"{math.ceil(per / 5)}-week bars"
    return "daily bars" if per <= 1 else f"{per}-day bars"


def build_series(df: pd.DataFrame, range_key: str = "1Y", *, weekly: bool = False, max_candles: int = 100) -> ChartSeries:
    """Raw native daily OHLCV -> candles for ``range_key`` that fit ``max_candles`` columns (exact aggregation)."""
    if df is None or len(df) == 0 or "Close" not in df:
        return ChartSeries((), (), (), (), (), (), "no data", range_key, False, 1)
    w = window(add_indicators(df.dropna(subset=["Close"])), range_key)
    use_weekly = bool(weekly and range_key in WEEKLY_OK)
    if use_weekly:
        w = resample_weekly(w)
    agg = bin_to_width(w, max_candles)
    per = max(1, int(round(agg["_n"].mean()))) if len(agg) else 1
    if not use_weekly:
        per = max(1, math.ceil(len(w) / max(1, len(agg)))) if len(agg) else 1
    else:
        per = max(1, math.ceil(len(w) / max(1, len(agg)))) * 5 if len(agg) < len(w) else 5
    candles = tuple(Candle(pd.Timestamp(r._start).date().isoformat(), i.date().isoformat(), float(r.Open), float(r.High), float(r.Low),
                           float(r.Close), _opt(r.Volume), int(r._n)) for i, r in agg.iterrows())
    col = lambda name: tuple(_opt(v) for v in agg[name]) if name in agg else tuple(None for _ in candles)
    return ChartSeries(candles, col("SMA50"), col("SMA200"), col("EMA20"), col("BB_UP"), col("BB_LO"),
                       _bars_label(use_weekly, per), range_key, use_weekly, per)


def rebase(values: Sequence[float | None]) -> list[float | None]:
    """Percent change relative to the first usable (positive) value: 0% at the left edge. Unit-free."""
    base = next((v for v in values if v is not None and v > 0), None)
    if base is None:
        return [None for _ in values]
    return [None if v is None else (v / base - 1.0) * 100.0 for v in values]


@dataclass(frozen=True)
class CompareSeries:
    dates: tuple[str, ...]
    a: tuple[float | None, ...]            # rebased %, active ticker
    b: tuple[float | None, ...]            # rebased %, benchmark
    a_label: str
    b_label: str
    label: str

    def __len__(self) -> int:
        return len(self.dates)

    @property
    def final(self) -> tuple[float | None, float | None]:
        return (next((v for v in reversed(self.a) if v is not None), None), next((v for v in reversed(self.b) if v is not None), None))


def build_compare(a: pd.DataFrame, b: pd.DataFrame, a_label: str, b_label: str, range_key: str = "1Y", *, weekly: bool = False,
                  max_candles: int = 100) -> CompareSeries:
    """Rebase the ticker and a benchmark to 0% at the first date BOTH have (inner join), then fit to the column budget."""
    if a is None or b is None or len(a) == 0 or len(b) == 0:
        return CompareSeries((), (), (), a_label, b_label, "no data")
    ca, cb = a["Close"].dropna(), b["Close"].dropna()
    idx = ca.index.intersection(cb.index)
    if len(idx) < 2:
        return CompareSeries((), (), (), a_label, b_label, "no overlapping dates")
    j = pd.DataFrame({"Close": ca.loc[idx], "Open": ca.loc[idx], "High": ca.loc[idx], "Low": ca.loc[idx], "B": cb.loc[idx]}).iloc[-RANGE_BARS.get(range_key, 252):]
    use_weekly = bool(weekly and range_key in WEEKLY_OK)
    if use_weekly:
        per = j.index.to_period("W-FRI")
        j = j.groupby(per).last().set_axis(pd.Series(j.index, index=j.index).groupby(per).last().values)
        j.index = pd.DatetimeIndex(j.index)
    if len(j) > max_candles:
        k = math.ceil(len(j) / max_candles)
        keys = (len(j) - 1 - np.arange(len(j))) // k
        dates = pd.Series(j.index, index=j.index).groupby(keys, sort=False).last()
        j = j.groupby(keys, sort=False).last().set_axis(dates.values)
        j.index = pd.DatetimeIndex(j.index)
        j = j.sort_index()
    return CompareSeries(tuple(i.date().isoformat() for i in j.index), tuple(rebase([float(x) for x in j["Close"]])),
                         tuple(rebase([float(x) for x in j["B"]])), a_label, b_label, "weekly bars" if use_weekly else "daily bars")


# ------------------------------------------------------------------------------------------------ readouts
def fmt_vol(v: float | None) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    for lim, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= lim:
            return f"{v / lim:.2f}{suf}"
    return f"{v:,.0f}"


def fmt_px(v: float | None, dp: int = 2) -> str:
    return "—" if v is None else f"{v:,.{dp}f}"


def period_pct(candles: Sequence[Candle], i: int) -> float | None:
    """Change from the first candle's open to candle ``i``'s close (the 'Period %' in the crosshair strip)."""
    if not candles or not (0 <= i < len(candles)) or not candles[0].open:
        return None
    return (candles[i].close / candles[0].open - 1.0) * 100.0


def crosshair_text(s: ChartSeries, i: int | None, *, dp: int = 2) -> str:
    """``Date | O / H / L / C | Period % | Vol`` - the fixed readout above the chart. Missing fields show ``—``."""
    if not s.candles:
        return "—  no data"
    i = len(s.candles) - 1 if i is None else max(0, min(i, len(s.candles) - 1))
    c = s.candles[i]
    d = c.end if c.n <= 1 or c.start == c.end else f"{c.start[5:]}→{c.end}"
    p = period_pct(s.candles, i)
    return (f"{d}  |  O {fmt_px(c.open, dp)} / H {fmt_px(c.high, dp)} / L {fmt_px(c.low, dp)} / C {fmt_px(c.close, dp)}"
            f"  |  {'—' if p is None else f'{p:+.1f}%'}  |  Vol {fmt_vol(c.volume)}")


def compare_text(cs: CompareSeries, i: int | None) -> str:
    if not cs.dates:
        return f"—  {cs.label}"
    i = len(cs.dates) - 1 if i is None else max(0, min(i, len(cs.dates) - 1))
    f = lambda v: "—" if v is None else f"{v:+.1f}%"
    gap = None if cs.a[i] is None or cs.b[i] is None else cs.a[i] - cs.b[i]
    return f"{cs.dates[i]}  |  {cs.a_label} {f(cs.a[i])}  |  {cs.b_label} {f(cs.b[i])}  |  vs benchmark {'—' if gap is None else f'{gap:+.1f}pp'}"


# ------------------------------------------------------------------------------------------------ geometry
Y_AXIS_W = 10


def layout(width: int, n: int) -> tuple[int, int]:
    """(plot_width, step): columns per candle (1..4) so that ``n`` candles use the plot width without overflowing."""
    pw = max(1, width - Y_AXIS_W - 1)
    return pw, max(1, min(4, pw // max(1, n)))


def index_from_x(x: int, width: int, n: int) -> int | None:
    """Terminal column inside the chart widget -> candle index (None over the axis or past the last candle)."""
    pw, step = layout(width, n)
    j = x - Y_AXIS_W
    if j < 0 or n == 0:
        return None
    i = j // step
    return i if i < n else None


def scrub(i: int | None, delta: int, n: int) -> int:
    """Keyboard scrubbing: from the last candle when unset; clamped to the data."""
    if n <= 0:
        return 0
    return max(0, min(n - 1, (n - 1 if i is None else i) + delta))


# ------------------------------------------------------------------------------------------------ renderer
Cell = list  # [char, style]


def _grid(h: int, w: int) -> list[list[Cell]]:
    return [[[" ", ""] for _ in range(w)] for _ in range(h)]


def _put(g, r: int, c: int, ch: str, style: str, *, only_empty: bool = False) -> None:
    if 0 <= r < len(g) and 0 <= c < len(g[0]) and (not only_empty or g[r][c][0] == " "):
        g[r][c] = [ch, style]


def _poly(g, pts: Sequence[tuple[int, int] | None], step: int, style: str, *, only_empty: bool) -> None:
    """Draw a polyline through (col, row) points with box-drawing corners; ``None`` breaks the line."""
    for a, b in zip(pts, pts[1:]):
        if a is None or b is None:
            continue
        (xa, y0), (xb, y1) = a, b
        for x in range(xa, xb - 1):
            _put(g, y0, x, "─", style, only_empty=only_empty)
        x = xb - 1
        if y0 == y1:
            _put(g, y0, x, "─", style, only_empty=only_empty)
        else:
            up = y1 < y0
            _put(g, y0, x, "╯" if up else "╮", style, only_empty=only_empty)
            _put(g, y1, x, "╭" if up else "╰", style, only_empty=only_empty)
            for y in range(min(y0, y1) + 1, max(y0, y1)):
                _put(g, y, x, "│", style, only_empty=only_empty)
    last = next((p for p in reversed(pts) if p is not None), None)
    if last is not None and (len(pts) == 1 or pts[-1] is not None):
        _put(g, last[1], last[0], "─", style, only_empty=only_empty)


def _to_text(row: list[Cell]) -> Text:
    t = Text(no_wrap=True, overflow="crop")
    run, style = "", None
    for ch, st in row:
        if st != style and run:
            t.append(run, style=style or None)
            run = ""
        run, style = run + ch, st
    if run:
        t.append(run, style=style or None)
    return t


def _scale(lo: float, hi: float, rows: int):
    if hi - lo < 1e-12:
        pad = abs(hi) * 0.01 or 0.5
        lo, hi = lo - pad, hi + pad
    sub = rows * 2
    return lo, hi, (lambda v: max(0, min(sub - 1, int(round((hi - v) / (hi - lo) * (sub - 1))))))


def _xlabels(g, row: int, dates: Sequence[str], width: int, step: int, style: str, long_range: bool) -> None:
    n = len(dates)
    if n == 0:
        return
    fmt = (lambda d: f"{d[:7]}") if long_range else (lambda d: d[5:])
    L = len(fmt(dates[0]))
    m = max(2, min(6, (width - Y_AXIS_W) // (L + 4)))
    last_end = -1
    for k in range(m):
        i = round(k * (n - 1) / (m - 1)) if m > 1 else 0
        lab, c0 = fmt(dates[i]), Y_AXIS_W + i * step
        c0 = max(Y_AXIS_W, min(c0, width - len(lab)))
        if c0 <= last_end:
            continue
        for j, ch in enumerate(lab):
            _put(g, row, c0 + j, ch, style)
        last_end = c0 + len(lab) + 1


def _tint(g, c0: int, c1: int, bg: str, rows: range) -> None:
    for r in rows:
        for c in range(c0, min(c1, len(g[0]))):
            ch, st = g[r][c]
            if " on " not in f" {st} ":
                g[r][c] = [ch, (st + " " if st else "") + f"on {bg}"]


def render_chart(s: ChartSeries, *, width: int, height: int, mode: str = "candle", overlays: frozenset[str] | set[str] = frozenset(),
                 refs: Mapping[str, float | None] | None = None, cursor: int | None = None, palette: Palette = PALETTE,
                 dp: int = 2) -> list[Text]:
    """Render the main price panel (+ optional volume, axis and legend) as ``height`` rows of ``width`` columns."""
    n = len(s.candles)
    if n == 0 or width < Y_AXIS_W + 8 or height < 7:
        msg = "no price history available" if n == 0 else "chart area too small (widen/heighten the terminal)"
        return [Text(msg if r == 0 else "", style=palette.axis) for r in range(max(1, height))]
    refs = {k: v for k, v in (refs or {}).items() if v is not None}
    show_vol = "volume" in overlays and any(c.volume is not None for c in s.candles) and height >= 12
    vh = 3 if show_vol else 0
    ph = height - 2 - vh                                            # plot rows (axis row + legend row are reserved)
    pw, step = layout(width, n)
    g = _grid(height, width)

    # ---- price range: candles (+ plotted overlays); a reference line only joins the scale if it is near the data
    vals = [c.low for c in s.candles] + [c.high for c in s.candles] if mode == "candle" else [c.close for c in s.candles]
    if "sma50" in overlays: vals += [v for v in s.sma50 if v is not None]
    if "sma200" in overlays: vals += [v for v in s.sma200 if v is not None]
    if "ema20" in overlays: vals += [v for v in s.ema20 if v is not None]
    if "bb" in overlays: vals += [v for v in s.bb_up + s.bb_lo if v is not None]
    lo, hi = min(vals), max(vals)
    span = max(hi - lo, abs(hi) * 0.01, 1e-9)
    ref_keys = {"avg_cost": "avg_cost", "avg5y": "avg5y", "target": "target"}
    off_scale: set[str] = set()
    for key in ref_keys:
        v = refs.get(key)
        if key in overlays and v is not None:
            if lo - 0.5 * span <= v <= hi + 0.5 * span:
                lo, hi = min(lo, v), max(hi, v)
            else:
                off_scale.add(key)
    lo, hi, sr = _scale(lo, hi, ph)
    X = lambda i: Y_AXIS_W + i * step
    row_of = lambda v: sr(v) // 2

    # ---- main series
    if mode == "candle":
        for i, c in enumerate(s.candles):
            st = palette.up if c.close >= c.open else palette.down
            top, bot = sorted((sr(c.open), sr(c.close)))
            wt, wb = sr(c.high), sr(c.low)
            for r in range(ph):
                up_in, lo_in = top <= 2 * r <= bot, top <= 2 * r + 1 <= bot
                if up_in and lo_in: ch = "█"
                elif up_in: ch = "▀"
                elif lo_in: ch = "▄"
                elif wt <= 2 * r + 1 and 2 * r <= wb: ch = "│"
                else: continue
                _put(g, r, X(i), ch, st)
    else:
        if mode == "area":
            for i, c in enumerate(s.candles):
                k = sr(c.close)
                r0, half = k // 2, k % 2
                for dx in range(step):
                    _put(g, r0, X(i) + dx, "▄" if half else "█", palette.line)       # the edge glyph is bright, the fill dim
                    for r in range(r0 + 1, ph):
                        _put(g, r, X(i) + dx, "█", palette.area)
        else:
            # one point per candle at its left column; each segment spans ``step`` columns
            _poly(g, [(X(i), row_of(c.close)) for i, c in enumerate(s.candles)], step, palette.line, only_empty=False)

    # ---- overlays (never overwrite a candle body)
    def line(series, style):
        _poly(g, [None if v is None else (X(i), row_of(v)) for i, v in enumerate(series)], step, style, only_empty=True)
    if "bb" in overlays:
        line(s.bb_up, palette.bb), line(s.bb_lo, palette.bb)
    if "sma200" in overlays: line(s.sma200, palette.sma200)
    if "sma50" in overlays: line(s.sma50, palette.sma50)
    if "ema20" in overlays: line(s.ema20, palette.ema20)
    ref_style = {"avg_cost": palette.ref_cost, "avg5y": palette.ref_avg, "target": palette.ref_target}
    for key, st in ref_style.items():
        v = refs.get(key)
        if key in overlays and v is not None and key not in off_scale:
            for c in range(Y_AXIS_W, Y_AXIS_W + pw):
                _put(g, row_of(v), c, "┄", st, only_empty=True)

    # ---- volume histogram (eighth blocks, newest at the right, scaled to the window's maximum)
    if show_vol:
        mx = max(c.volume for c in s.candles if c.volume is not None) or 1.0
        for i, c in enumerate(s.candles):
            if c.volume is None:
                continue
            eighths = int(round(c.volume / mx * vh * 8))
            st = palette.vol_up if c.close >= c.open else palette.vol_down
            for k in range(vh):
                r = ph + vh - 1 - k
                part = max(0, min(8, eighths - 8 * k))
                if part:
                    for dx in range(step):
                        _put(g, r, X(i) + dx, "█" if part == 8 else "▁▂▃▄▅▆▇"[part - 1], st)

    # ---- y axis
    for r in range(ph):
        _put(g, r, Y_AXIS_W - 1, "┤" if r in (0, ph // 2, ph - 1) else "│", palette.axis)
    for r, v in ((0, hi), (ph // 2, (hi + lo) / 2), (ph - 1, lo)):
        lab = f"{v:,.{dp}f}"[-(Y_AXIS_W - 2):].rjust(Y_AXIS_W - 2)
        for j, ch in enumerate(lab):
            _put(g, r, j, ch, palette.text)
    if show_vol:
        for j, ch in enumerate("Vol"):
            _put(g, ph, j, ch, palette.axis)

    # ---- cursor tint, x axis, legend
    if cursor is not None and 0 <= cursor < n:
        _tint(g, X(cursor), X(cursor) + step, palette.cursor_bg, range(ph + vh))
    _xlabels(g, ph + vh, [c.end for c in s.candles], width, step, palette.axis, s.range_key in ("1Y", "5Y") or s.weekly)
    lg, pos = height - 1, 0
    legend: list[tuple[str, str]] = []
    if "sma50" in overlays: legend.append(("─ SMA50", palette.sma50))
    if "sma200" in overlays: legend.append(("─ SMA200", palette.sma200))
    if "ema20" in overlays: legend.append(("─ EMA20", palette.ema20))
    if "bb" in overlays: legend.append(("─ BB(20,2)", palette.bb))
    for key, nm in (("avg_cost", "avg cost"), ("avg5y", "5Y avg"), ("target", "target")):
        if key in overlays:
            v = refs.get(key)
            legend.append((f"┄ {nm} {fmt_px(v, dp)}" + (" (off-scale)" if key in off_scale else "") if v is not None else f"┄ {nm} —", ref_style[key]))
    legend.append((f"[{mode} · {s.label}]", palette.axis))
    for text, st in legend:
        if pos + len(text) >= width:
            break
        for j, ch in enumerate(text):
            _put(g, lg, pos + j, ch, st)
        pos += len(text) + 2
    return [_to_text(r) for r in g]


def render_compare(cs: CompareSeries, *, width: int, height: int, cursor: int | None = None, palette: Palette = PALETTE) -> list[Text]:
    """Normalised (%) mode: ticker and benchmark rebased to 0% at the left edge, plus a dashed zero line."""
    n = len(cs)
    if n == 0 or width < Y_AXIS_W + 8 or height < 7:
        return [Text(cs.label if r == 0 else "", style=palette.axis) for r in range(max(1, height))]
    ph = height - 2
    pw, step = layout(width, n)
    g = _grid(height, width)
    vals = [v for v in (*cs.a, *cs.b, 0.0) if v is not None]
    lo, hi, sr = _scale(min(vals), max(vals), ph)
    X = lambda i: Y_AXIS_W + i * step
    row_of = lambda v: sr(v) // 2
    for c in range(Y_AXIS_W, Y_AXIS_W + pw):
        _put(g, row_of(0.0), c, "┄", palette.zero)
    for series, st in ((cs.b, palette.bench), (cs.a, palette.line)):
        _poly(g, [None if v is None else (X(i), row_of(v)) for i, v in enumerate(series)], step, st, only_empty=False)
    for r in range(ph):
        _put(g, r, Y_AXIS_W - 1, "┤" if r in (0, ph // 2, ph - 1) else "│", palette.axis)
    for r, v in ((0, hi), (ph // 2, (hi + lo) / 2), (ph - 1, lo)):
        lab = f"{v:+.1f}%".rjust(Y_AXIS_W - 2)
        for j, ch in enumerate(lab):
            _put(g, r, j, ch, palette.text)
    if cursor is not None and 0 <= cursor < n:
        _tint(g, X(cursor), X(cursor) + step, palette.cursor_bg, range(ph))
    _xlabels(g, ph, list(cs.dates), width, step, palette.axis, True)
    fa, fb = cs.final
    pos = 0
    for text, st in ((f"─ {cs.a_label} {'—' if fa is None else f'{fa:+.1f}%'}", palette.line),
                     (f"─ {cs.b_label} {'—' if fb is None else f'{fb:+.1f}%'}", palette.bench), (f"[% since left edge · {cs.label}]", palette.axis)):
        if pos + len(text) >= width:
            break
        for j, ch in enumerate(text):
            _put(g, height - 1, pos + j, ch, st)
        pos += len(text) + 2
    return [_to_text(r) for r in g]


# ------------------------------------------------------------------------------------------------ reference lines + defaults
def reference_lines(df: pd.DataFrame | None, *, avg_cost_gbp: float | None, currency: str | None, fx_rate: float | None,
                    target_mean: float | None) -> dict[str, float | None]:
    """The three horizontal lines, all in the chart's NATIVE major units (None = unknown, never 0):

    * ``avg_cost``  your average cost; stored in GBP, so a USD-quoted holding is shown at cost x today's GBP/USD - an
      approximation (your true cost used the purchase-date rate), which the legend marks with a leading ``≈``;
    * ``avg5y``     the 5-year average close (handbook R-VAL-02: the price-vs-5y-average proxy);
    * ``target``    the mean analyst price target (handbook R-UPS-01), already unit-reconciled to the price.
    """
    avg5 = None
    if df is not None and len(df) and "Close" in df:
        c = df["Close"].dropna().iloc[-RANGE_BARS["5Y"]:]
        avg5 = float(c.mean()) if len(c) else None
    cost = None
    if avg_cost_gbp is not None and avg_cost_gbp > 0:
        if currency in (None, "GBP"):
            cost = float(avg_cost_gbp)
        elif fx_rate:
            cost = float(avg_cost_gbp) * float(fx_rate)                  # units of `currency` per 1 GBP
    return {"avg_cost": cost, "avg5y": avg5, "target": float(target_mean) if target_mean else None}


DEFAULT_OVERLAYS = {"beginner": frozenset(), "intermediate": frozenset({"sma200", "volume"}),
                    "advanced": frozenset({"sma50", "sma200", "volume"})}
