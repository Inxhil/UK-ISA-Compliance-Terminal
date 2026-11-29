"""How old is the hand-maintained fund data (sector look-through, USD exposure, TER)? Pure; no I/O.

Those numbers live in config.yaml and are only as good as the day they were last checked against the fund's factsheet.
Handbook rule R-DAT-01 (``freshness.max_age_days``) says how old is too old. A fund with such data but no
``factsheet_as_of`` date is reported as "no refresh date recorded" - never assumed fresh.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable

from engine.config import AppConfig


@dataclass(frozen=True)
class StaleFund:
    ticker: str
    as_of: str | None            # ISO date it was last refreshed, or None = no date recorded
    age_days: int | None

    def describe(self, limit: int) -> str:
        if self.age_days is None:
            return f"{self.ticker}: no refresh date recorded (add factsheet_as_of in config.yaml)"
        return f"{self.ticker}: last refreshed {self.as_of} ({self.age_days} days ago; limit {limit})"


def stale_funds(config: AppConfig, tickers: Iterable[str], today: date, max_age_days: int) -> list[StaleFund]:
    out: list[StaleFund] = []
    for t in dict.fromkeys(tickers):
        w = config.watch(t)
        if w is None or not w.is_fund:
            continue
        if not (w.look_through or w.usd_exposure_pct is not None or w.ter_pct is not None):
            continue                                              # nothing hand-maintained to go stale
        if not w.factsheet_as_of:
            out.append(StaleFund(t, None, None))
            continue
        age = (today - date.fromisoformat(w.factsheet_as_of)).days
        if age > max_age_days:                                    # strictly older than the limit
            out.append(StaleFund(t, w.factsheet_as_of, age))
    return sorted(out, key=lambda s: (-(s.age_days if s.age_days is not None else 10**9), s.ticker))
