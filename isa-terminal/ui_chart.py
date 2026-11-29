"""The tear-sheet chart widget: a crisp Unicode canvas with hover, keyboard scrubbing and a fixed crosshair readout.

All geometry and drawing live in :mod:`engine.charting` (pure, unit-tested); this file only wires mouse/keys/size to it.
The readout strip is a separate widget (``#xhair``) so a value never covers the chart.
"""
from __future__ import annotations

import time
from typing import Any

import pandas as pd
from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.message import Message
from textual.widget import Widget

from engine import charting as C

SHIMMER = "░▒▓█▓▒░"


def skeleton_rows(width: int, height: int, phase: int = 0, style: str = "#3A4252") -> list[Text]:
    """A moving shimmer of block characters, shown while data is being fetched (pure; the widget animates ``phase``)."""
    rows = []
    for r in range(max(1, height)):
        if r in (0, height - 1):
            rows.append(Text("", style=style))
            continue
        bar = max(4, int(width * (0.55 + 0.3 * ((r * 7) % 5) / 5)))
        s = "".join(SHIMMER[(i + phase + r) % len(SHIMMER)] for i in range(bar))
        rows.append(Text(s[:width], style=style, no_wrap=True))
    return rows


class ChartCanvas(Widget, can_focus=True):
    DEFAULT_CSS = "ChartCanvas { height: 1fr; min-height: 9; }"
    BINDINGS = [Binding("left", "scrub(-1)", "◀ scrub", show=False), Binding("right", "scrub(1)", "scrub ▶", show=False),
                Binding("shift+left", "scrub(-5)", show=False), Binding("shift+right", "scrub(5)", show=False),
                Binding("home", "scrub_to('first')", show=False), Binding("end", "scrub_to('last')", show=False),
                Binding("escape", "scrub_to('none')", show=False)]

    class Moved(Message):
        """The crosshair moved (``index`` None = back to the newest candle)."""
        def __init__(self, index: int | None) -> None:
            super().__init__()
            self.index = index

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.df: pd.DataFrame | None = None
        self.bench: pd.DataFrame | None = None
        self.ticker = ""
        self.bench_label = ""
        self.range_key = "1Y"
        self.mode = "candle"
        self.weekly = False
        self.normalised = False
        self.overlays: set[str] = set()
        self.refs: dict[str, float | None] = {}
        self.cursor: int | None = None
        self.shimmering = False                 # NOT `loading`: Textual's Widget.loading is a built-in overlay reactive
        self.empty_message = "no price history available"
        self._phase = 0
        self._timer = None
        self._memo: tuple | None = None

    # ---------------------------------------------------------------- data in
    def set_data(self, df: pd.DataFrame | None, ticker: str, *, bench: pd.DataFrame | None = None, bench_label: str = "", message: str = "") -> None:
        self.df, self.bench, self.ticker, self.bench_label = df, bench, ticker, bench_label
        self.empty_message = message or f"{ticker}: no price history available"
        self.cursor = None
        self.stop_loading()
        self._memo = None
        self.refresh()
        self.post_message(self.Moved(None))

    def start_loading(self) -> None:
        self.shimmering = True
        if self._timer is None:
            self._timer = self.set_interval(0.12, self._tick)
        self.refresh()

    def stop_loading(self) -> None:
        self.shimmering = False
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _tick(self) -> None:
        self._phase += 1
        self.refresh()

    def configure(self, **kw: Any) -> None:
        """Change mode / range / weekly / normalised / overlays / refs and redraw."""
        for k, v in kw.items():
            setattr(self, k, v)
        self._memo = None
        self.cursor = None if "range_key" in kw or "weekly" in kw or "normalised" in kw else self.cursor
        self.refresh()
        self.post_message(self.Moved(self.cursor))

    # ---------------------------------------------------------------- derived series (memoised per size/params)
    def _plot_columns(self) -> int:
        return max(8, (self.size.width - C.Y_AXIS_W - 1) // 2)

    def series(self) -> C.ChartSeries | None:
        if self.df is None:
            return None
        key = (self.size.width, self.range_key, self.weekly, id(self.df))
        if self._memo and self._memo[0] == key:
            return self._memo[1]
        s = C.build_series(self.df, self.range_key, weekly=self.weekly, max_candles=self._plot_columns())
        self._memo = (key, s)
        return s

    def compare(self) -> C.CompareSeries | None:
        if self.df is None or self.bench is None:
            return None
        return C.build_compare(self.df, self.bench, self.ticker, self.bench_label, self.range_key, weekly=self.weekly, max_candles=self._plot_columns())

    def count(self) -> int:
        s = self.compare() if self.normalised else self.series()
        return 0 if s is None else len(s)

    # ---------------------------------------------------------------- drawing
    def render(self):
        w, h = self.size.width, self.size.height
        if w <= 0 or h <= 0:
            return Text("")
        if self.shimmering:
            rows = skeleton_rows(w, h, self._phase)
        elif self.normalised:
            cs = self.compare()
            rows = C.render_compare(cs, width=w, height=h, cursor=self.cursor) if cs is not None else [Text("benchmark history unavailable", style=C.PALETTE.axis)]
        else:
            s = self.series()
            rows = ([Text(self.empty_message, style=C.PALETTE.axis)] if s is None or not len(s) else
                    C.render_chart(s, width=w, height=h, mode=self.mode, overlays=frozenset(self.overlays), refs=self.refs, cursor=self.cursor))
        return Text("\n").join(rows)

    # ---------------------------------------------------------------- mouse + keys
    def on_mouse_move(self, event: events.MouseMove) -> None:
        n = self.count()
        i = C.index_from_x(event.x, self.size.width, n) if n else None
        if i is not None and event.y >= self.size.height - 1:        # the legend row is not a data row
            i = None
        if i != self.cursor and i is not None:
            self.cursor = i
            self.refresh()
            self.post_message(self.Moved(i))

    def on_leave(self, _event: events.Leave) -> None:
        if self.cursor is not None and not self.has_focus:
            self.cursor = None
            self.refresh()
            self.post_message(self.Moved(None))

    def action_scrub(self, delta: int) -> None:
        n = self.count()
        if n:
            self.cursor = C.scrub(self.cursor, delta, n)
            self.refresh()
            self.post_message(self.Moved(self.cursor))

    def action_scrub_to(self, where: str) -> None:
        n = self.count()
        self.cursor = None if where == "none" or not n else (0 if where == "first" else n - 1)
        self.refresh()
        self.post_message(self.Moved(self.cursor))

    def readout(self) -> str:
        """The fixed strip text for the current cursor (also used by the app to refresh ``#xhair``)."""
        if self.normalised:
            cs = self.compare()
            return C.compare_text(cs, self.cursor) if cs is not None else "—  benchmark history unavailable"
        s = self.series()
        return C.crosshair_text(s, self.cursor) if s is not None else "—  no data"
