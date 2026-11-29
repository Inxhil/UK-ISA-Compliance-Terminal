"""Macro Shock Simulator: a deterministic, three-layer stress test of the ISA, evaluated against the handbook.

Pure functions only (no I/O, no network): give it the portfolio the Desk already built plus a :class:`Scenario` and it
returns a :class:`StressResult`. Nothing here recommends a trade; it reports *which handbook rules a scenario would
trigger* and by how much.

Per holding, with ``beta`` (provider/config beta, else 1.0 and flagged as assumed):

    layer 1  equity market  r1  = market_shock x beta                           (floored at -100%)
    layer 2  sector sell-off s  = sum_sector( look-through weight x sector_shock )   (incremental, on top of layer 1)
    layer 3  GBP/USD swing  fx  = (1 / (1 + dFX) - 1) x look-through USD weight  (dFX = % change in GBPUSD, USD per 1 GBP)

    holding return R = (1 + r1)(1 + s)(1 + fx) - 1        cash is GBP and is not shocked

A falling GBPUSD (sterling weakens) *raises* the sterling value of USD assets, which is why an unhedged GBP-quoted S&P 500
ETF (look-through USD ~100%) cushions a sterling sell-off. Policy numbers (tolerance, caps, drawdown tiers) are read from
the handbook rules, never hard-coded here.

Limits, stated plainly: only the ISA is shocked (a GIA is outside this wrapper); only USD is modelled as a foreign
currency; a UK-listed stock is treated as 0% USD even if its revenues are in dollars; provider betas are measured against
different indices; layers combine multiplicatively so the three layer figures do not sum exactly to the total (the
difference is reported as the interaction term).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Mapping, Sequence

from engine.analyst_screener import AnalystSnapshot
from engine.config import AppConfig, HandbookRules, StressPreset, WatchItem
from engine.freshness import stale_funds
from engine.portfolio import Portfolio, Position, sector_split
from engine.recommender import drawdown_deployment

if TYPE_CHECKING:                                   # pragma: no cover
    from engine.market_intel import Quote

NEUTRAL_SECTORS = frozenset({"Cash", "Other", "Unclassified"})     # never cap-checked (mirrors the live R-CAP-02 signal)


class StressInputError(ValueError):
    """A scenario input that cannot be applied (e.g. a -120% shock). Raised loudly, never clamped silently."""


# ------------------------------------------------------------------------------------------------ inputs
@dataclass(frozen=True)
class Scenario:
    name: str = "Custom"
    market_pct: float = 0.0                                       # layer 1 (percent; -20 = a 20% fall)
    sectors: Mapping[str, float] = field(default_factory=dict)    # layer 2 incremental %, by sector name
    gbpusd_pct: float = 0.0                                       # layer 3 (percent change of GBPUSD; -15 = sterling -15%)
    preset_id: str | None = None
    note: str = ""

    def validate(self) -> "Scenario":
        for label, v in (("market shock", self.market_pct), ("GBP/USD move", self.gbpusd_pct), *((f"{k} shock", x) for k, x in self.sectors.items())):
            if v != v or v in (float("inf"), float("-inf")):
                raise StressInputError(f"{label} must be a finite number")
            if v <= -100.0:
                raise StressInputError(f"{label} must be above -100% (an asset cannot lose more than everything), got {v:g}%")
        return self

    @property
    def is_neutral(self) -> bool:
        return self.market_pct == 0 and self.gbpusd_pct == 0 and not any(self.sectors.values())

    @classmethod
    def from_preset(cls, p: StressPreset) -> "Scenario":
        return cls(p.name, p.market_pct, dict(p.sectors), p.gbpusd_pct, p.id, p.note).validate()


_PCT = re.compile(r"^\s*([+\-−]?)\s*(\d+(?:\.\d+)?|\.\d+)\s*%?\s*$")


def parse_pct(text: str | None, *, default: float = 0.0) -> float:
    """'-20', '−20%', '+5', ' 12.5 %' -> float. Empty -> ``default``. Anything else raises :class:`StressInputError`."""
    if text is None or not str(text).strip():
        return default
    m = _PCT.match(str(text))
    if not m:
        raise StressInputError(f"'{text}' is not a percentage (try -20 or 12.5)")
    v = float(m.group(2)) * (-1.0 if m.group(1) in ("-", "−") else 1.0)
    return v


_SECTOR_CHUNK = re.compile(r"^\s*(.+?)(?:\s*[:=]\s*|\s+)([+\-\u2212]?\d+(?:\.\d+)?)\s*%?\s*$")


def parse_sector_text(text: str | None, known: Sequence[str] = ()) -> tuple[dict[str, float], list[str]]:
    """``"Technology -25, Energy: -10"`` -> ``({'Technology': -25.0, 'Energy': -10.0}, warnings)``.

    Names are matched case-insensitively to ``known`` sectors (canonical spelling is used); an unknown name is kept as typed and
    reported in the warnings, because a typo should be seen, not silently ignored. Malformed text raises :class:`StressInputError`.
    """
    out: dict[str, float] = {}
    warns: list[str] = []
    canon = {k.lower(): k for k in known}
    for chunk in re.split(r"[,;\n]+", text or ""):
        if not chunk.strip():
            continue
        m = _SECTOR_CHUNK.match(chunk)
        if not m:
            raise StressInputError(f"'{chunk.strip()}' is not a sector shock (try: Technology -25, Energy -10)")
        name = m.group(1).strip()
        v = float(m.group(2).replace("\u2212", "-"))
        key = canon.get(name.lower())
        if key is None:
            warns.append(f"'{name}' is not a sector in your look-through tables" + (f" (did you mean {_closest(name, canon)}?)" if _closest(name, canon) else ""))
        out[key or name] = v
    return out, warns


def _closest(name: str, canon: dict[str, str]) -> str | None:
    n = name.lower()
    hit = next((v for k, v in canon.items() if k.startswith(n[:4]) or n.startswith(k[:4])), None)
    return hit


def fx_effect(gbpusd_pct: float, usd_weight: float) -> float:
    """Sterling-value change from a GBPUSD move on a holding with ``usd_weight`` (0..1) of USD look-through exposure."""
    if gbpusd_pct <= -100.0:
        raise StressInputError("GBP/USD move must be above -100%")
    return (1.0 / (1.0 + gbpusd_pct / 100.0) - 1.0) * usd_weight


def known_sectors(config: AppConfig) -> list[str]:
    """Sector names that exist in the configured look-through tables / single-stock sectors (for the UI picker)."""
    names: set[str] = set()
    for w in config.watchlist:
        names.update(w.look_through)
        if w.sector:
            names.add(w.sector)
    return sorted(names - NEUTRAL_SECTORS)


# ------------------------------------------------------------------------------------------------ outputs
@dataclass(frozen=True)
class HoldingShock:
    ticker: str
    name: str
    kind: str
    value_before: float
    value_after: float
    beta: float
    beta_assumed: bool
    usd_weight: float | None                 # None = unknown (excluded from layer 3 and listed)
    usd_basis: str                           # config | usd-listed | non-usd-listed | unknown
    r_market: float                          # layer 1 return (fraction)
    r_sector: float                          # layer 2
    r_fx: float                              # layer 3
    r_total: float
    weight_before: float                     # fractions of total incl. cash
    weight_after: float
    target_weight: float
    clamped: bool = False                    # market x beta would have been below -100%
    valued_at_cost: bool = False             # no live price: the shock was applied to cost, not market value

    @property
    def delta_gbp(self) -> float:
        return self.value_after - self.value_before

    @property
    def drift_pp(self) -> float | None:
        """Post-shock weight minus target, in percentage points (None for untargeted names)."""
        return (self.weight_after - self.target_weight) * 100 if self.target_weight > 0 else None


@dataclass(frozen=True)
class RuleCheck:
    """One handbook rule evaluated on the shocked portfolio. ``status``: TRIGGER | BREACH | WITHIN | NOT SET | INFO."""
    rule: str
    status: str
    headline: str
    subject: str | None = None
    value: float | None = None
    limit: float | None = None
    new: bool | None = None                  # True = not already in breach before the shock
    gbp: Decimal | None = None


@dataclass(frozen=True)
class LayerAttribution:
    layer1_gbp: float
    layer2_gbp: float
    layer3_gbp: float
    interaction_gbp: float


@dataclass(frozen=True)
class DrawdownCheck:
    reference: str
    drawdown_before_pct: float               # positive numbers: how far below the 52-week high
    drawdown_after_pct: float
    reference_return: float                  # the shocked return of the reference ticker (fraction)
    tiers_before: int
    tiers_after: int
    cumulative_pct: float                    # share of the reserve released after the shock
    reserve_gbp: Decimal
    unlocked_gbp: Decimal                    # cumulative GBP released after the shock
    already_gbp: Decimal                     # cumulative GBP already released today
    next_tier_pct: float | None              # the next un-hit tier's drawdown threshold, if any
    assumed: tuple[str, ...] = ()

    @property
    def incremental_gbp(self) -> Decimal:
        return self.unlocked_gbp - self.already_gbp


@dataclass(frozen=True)
class StressResult:
    scenario: Scenario
    holdings: tuple[HoldingShock, ...]
    cash_gbp: float
    total_before: float
    total_after: float
    layers: LayerAttribution
    tolerance: RuleCheck
    drawdown: DrawdownCheck | None
    drawdown_check: RuleCheck
    checks: tuple[RuleCheck, ...]            # R-CAP-01 / R-CAP-02 / R-REB-01 / R-CSH-01 evaluations (triggers only)
    usd_before_pct: float | None             # look-through USD share of the total, over holdings with known exposure
    usd_unknown: tuple[str, ...]
    beta_assumed: tuple[str, ...]
    unused_sectors: tuple[str, ...]          # sector shocks that matched nothing (usually a typo)
    notes: tuple[str, ...] = ()

    @property
    def change_gbp(self) -> float:
        return self.total_after - self.total_before

    @property
    def change_pct(self) -> float:
        return (self.total_after / self.total_before - 1.0) * 100.0 if self.total_before else 0.0

    @property
    def loss_pct(self) -> float:
        """Positive = loss. Measured from today's value, not from a past peak."""
        return -self.change_pct

    def movers(self, n: int = 3) -> list[HoldingShock]:
        return sorted(self.holdings, key=lambda h: h.delta_gbp)[:n]

    @property
    def triggers(self) -> list[RuleCheck]:
        return [c for c in (self.tolerance, self.drawdown_check, *self.checks) if c.status in ("TRIGGER", "BREACH")]


