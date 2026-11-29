"""Logic behind the setup wizard's portfolio builder (no prompts here, so it is unit-testable).

* **Ticker validation** against live data, with the corrections people need: ``VUAG`` -> ``VUAG.L``, ``brk.b`` -> ``BRK-B``,
  ``LON:BARC`` -> ``BARC.L``. The quote's own currency code is read case-sensitively (``GBp`` = pence, ``GBP`` = pounds) and the
  conversion is shown, so the user sees the pence/pounds scaling verified before anything is saved (CLAUDE.md §2).
* **Share count or £ value**: a £ value becomes estimated units at the live GBP price (and says so in the row's note).
* **Cost basis**: optional in an ISA/LISA (gains are tax-free), required in a GIA (Bed & ISA needs it); a cost ~100x / ~0.01x the
  live price is flagged as a probable pence/pounds mix-up.
* **Allocation**: a running ``Allocated: X% / 100%`` total, and the remainder offered to the cash reserve sleeve.

Network access goes only through the ``MarketIntel`` object passed in; nothing but ticker symbols (and search text) is sent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping, Sequence

from engine.config import WatchItem
from engine.literacy import unit_audit
from engine.providers import normalise_user_ticker

WRAPPER_KIND = {"ISA": "SS_ISA", "LISA": "LISA", "GIA": "GIA"}
KIND_WRAPPER = {"SS_ISA": "ISA", "CASH_ISA": "ISA", "IFISA": "ISA", "LISA": "LISA", "GIA": "GIA"}
_SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,19}$")
CASH = "CASH"


class BuilderError(ValueError):
    """Bad input to the builder (the interactive wizard re-asks; scripted use fails loudly)."""


# ------------------------------------------------------------------------------------------------ parsing helpers
def parse_wrapper(text: str | None, default: str | None = None) -> str:
    t = (text or "").strip().upper()
    if not t and default:
        return default
    t = {"1": "ISA", "2": "LISA", "3": "GIA", "S&S": "ISA", "SS_ISA": "ISA", "STOCKS": "ISA"}.get(t, t)
    if t not in WRAPPER_KIND:
        raise BuilderError("wrapper must be ISA, LISA or GIA (or 1 / 2 / 3)")
    return t


def parse_decimal(text: str | None, *, what: str = "number", positive: bool = True) -> Decimal | None:
    t = (text or "").strip().replace("£", "").replace(",", "").replace(" ", "")
    if not t:
        return None
    try:
        v = Decimal(t)
    except Exception:                                             # noqa: BLE001 - InvalidOperation and friends
        raise BuilderError(f"'{text}' is not a {what}") from None
    if not v.is_finite() or v < 0 or (positive and v == 0):
        raise BuilderError(f"{what} must be greater than zero" if positive else f"{what} can't be negative")
    return v


def units_from_value(value_gbp: Decimal, price_gbp: float | Decimal, *, whole_only: bool = False) -> tuple[Decimal, Decimal]:
    """Estimated units for a £ value at the live GBP price, and the £ left over (only non-zero for whole shares)."""
    px = Decimal(str(price_gbp))
    if px <= 0:
        raise BuilderError("no usable price to convert a £ value into shares")
    raw = value_gbp / px
    units = raw.quantize(Decimal("1"), ROUND_DOWN) if whole_only else raw.quantize(Decimal("0.000001"), ROUND_HALF_UP)
    return units, (value_gbp - units * px).quantize(Decimal("0.01"), ROUND_HALF_UP)


def cost_scale_warning(cost_gbp: Decimal, price_gbp: float | None) -> str | None:
    """A per-share cost wildly off the live price is nearly always pence typed as pounds (or pounds as pence)."""
    if not price_gbp or price_gbp <= 0:
        return None
    ratio = float(cost_gbp) / price_gbp
    if ratio >= 50:
        return (f"Your cost £{cost_gbp:,.2f} is about {ratio:.0f}x today's price £{price_gbp:,.2f}. Did you enter PENCE? "
                f"Enter the average price per share in POUNDS (e.g. 136.28, not 13628).")
    if ratio <= 0.02:
        return (f"Your cost £{cost_gbp:,.4f} is about 1/{1 / ratio:.0f} of today's price £{price_gbp:,.2f}. Did you enter POUNDS as pence? "
                f"Enter the average price per share in pounds.")
    return None


def account_id(broker: str, wrapper: str, existing: Iterable[str]) -> str:
    """HL_ISA, T212_ISA ... from a broker name (initials of the words, numbers kept whole); a numeric suffix keeps ids unique."""
    words = re.findall(r"[A-Za-z0-9]+", broker.upper())
    if len(words) == 1:
        stem = words[0][:4] if len(words[0]) > 5 else words[0]
    else:
        stem = "".join(w if w.isdigit() else w[0] for w in words)
    stem = stem or "ACC"
    base, n, taken = f"{stem}_{wrapper}", 1, set(existing)
    cand = base
    while cand in taken:
        n += 1
        cand = f"{base}{n}"
    return cand


# ------------------------------------------------------------------------------------------------ live ticker validation
@dataclass(frozen=True)
class TickerCheck:
    ok: bool
    ticker: str | None
    message: str
    name: str | None = None
    currency: str | None = None                  # major currency of the verified price (GBP / USD)
    raw_currency: str | None = None              # as the provider reported it (GBp / GBP / USD)
    price_gbp: float | None = None
    unit_line: str | None = None                 # the verified pence/pounds/FX conversion, shown before saving
    corrected_from: str | None = None            # what the user typed, if we changed it
    alternatives: tuple[str, ...] = ()           # other symbols that also resolve (e.g. BP vs BP.L), or search suggestions
    offline: bool = False
    item: Mapping[str, Any] = field(default_factory=dict)      # a ready config.yaml watchlist entry for an unknown ticker


def _quote(mi: Any, t: str) -> tuple[Any | None, bool]:
    """(quote or None, the feed raised). A raising feed means "cannot verify", which is different from "unknown symbol"."""
    try:
        q = mi.quotes([t]).get(t)
    except Exception:                                             # noqa: BLE001 - a feed problem is "can't verify", never a crash
        return None, True
    return (q if q is not None and getattr(q, "price_native", None) is not None else None), False


def validate_ticker(raw: str, mi: Any | None, watch: Mapping[str, WatchItem] | None = None) -> TickerCheck:
    """Resolve what the user typed to a symbol with a live price, or explain why not."""
    watch = watch or {}
    typed = (raw or "").strip()
    t0 = normalise_user_ticker(typed)
    if not t0 or t0 == CASH or not _SYMBOL.match(t0):
        return TickerCheck(False, None, f"'{typed}' is not a valid ticker symbol (letters, digits, '.' and '-')")
    cands = [t0]
    if not any(ch in t0 for ch in ".-=^"):
        cands.append(t0 + ".L")                                   # a bare symbol may be a London listing
    alias = next((k for k in watch if k.removesuffix(".L") == t0 and k != t0), None)     # offline hint from the user's own universe
    if mi is None:
        pick = t0 if t0 in watch or not alias else alias
        return TickerCheck(True, pick, "not verified (no data source): saved as typed", offline=True, corrected_from=typed if pick != typed else None)
    found: list[tuple[str, Any]] = []
    raised = False
    for c in cands:
        q, err = _quote(mi, c)
        raised = raised or err
        if q is not None:
            found.append((c, q))
    try:
        down = mi.status().label == "OFFLINE"
    except Exception:                                             # noqa: BLE001
        down = True
    offline = (down or raised) and not found
    if not found:
        if offline:
            pick = alias or t0
            hint = f" (matches {alias} in your watchlist)" if alias else ""
            return TickerCheck(True, pick, f"couldn't reach a data provider, so {pick} is not verified{hint}", offline=True,
                               corrected_from=typed if pick != typed else None)
        sugg: list[str] = []
        try:
            sugg = [s.get("symbol", "") for s in (mi.search(typed) or []) if s.get("symbol")][:4]
        except Exception:                                         # noqa: BLE001
            pass
        extra = f" Did you mean {', '.join(sugg)}?" if sugg else (f" Did you mean {alias}?" if alias else "")
        return TickerCheck(False, None, f"no data provider has a price for '{typed}'.{extra}", alternatives=tuple(sugg or ([alias] if alias else [])))
    sym, q = found[0]
    others = tuple(c for c, _ in found[1:])
    name = watch[sym].name if sym in watch else _name(mi, sym)
    item: Mapping[str, Any] = {}
    if sym not in watch:
        from engine.config_edit import suggest_watch_item
        info = _info(mi, sym)
        item = suggest_watch_item(sym, name=name, quote_type=info.get("quoteType"), sector=info.get("sector"), currency=q.currency)
    if q.price_gbp is None:                                       # price exists but cannot be expressed in GBP (unknown code / no FX)
        return TickerCheck(False, sym, f"{sym} has a price, but its currency ({q.raw_currency or '?'}) could not be converted to pounds safely "
                           f"({q.note or 'unrecognised code'}); the app refuses to guess.", name=name, raw_currency=q.raw_currency,
                           unit_line=unit_audit(q))
    corrected = typed if sym != typed else None
    msg = f"{sym} - {name or 'found'} - £{q.price_gbp:,.2f}" + (f" ({q.provider})" if q.provider else "")
    if sym != t0:
        msg = f"'{typed}' isn't a symbol on its own; {sym} (London) matches. " + msg
    if others:
        msg += f"   (also a listing: {', '.join(others)})"
    return TickerCheck(True, sym, msg, name, q.currency, q.raw_currency, q.price_gbp, unit_audit(q), corrected, others, False, item)


def _name(mi: Any, sym: str) -> str | None:
    try:
        for s in mi.search(sym) or []:
            if (s.get("symbol") or "").upper() == sym.upper():
                return s.get("description") or s.get("name")
    except Exception:                                             # noqa: BLE001
        pass
    return _info(mi, sym).get("longName") or _info(mi, sym).get("shortName")


def _info(mi: Any, sym: str) -> dict:
    try:
        return dict(mi.info(sym).value or {})
    except Exception:                                             # noqa: BLE001
        return {}


# ------------------------------------------------------------------------------------------------ holdings drafts
@dataclass
class HoldingDraft:
    account: str
    ticker: str
    quantity: Decimal
    cost_gbp: Decimal | None                      # per share, GBP; None = unknown (ISA/LISA only)
    note: str = ""
    value_gbp: float | None = None                # for weights (live price x quantity), None if unpriced


def merge_draft(drafts: list[HoldingDraft], new: HoldingDraft) -> None:
    """Same account + ticker entered twice: add the quantity and keep a weighted average cost (unknown if either is)."""
    for d in drafts:
        if d.account == new.account and d.ticker == new.ticker:
            total = d.quantity + new.quantity
            d.cost_gbp = None if (d.cost_gbp is None or new.cost_gbp is None) else (d.quantity * d.cost_gbp + new.quantity * new.cost_gbp) / total
            d.quantity = total
            d.note = "; ".join(x for x in (d.note, new.note) if x)
            d.value_gbp = None if (d.value_gbp is None or new.value_gbp is None) else d.value_gbp + new.value_gbp
            return
    drafts.append(new)


def _fmt(x: Decimal | None, dp: int = 6) -> str:
    if x is None:
        return ""
    s = f"{x:.{dp}f}".rstrip("0").rstrip(".")
    return s or "0"


def draft_rows(drafts: Sequence[HoldingDraft], cash: Mapping[str, Decimal], fields: Sequence[str], as_of: str) -> list[dict[str, str]]:
    """holdings.csv rows (ISA/LISA/GIA positions + one CASH row per account that has cash)."""
    base = {f: "" for f in fields}
    rows = [{**base, "account": d.account, "ticker": d.ticker, "quantity": _fmt(d.quantity), "avg_cost_gbp": _fmt(d.cost_gbp), "as_of": as_of, "note": d.note}
            for d in drafts]
    rows += [{**base, "account": a, "ticker": CASH, "quantity": _fmt(c.quantize(Decimal("0.01"), ROUND_HALF_UP), 2), "avg_cost_gbp": "1", "as_of": as_of, "note": "uninvested cash"}
             for a, c in cash.items() if c > 0]
    return rows


# ------------------------------------------------------------------------------------------------ allocation
@dataclass(frozen=True)
class AllocationStatus:
    allocated: float                              # sum of ticker targets + the cash sleeve
    cash_pct: float
    remainder: float                              # 100 - allocated (can be negative: over-allocated)

    @property
    def over(self) -> bool:
        return self.remainder < -0.005

    @property
    def complete(self) -> bool:
        return abs(self.remainder) <= 0.005

    @property
    def line(self) -> str:
        tail = f"  (cash reserve {self.cash_pct:g}%" + (f", {self.remainder:g}% unallocated" if self.remainder > 0.005 else "") + ")"
        return f"Allocated: {self.allocated:g}% / 100%" + (f"  — OVER by {-self.remainder:g}%" if self.over else tail)


def allocation_status(targets: Mapping[str, float], cash_pct: float = 0.0) -> AllocationStatus:
    allocated = round(sum(float(v) for v in targets.values()) + float(cash_pct), 4)
    return AllocationStatus(allocated, float(cash_pct), round(100.0 - allocated, 4))


def suggest_targets(values: Mapping[str, float], cash_value: float = 0.0, step: float = 0.5) -> tuple[dict[str, float], float]:
    """Current weights rounded to ``step`` points that sum to exactly 100 together with the cash sleeve (largest remainder)."""
    total = sum(values.values()) + cash_value
    if total <= 0:
        return {}, 0.0
    units = round(100.0 / step)
    raw = {k: v / total * units for k, v in values.items()} | {CASH: cash_value / total * units}
    floors = {k: int(x) for k, x in raw.items()}
    short = units - sum(floors.values())
    for k in sorted(raw, key=lambda k: raw[k] - floors[k], reverse=True)[:short]:
        floors[k] += 1
    cash = floors.pop(CASH) * step
    return {k: v * step for k, v in floors.items()}, cash
