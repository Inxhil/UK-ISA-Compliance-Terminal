"""SQLite store for daily OHLCV bars (stdlib only, no server).

Why: v0.2 cached every history as one JSON blob, so a 5-year, 20-ticker cache was re-parsed from text on each read and kept
whole frames alive. Here bars live on disk as rows and a chart reads one ticker's rows on demand, which keeps RAM flat. It
also enables a cheap **top-up**: fetch the last month, verify it overlaps what is stored, and append - a full refetch only when
the overlap check fails (split / vendor restatement) or at least weekly.

Rules this module keeps (CLAUDE.md §2, §3):
* prices are stored **raw, in the vendor's own currency code** (``GBp``, ``GBX``, ``USD`` ...); only ``currency.py`` converts;
* an unknown volume or dividend is ``NULL`` and comes back as ``NaN`` - never ``0``; a column with no known values is omitted;
* a different provider or currency than the stored series is never merged into it (no mixing vendors' bars);
* a corrupt database file is moved aside and rebuilt, and every read failure degrades to "not cached" - it never crashes the UI.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS series(
    ticker TEXT NOT NULL, interval TEXT NOT NULL, provider TEXT, currency TEXT, itype TEXT,
    fetched_at REAL NOT NULL, full_at REAL NOT NULL, PRIMARY KEY(ticker, interval));
CREATE TABLE IF NOT EXISTS bars(
    ticker TEXT NOT NULL, interval TEXT NOT NULL, d TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL, div REAL, PRIMARY KEY(ticker, interval, d)) WITHOUT ROWID;
"""
_COLS = ("Open", "High", "Low", "Close", "Volume", "Dividends")
TOPUP_MAX_FULL_AGE_S = 7 * 86400          # a full refetch at least weekly (catches splits and restated history)
TOPUP_MIN_STORED = 250                    # below this, just refetch everything


def _val(x) -> float | None:
    return None if x is None or pd.isna(x) else float(x)