# ------------------------------------------------------------------------------------------------ core maths
def _usd_weight(w: WatchItem | None, kind: str, quote: "Quote | None") -> tuple[float | None, str]:
    """Explicit config wins; else a stock quoted in USD is 100% USD, one quoted in another currency 0%; else unknown."""
    if w is not None and w.usd_exposure_pct is not None:
        return w.usd_exposure_pct / 100.0, "config"
    if kind == "stock" and quote is not None and quote.currency:
        return (1.0, "usd-listed") if quote.currency == "USD" else (0.0, "non-usd-listed")      # case-sensitive code
    return None, "unknown"


def _beta(w: WatchItem | None, snap: AnalystSnapshot | None) -> tuple[float, bool]:
    if w is not None and w.beta is not None:
        return float(w.beta), False
    if snap is not None and snap.beta is not None:
        return float(snap.beta), False
    return 1.0, True


@dataclass(frozen=True)
class _Ret:
    beta: float
    beta_assumed: bool
    usd_weight: float | None
    usd_basis: str
    r_market: float
    r_sector: float
    r_fx: float
    r_total: float
    clamped: bool


def _holding_return(ticker: str, kind: str, w: WatchItem | None, snap: AnalystSnapshot | None, quote: "Quote | None",
                    sc: Scenario, sector_shocks: Mapping[str, float]) -> _Ret:
    beta, assumed = _beta(w, snap)
    raw_r1 = sc.market_pct / 100.0 * beta
    r1 = max(raw_r1, -1.0)
    split = sector_split(ticker, w, snap)
    s_eff = sum(frac * sector_shocks.get(sec.lower(), 0.0) / 100.0 for sec, frac in split.items() if sec not in NEUTRAL_SECTORS)
    usd_w, basis = _usd_weight(w, kind, quote)
    fx = fx_effect(sc.gbpusd_pct, usd_w) if usd_w is not None else 0.0
    total = max((1.0 + r1) * (1.0 + s_eff) * (1.0 + fx) - 1.0, -1.0)
    return _Ret(beta, assumed, usd_w, basis, r1, s_eff, fx, total, raw_r1 < -1.0)


