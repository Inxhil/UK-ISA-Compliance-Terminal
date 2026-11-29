"""Per-provider circuit breakers: stop hammering a feed that is rate-limiting or failing, and say so.

* HTTP 429 (or an equivalent "too many requests") opens that provider's breaker for **5 minutes** immediately - one strike.
* Repeated plain errors (network / 5xx) open it for 2 minutes after ``threshold`` consecutive failures.
* While open, ``allow()`` is False so callers fail fast to another provider or the cache instead of waiting or looping.
* After the cooldown one probe is allowed; if it fails the breaker re-opens at once.
* State is persisted (atomic JSON) so quitting and restarting the app does not immediately re-hammer a rate-limited API.

Pure + injectable clock, so every transition is unit-tested without sleeping. Nothing here touches the network.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

RATE_LIMIT_COOLDOWN_S = 300.0       # HTTP 429: back off 5 minutes
ERROR_COOLDOWN_S = 120.0            # repeated errors: 2 minutes
ERROR_THRESHOLD = 3
_UNGUARDED = frozenset({"gilt"})    # Bank of England, not the yfinance service the guard protects


def is_rate_limited(exc: BaseException) -> bool:
    """True for yfinance's rate-limit error, an HTTP 429, or a 'too many requests' / 'rate limit' message."""
    text = f"{type(exc).__name__} {exc}".lower()
    return "ratelimit" in text.replace(" ", "").replace("_", "") or "429" in text or "too many requests" in text or "rate limit" in text


@dataclass(frozen=True)
class BreakerInfo:
    name: str
    state: str                  # CLOSED | OPEN
    seconds_left: float
    reason: str | None          # "429" | "errors" | None

    @property
    def clock(self) -> str:
        s = int(round(self.seconds_left))
        return f"{s // 60}:{s % 60:02d}"


class ProviderBreaker:
    def __init__(self, name: str, board: "BreakerBoard | None" = None, *, clock: Callable[[], float] = time.time,
                 threshold: int = ERROR_THRESHOLD, cooldown: float = ERROR_COOLDOWN_S, rate_limit_cooldown: float = RATE_LIMIT_COOLDOWN_S):
        self.name, self._board, self._clock = name, board, clock
        self.threshold, self.cooldown, self.rate_limit_cooldown = threshold, cooldown, rate_limit_cooldown
        self._fails = 0
        self._until = 0.0
        self._reason: str | None = None
        self._lock = threading.RLock()

    # -- state ----------------------------------------------------------------------------------
    def seconds_left(self) -> float:
        return max(0.0, self._until - self._clock())

    @property
    def is_open(self) -> bool:
        return self.seconds_left() > 0

    def allow(self) -> bool:
        return not self.is_open

    def info(self) -> BreakerInfo:
        left = self.seconds_left()
        return BreakerInfo(self.name, "OPEN" if left > 0 else "CLOSED", left, self._reason if left > 0 else None)

    # -- events ---------------------------------------------------------------------------------
    def record_success(self) -> None:
        with self._lock:
            changed = self._fails or self._until
            self._fails, self._until, self._reason = 0, 0.0, None
        if changed:
            self._save()

    def record_failure(self) -> None:
        """A plain error. After the cooldown elapses a single further failure re-opens (half-open probe failed)."""
        with self._lock:
            if self._until and self._clock() >= self._until:        # was open, cooldown over, the probe just failed
                self._fails = self.threshold - 1
            self._fails += 1
            if self._fails >= self.threshold:
                self._open(self.cooldown, "errors")
        self._save()

    def trip_rate_limit(self, retry_after: float | None = None) -> None:
        """HTTP 429: open immediately for at least the 5-minute cooldown (longer if the server asked for longer)."""
        with self._lock:
            self._open(max(self.rate_limit_cooldown, float(retry_after or 0.0)), "429")
        self._save()

    def _open(self, seconds: float, reason: str) -> None:
        self._until = self._clock() + seconds
        self._reason = reason
        self._fails = 0

    # -- persistence ----------------------------------------------------------------------------
    def _restore(self, until: float, reason: str | None) -> None:
        if until > self._clock():
            self._until, self._reason = until, reason

    def _save(self) -> None:
        if self._board is not None:
            self._board.save()


class BreakerBoard:
    """All providers' breakers, optionally persisted to ``path`` so a restart honours an active cooldown."""

    def __init__(self, path: str | Path | None = None, *, clock: Callable[[], float] = time.time):
        self.path = Path(path) if path else None
        self._clock = clock
        self._by: dict[str, ProviderBreaker] = {}
        self._lock = threading.RLock()
        self._saved: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, name: str, **kw) -> ProviderBreaker:
        with self._lock:
            b = self._by.get(name)
            if b is None:
                b = self._by[name] = ProviderBreaker(name, self, clock=self._clock, **kw)
                s = self._saved.get(name) or {}
                try:
                    b._restore(float(s.get("open_until", 0)), s.get("reason"))
                except (TypeError, ValueError):
                    pass
            return b

    def snapshot(self) -> list[BreakerInfo]:
        with self._lock:
            return [b.info() for b in self._by.values()]

    def open_breakers(self) -> list[BreakerInfo]:
        return [i for i in self.snapshot() if i.state == "OPEN"]

    def save(self) -> None:
        if self.path is None:
            return
        with self._lock:
            data = {n: {"open_until": b._until, "reason": b._reason} for n, b in self._by.items() if b._until > self._clock()}
            self._saved = data
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
                os.replace(tmp, self.path)
            except OSError:
                pass


class GuardedProvider:
    """Wrap a provider object (e.g. the yfinance one) so every call honours and feeds its breaker.

    Calls fail fast with ``DataUnavailable`` while the breaker is open; a rate-limit-looking error opens it for 5 minutes;
    other exceptions count toward the error threshold; a successful call closes it. Attribute access that is not callable
    (``name``, ``used`` ...) passes straight through.
    """

    def __init__(self, inner: Any, breaker: ProviderBreaker, unavailable: type[Exception]):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_breaker", breaker)
        object.__setattr__(self, "_unavail", unavailable)

    def __getattr__(self, item: str):
        attr = getattr(self._inner, item)
        if not callable(attr) or item.startswith("_") or item in _UNGUARDED:
            return attr
        br, unavailable = self._breaker, self._unavail

        def call(*a, **kw):
            if not br.allow():
                raise unavailable(f"{br.name} cooling down ({br.seconds_left():.0f}s left)")
            try:
                out = attr(*a, **kw)
            except unavailable as exc:
                if is_rate_limited(exc):
                    br.trip_rate_limit()
                raise
            except Exception as exc:                                  # noqa: BLE001 - re-raised unchanged
                br.trip_rate_limit() if is_rate_limited(exc) else br.record_failure()
                raise
            br.record_success()
            return out
        return call