class BarStore:
    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    # -- plumbing --------------------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10.0)
        try:
            con.execute("PRAGMA synchronous=NORMAL")
        except BaseException:                                      # e.g. "file is not a database": never leak the handle
            con.close()                                            # (Windows cannot move aside a file that is still open)
            raise
        return con

    def _init(self) -> None:
        try:
            with closing(self._connect()) as con:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(_SCHEMA)
                con.commit()
        except sqlite3.DatabaseError as exc:                       # corrupt / not a database: keep it for inspection, rebuild
            log.warning("bar store unreadable (%s); rebuilding", type(exc).__name__)
            aside = self.path.with_name(f"{self.path.name}.corrupt-{int(self._clock())}")
            try:
                self.path.replace(aside)
                for ext in ("-wal", "-shm"):
                    Path(str(self.path) + ext).unlink(missing_ok=True)
            except OSError:
                self.path.unlink(missing_ok=True)
            with closing(self._connect()) as con:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(_SCHEMA)
                con.commit()

    # -- writes ----------------------------------------------------------------------------------
    def put(self, ticker: str, df: pd.DataFrame, *, full: bool, interval: str = "1d") -> bool:
        """Store ``df`` (raw vendor units; ``df.attrs`` carries provider/currency/type). ``full=True`` replaces the series."""
        if df is None or len(df) == 0:
            return False
        now = self._clock()
        attrs = df.attrs or {}
        rows = []
        cols = {c: df[c] if c in df.columns else None for c in _COLS}
        for i, d in enumerate(df.index):
            rows.append((ticker, interval, pd.Timestamp(d).date().isoformat(),
                         *(None if cols[c] is None else _val(cols[c].iloc[i]) for c in _COLS)))
        try:
            with self._lock, closing(self._connect()) as con:
                with con:                                           # one transaction
                    if full:
                        con.execute("DELETE FROM bars WHERE ticker=? AND interval=?", (ticker, interval))
                    con.executemany("INSERT OR REPLACE INTO bars(ticker,interval,d,o,h,l,c,v,div) VALUES(?,?,?,?,?,?,?,?,?)", rows)
                    prev = con.execute("SELECT full_at FROM series WHERE ticker=? AND interval=?", (ticker, interval)).fetchone()
                    con.execute("INSERT OR REPLACE INTO series(ticker,interval,provider,currency,itype,fetched_at,full_at) VALUES(?,?,?,?,?,?,?)",
                                (ticker, interval, attrs.get("provider"), attrs.get("currency"), attrs.get("type"), now,
                                 now if (full or prev is None) else prev[0]))
            return True
        except sqlite3.Error as exc:
            log.warning("bar store write failed for %s: %s", ticker, type(exc).__name__)
            return False

    def drop(self, ticker: str, interval: str = "1d") -> None:
        try:
            with self._lock, closing(self._connect()) as con, con:
                con.execute("DELETE FROM bars WHERE ticker=? AND interval=?", (ticker, interval))
                con.execute("DELETE FROM series WHERE ticker=? AND interval=?", (ticker, interval))
        except sqlite3.Error:
            pass

    # -- reads -----------------------------------------------------------------------------------
    def get(self, ticker: str, interval: str = "1d") -> pd.DataFrame | None:
        """The stored series as an ascending-date frame (``attrs``: provider/currency/type), or ``None`` if not cached."""
        try:
            with self._lock, closing(self._connect()) as con:
                meta = con.execute("SELECT provider,currency,itype FROM series WHERE ticker=? AND interval=?", (ticker, interval)).fetchone()
                rows = con.execute("SELECT d,o,h,l,c,v,div FROM bars WHERE ticker=? AND interval=? ORDER BY d", (ticker, interval)).fetchall()
        except sqlite3.Error as exc:
            log.warning("bar store read failed for %s: %s", ticker, type(exc).__name__)
            return None
        if meta is None or not rows:
            return None
        arr = np.array([[np.nan if x is None else x for x in r[1:]] for r in rows], dtype=float)
        df = pd.DataFrame(arr, columns=list(_COLS), index=pd.DatetimeIndex([r[0] for r in rows]))
        if df["Dividends"].isna().all():
            df = df.drop(columns="Dividends")                       # unknown, not zero: downstream treats "no column" as unknown
        df.attrs.update({k: v for k, v in zip(("provider", "currency", "type"), meta) if v is not None})
        return df

    def _meta_time(self, col: str, ticker: str, interval: str) -> float | None:
        try:
            with self._lock, closing(self._connect()) as con:
                r = con.execute(f"SELECT {col} FROM series WHERE ticker=? AND interval=?", (ticker, interval)).fetchone()
            return None if r is None else float(r[0])
        except sqlite3.Error:
            return None

    def age_s(self, ticker: str, interval: str = "1d") -> float | None:
        """Seconds since this series was last refreshed (None if not cached)."""
        t = self._meta_time("fetched_at", ticker, interval)
        return None if t is None else max(0.0, self._clock() - t)

    def full_age_s(self, ticker: str, interval: str = "1d") -> float | None:
        t = self._meta_time("full_at", ticker, interval)
        return None if t is None else max(0.0, self._clock() - t)

    def stats(self) -> dict[str, int]:
        try:
            with self._lock, closing(self._connect()) as con:
                t = con.execute("SELECT COUNT(*) FROM series").fetchone()[0]
                b = con.execute("SELECT COUNT(*) FROM bars").fetchone()[0]
            return {"series": t, "bars": b, "bytes": self.path.stat().st_size if self.path.exists() else 0}
        except (sqlite3.Error, OSError):
            return {"series": 0, "bars": 0, "bytes": 0}

    def can_topup(self, ticker: str) -> bool:
        """True when a short fetch + overlap check may replace a full refetch."""
        stored = self.get(ticker)
        fa = self.full_age_s(ticker)
        return stored is not None and len(stored) >= TOPUP_MIN_STORED and fa is not None and fa < TOPUP_MAX_FULL_AGE_S


def merge_topup(stored: pd.DataFrame, new: pd.DataFrame, *, tol: float = 0.005, min_overlap: int = 3) -> pd.DataFrame | None:
    """Append ``new`` (a short recent fetch) to ``stored`` - only if it provably continues the same series.

    Returns ``None`` (=> do a full refetch) when the vendor or currency differs, when fewer than ``min_overlap`` dates overlap
    (a gap), or when any overlapping close differs from the stored one by more than ``tol`` (a split or restated history).
    """
    if stored is None or new is None or len(stored) == 0 or len(new) == 0:
        return None
    for k in ("provider", "currency"):
        if stored.attrs.get(k) != new.attrs.get(k):
            return None
    common = stored.index.intersection(new.index)
    if len(common) < min(min_overlap, len(new)):
        return None
    a, b = stored.loc[common, "Close"], new.loc[common, "Close"]
    if ((a - b).abs() / a.abs().replace(0, np.nan) > tol).any():
        return None
    out = pd.concat([stored.loc[stored.index.difference(new.index)], new]).sort_index()
    out.attrs.update(stored.attrs)
    return out