def run_stress(pf: Portfolio, sc: Scenario, *, rules: HandbookRules, config: AppConfig,
               snaps: Mapping[str, AnalystSnapshot], quotes: Mapping[str, "Quote"], today: date | None = None) -> StressResult:
    sc = sc.validate()
    shocks = {k.lower(): float(v) for k, v in sc.sectors.items()}
    held = [p for p in pf.positions if p.value_gbp > 0]
    cash = float(pf.cash_gbp)
    total_before = sum(p.value_gbp for p in held) + cash

    rows: list[tuple[Position, _Ret, float]] = []
    for p in held:
        w = config.watch(p.ticker)
        ret = _holding_return(p.ticker, w.kind if w else p.kind, w, snaps.get(p.ticker), quotes.get(p.ticker), sc, shocks)
        rows.append((p, ret, p.value_gbp * (1.0 + ret.r_total)))
    total_after = sum(v for _, _, v in rows) + cash

    holdings = tuple(HoldingShock(
        ticker=p.ticker, name=p.name, kind=p.kind, value_before=p.value_gbp, value_after=v, beta=r.beta, beta_assumed=r.beta_assumed,
        usd_weight=r.usd_weight, usd_basis=r.usd_basis, r_market=r.r_market, r_sector=r.r_sector, r_fx=r.r_fx, r_total=r.r_total,
        weight_before=p.value_gbp / total_before if total_before else 0.0, weight_after=v / total_after if total_after else 0.0,
        target_weight=p.target_weight, clamped=r.clamped, valued_at_cost=p.valued_at_cost) for p, r, v in rows)

    l1 = sum(p.value_gbp * r.r_market for p, r, _ in rows)
    l2 = sum(p.value_gbp * r.r_sector for p, r, _ in rows)
    l3 = sum(p.value_gbp * r.r_fx for p, r, _ in rows)
    layers = LayerAttribution(l1, l2, l3, (total_after - total_before) - (l1 + l2 + l3))

    known_usd = [(p.value_gbp, r.usd_weight) for p, r, _ in rows if r.usd_weight is not None]
    usd_pct = (sum(v * u for v, u in known_usd) / total_before * 100.0) if known_usd and total_before else None

    matched = {sec.lower() for p, _, _ in rows for sec in sector_split(p.ticker, config.watch(p.ticker), snaps.get(p.ticker))}
    unused = tuple(sorted(k for k, v in sc.sectors.items() if v and k.lower() not in matched))

    notes: list[str] = []
    if any(h.valued_at_cost for h in holdings):
        notes.append("Some holdings have no live price; the shock was applied to their cost basis.")
    if any(h.clamped for h in holdings):
        notes.append("A high-beta holding would have lost more than 100%; its loss was capped at 100%.")
    if today is not None:
        old_funds = stale_funds(config, [p.ticker for p in held], today, rules.freshness.max_age_days)
        if old_funds:
            notes.append("Fund data for " + ", ".join(x.ticker for x in old_funds) + f" is older than {rules.freshness.max_age_days} days (R-DAT-01); "
                         "the sector and USD look-through used here may be out of date.")
    if getattr(pf, "gia", ()):
        notes.append("GIA holdings sit outside the ISA and are not included in this simulation.")

    tol = _tolerance_check(rules, (total_after / total_before - 1.0) * 100.0 if total_before else 0.0)
    dd, dd_check = _drawdown_check(pf, sc, shocks, rules, config, snaps, quotes)
    checks = _structure_checks(holdings, rules, config, snaps, cash, total_before, total_after, shocks)

    return StressResult(sc, holdings, cash, total_before, total_after, layers, tol, dd, dd_check, tuple(checks), usd_pct,
                        tuple(p.ticker for p, r, _ in rows if r.usd_weight is None), tuple(p.ticker for p, r, _ in rows if r.beta_assumed),
                        unused, tuple(notes))


# ------------------------------------------------------------------------------------------------ handbook verdicts
def _tolerance_check(rules: HandbookRules, change_pct: float) -> RuleCheck:
    tol = rules.risk.max_drawdown_pct
    loss = -change_pct
    if tol is None:
        return RuleCheck("§2", "NOT SET", "STATUS: no maximum-drawdown tolerance is set in the handbook rules (risk.max_drawdown_pct)", value=loss)
    if loss >= tol:
        return RuleCheck("§2", "BREACH", f"BREACH: §2 scenario loss {loss:.1f}% is at or beyond the {tol:g}% tolerance", value=loss, limit=float(tol))
    head = tol - max(loss, 0.0)
    return RuleCheck("§2", "WITHIN", f"WITHIN: §2 scenario loss {max(loss, 0.0):.1f}% vs {tol:g}% tolerance ({head:.1f}pp of headroom)", value=loss, limit=float(tol))


def _drawdown_check(pf: Portfolio, sc: Scenario, shocks: Mapping[str, float], rules: HandbookRules, config: AppConfig,
                    snaps: Mapping[str, AnalystSnapshot], quotes: Mapping[str, "Quote"]) -> tuple[DrawdownCheck | None, RuleCheck]:
    ref = rules.drawdown.reference_ticker
    w, snap = config.watch(ref), snaps.get(ref)
    assumed: list[str] = []
    if w is None:
        assumed.append(f"{ref} is not in the watchlist; treated as a broad ETF with beta 1.0 and unknown USD exposure")
    ret = _holding_return(ref, w.kind if w else "etf", w, snap, quotes.get(ref), sc, shocks)
    if ret.beta_assumed:
        assumed.append(f"{ref} beta assumed 1.0")
    cur = snap.drawdown_52w_pct if snap is not None else None
    if cur is None:
        assumed.append(f"{ref} current distance from its 52-week high is unknown; assumed 0%")
        cur = 0.0
    before = max(0.0, -float(cur))
    after = max(0.0, (1.0 - (1.0 - before / 100.0) * (1.0 + ret.r_total)) * 100.0)
    tiers = rules.drawdown.tiers
    hit_b, _, amt_b = drawdown_deployment(before, pf.cash_gbp, tiers)
    hit_a, cum_a, amt_a = drawdown_deployment(after, pf.cash_gbp, tiers)
    reserve = Decimal(str(round(float(pf.cash_gbp), 2))).quantize(Decimal("0.01"))
    nxt = next((t.drop_pct for t in tiers if t.drop_pct > after), None)
    dd = DrawdownCheck(ref, before, after, ret.r_total, len(hit_b), len(hit_a), cum_a, reserve, amt_a, amt_b, nxt, tuple(assumed))
    if hit_a:
        n = len(hit_a)
        chk = RuleCheck("R-DD-01", "TRIGGER", f"TRIGGER: R-DD-01 Tier {n} of {len(tiers)} ({ref} -{after:.1f}% from its 52-week high; "
                        f"threshold -{hit_a[-1].drop_pct:g}%) releases {cum_a:g}% of the reserve = £{amt_a:,.2f}", subject=ref, value=after,
                        limit=float(hit_a[-1].drop_pct), new=n > len(hit_b), gbp=amt_a)
    else:
        first = tiers[0].drop_pct if tiers else None
        chk = RuleCheck("R-DD-01", "WITHIN", f"STATUS: R-DD-01 not triggered ({ref} -{after:.1f}% from its 52-week high"
                        + (f"; first tier at -{first:g}%)" if first is not None else ")"), subject=ref, value=after,
                        limit=None if first is None else float(first), gbp=Decimal("0.00"))
    return dd, chk


def _structure_checks(holdings: Sequence[HoldingShock], rules: HandbookRules, config: AppConfig, snaps: Mapping[str, AnalystSnapshot],
                      cash: float, total_before: float, total_after: float, shocks: Mapping[str, float]) -> list[RuleCheck]:
    out: list[RuleCheck] = []
    cap, pr = rules.position.max_single_position_pct, rules.position
    for h in holdings:                                                     # R-CAP-01 (kinds from the handbook, never hard-coded)
        if h.kind in pr.cap_applies_to and h.weight_after * 100 > cap:
            was = h.weight_before * 100 > cap
            out.append(RuleCheck("R-CAP-01", "TRIGGER", f"TRIGGER: R-CAP-01 {h.ticker} {h.weight_after * 100:.1f}% > {cap:g}% single-position cap"
                                 + ("" if not was else " (already over before the shock)"), h.ticker, h.weight_after * 100, float(cap), not was))
    sec_cap = pr.max_sector_pct                                            # R-CAP-02 on look-through sector exposure
    before: dict[str, float] = {}
    after: dict[str, float] = {}
    for h in holdings:
        w = config.watch(h.ticker)
        base = h.value_before * (1.0 + h.r_market) * (1.0 + h.r_fx)           # layers 1 + 3 move every sector slice alike
        for sec, frac in sector_split(h.ticker, w, snaps.get(h.ticker)).items():
            before[sec] = before.get(sec, 0.0) + h.value_before * frac
            sec_shock = 0.0 if sec in NEUTRAL_SECTORS else shocks.get(sec.lower(), 0.0) / 100.0   # layer 2 hits ITS slice only
            after[sec] = after.get(sec, 0.0) + (0.0 if h.r_total <= -1.0 else base * frac * (1.0 + sec_shock))
    for sec, v in sorted(after.items(), key=lambda kv: -kv[1]):
        if sec in NEUTRAL_SECTORS or not total_after:
            continue
        pct = v / total_after * 100
        if pct > sec_cap:
            was = bool(total_before) and before.get(sec, 0.0) / total_before * 100 > sec_cap
            out.append(RuleCheck("R-CAP-02", "TRIGGER", f"TRIGGER: R-CAP-02 {sec} look-through {pct:.1f}% > {sec_cap:g}% sector cap"
                                 + (" (already over before the shock)" if was else ""), sec, pct, float(sec_cap), not was))
    for h in holdings:                                                     # R-REB-01 drift vs target
        d = h.drift_pp
        if d is None:
            continue
        if d >= pr.overweight_trigger_pp:
            out.append(RuleCheck("R-REB-01", "TRIGGER", f"STATUS: R-REB-01 {h.ticker} {d:+.1f}pp vs target (stop-adding condition at +{pr.overweight_trigger_pp:g}pp)",
                                 h.ticker, d, float(pr.overweight_trigger_pp)))
        elif d <= -pr.underweight_trigger_pp:
            out.append(RuleCheck("R-REB-01", "TRIGGER", f"STATUS: R-REB-01 {h.ticker} {d:+.1f}pp vs target (accumulate condition at -{pr.underweight_trigger_pp:g}pp)",
                                 h.ticker, d, float(pr.underweight_trigger_pp)))
    if total_after:                                                        # R-CSH-01 cash weight rises as equities fall
        cw = cash / total_after * 100
        if cw > rules.cash.max_cash_drag_pct:
            was = bool(total_before) and cash / total_before * 100 > rules.cash.max_cash_drag_pct
            out.append(RuleCheck("R-CSH-01", "TRIGGER", f"STATUS: R-CSH-01 cash is {cw:.1f}% of the ISA vs the {rules.cash.max_cash_drag_pct:g}% cash-drag limit"
                                 + (" (already over before the shock)" if was else ""), "Cash", cw, float(rules.cash.max_cash_drag_pct), not was))
    return out
