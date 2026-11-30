"""In-app trade logging: plan a buy / sell / deposit / withdrawal, preview it, then commit it atomically.

``plan_trade`` is pure (no I/O): it validates the request against the current books and returns a :class:`TradePlan` - the
exact new file contents plus a human-readable preview and any warnings. ``commit_plan`` then writes every affected file
(``holdings.csv``, ``contributions.csv``, the append-only ``trades.csv`` ledger and the ``journal.csv`` reason log) with
``.tmp`` -> ``os.replace`` and a ``.bak`` of each previous file; if any write fails, the files already replaced are restored.

Rules kept here (CLAUDE.md §1, §3):
* a deposit that would breach the £20,000 allowance or the £4,000 LISA sub-limit is previewed as a CRITICAL breach and is only
  committed with an explicit ``confirm_breach`` - it is **never silently capped**;
* a deposit/withdrawal touches the ISA ledger only for ISA/LISA accounts; a GIA cash movement is not a subscription;
* selling inside an ISA does not free allowance; flexible-ISA replacement credit comes straight from ``compute_isa_status``;
* money uses ``Decimal`` (pence-exact); prices are GBP major units - a price ~100x/0.01x the last quote is flagged as a
  probable pence/pounds mix-up (§2) rather than accepted silently;
* a GIA buy within 30 days after a GIA sale of the same stock is flagged: HMRC's same-day/30-day matching is NOT modelled.
"""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping, Sequence

from engine.config import AccountCfg
from engine.isa_engine import AccountSpec, LedgerEntry, compute_isa_status, parse_ledger_csv

CASH = "CASH"
HOLD_COLS = ("account", "ticker", "quantity", "avg_cost_gbp", "as_of", "note")
LEDGER_COLS = ("date", "account", "type", "amount_gbp", "note")
TRADE_COLS = ("date", "account", "ticker", "side", "quantity", "price_gbp", "fees_gbp", "total_gbp", "note")
JOURNAL_COLS = ("date", "account", "ticker", "action", "reason", "rule")
KINDS = ("BUY", "SELL", "DEPOSIT", "WITHDRAW")
_RULE = re.compile(r"^(R-[A-Z]{3}-\d{2}|§\d+(\.\d+)?|discretionary)?$", re.I)
_TICKER = re.compile(r"^[A-Za-z0-9^][A-Za-z0-9.\-=^]{0,19}$")
P2 = Decimal("0.01")


class TradeError(ValueError):
    """The request cannot be applied (nothing is written)."""


def D(x: object) -> Decimal:
    try:
        return Decimal(str(x).replace(",", "").replace("£", "").strip())
    except (InvalidOperation, ValueError):
        raise TradeError(f"'{x}' is not a number") from None


def q2(x: Decimal) -> Decimal:
    return x.quantize(P2, ROUND_HALF_UP)


def clean_text(s: str | None, limit: int = 160) -> str:
    """One line, no control characters, and no leading =+-@ (so a spreadsheet will not run a note as a formula)."""
    t = re.sub(r"[\x00-\x1f\x7f]+", " ", str(s or "")).strip()[:limit]
    return ("'" + t) if t[:1] in ("=", "+", "-", "@") else t


def _num(x: Decimal | None, dp: int = 6) -> str:
    if x is None:
        return ""
    s = f"{x:.{dp}f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


# ------------------------------------------------------------------------------------------------ requests / plans
@dataclass(frozen=True)
class TradeRequest:
    kind: str                                  # BUY | SELL | DEPOSIT | WITHDRAW
    account: str
    when: date
    ticker: str | None = None
    quantity: Decimal | None = None            # shares (BUY/SELL)
    price_gbp: Decimal | None = None           # per share, GBP major units (BUY/SELL)
    fees_gbp: Decimal = Decimal("0")
    amount_gbp: Decimal | None = None          # DEPOSIT / WITHDRAW
    note: str = ""
    reason: str = ""                           # one line for the journal (handbook §1.7 / §10)
    rule: str = ""                             # handbook rule ID that prompted it, or 'discretionary'
    adjust_cash: bool = True                   # move the account's CASH row too
    confirm_breach: bool = False               # explicitly accept an allowance breach (never implied)


@dataclass
class Books:
    """The current files, read raw so unknown columns and notes survive a rewrite."""
    holdings_fields: list[str]
    holdings: list[dict[str, str]]
    ledger: list[LedgerEntry]
    trades: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class TradePlan:
    request: TradeRequest
    holdings_rows: list[dict[str, str]]
    holdings_fields: list[str]
    ledger_row: dict[str, str] | None           # contributions.csv (ISA deposit / withdrawal)
    trade_row: dict[str, str] | None            # trades.csv (BUY / SELL)
    journal_row: dict[str, str] | None
    preview: tuple[str, ...]                    # what will change, in plain lines
    warnings: tuple[str, ...]
    breach: bool                                # would breach the allowance / LISA sub-limit
    realised_gain_gbp: Decimal | None           # GIA sells (Section 104 average cost); None otherwise
    cash_before: Decimal | None
    cash_after: Decimal | None

    @property
    def needs_confirmation(self) -> bool:
        return self.breach


def read_books(holdings_csv: Path, contributions_csv: Path, trades_csv: Path | None) -> Books:
    with open(holdings_csv, newline="", encoding="utf-8-sig") as fh:
        rd = csv.DictReader(fh)
        fields = [f.strip() for f in (rd.fieldnames or HOLD_COLS)]
        rows = [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in rd]
    ledger = parse_ledger_csv(contributions_csv) if Path(contributions_csv).exists() else []
    trades: list[dict[str, str]] = []
    if trades_csv and Path(trades_csv).exists():
        with open(trades_csv, newline="", encoding="utf-8-sig") as fh:
            trades = [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(fh)]
    return Books(fields, rows, ledger, trades)


def _find(rows: Sequence[dict[str, str]], account: str, ticker: str) -> int | None:
    return next((i for i, r in enumerate(rows) if r.get("account") == account and r.get("ticker") == ticker), None)


def _qty(r: dict[str, str]) -> Decimal:
    return D(r.get("quantity") or "0")


def _cost(r: dict[str, str]) -> Decimal | None:
    v = (r.get("avg_cost_gbp") or "").strip()
    return None if v == "" else D(v)


def _set_cash(rows: list[dict[str, str]], fields: list[str], account: str, new: Decimal, when: date) -> None:
    i = _find(rows, account, CASH)
    if i is None:
        rows.append({**{f: "" for f in fields}, "account": account, "ticker": CASH, "quantity": _num(q2(new), 2), "avg_cost_gbp": "1",
                     "as_of": when.isoformat(), "note": "uninvested cash"})
    else:
        rows[i]["quantity"] = _num(q2(new), 2)
        rows[i]["as_of"] = when.isoformat()


def _specs(accounts: Mapping[str, AccountCfg]) -> dict[str, AccountSpec]:
    return {a.id: AccountSpec(a.id, a.kind, a.flexible, a.broker) for a in accounts.values()}


# ------------------------------------------------------------------------------------------------ planning (pure)
def plan_trade(req: TradeRequest, books: Books, accounts: Mapping[str, AccountCfg], *, today: date,
               last_price_gbp: float | None = None) -> TradePlan:
    kind = req.kind.upper()
    if kind not in KINDS:
        raise TradeError(f"kind must be one of {list(KINDS)}")
    acc = accounts.get(req.account)
    if acc is None:
        raise TradeError(f"unknown account '{req.account}' (known: {sorted(accounts)})")
    if req.when > today:
        raise TradeError(f"{req.when} is in the future")
    if not _RULE.match((req.rule or "").strip()):
        raise TradeError("rule must look like R-CAP-01, §2, or 'discretionary' (or be blank)")
    rows = [dict(r) for r in books.holdings]
    fields = list(books.holdings_fields)
    for c in HOLD_COLS:
        if c not in fields:
            fields.append(c)
    warnings: list[str] = []
    preview: list[str] = []

    if kind in ("DEPOSIT", "WITHDRAW"):
        return _plan_cash_move(req, kind, acc, books, accounts, rows, fields, today, warnings, preview)

    # ---- BUY / SELL ---------------------------------------------------------------------------
    t = (req.ticker or "").strip()
    if not t or t == CASH or not _TICKER.match(t):
        raise TradeError("enter a ticker symbol (letters, digits, '.', '-')")
    if req.quantity is None or req.quantity <= 0:
        raise TradeError("quantity must be greater than zero")
    if req.price_gbp is None or req.price_gbp <= 0:
        raise TradeError("price per share (in pounds) must be greater than zero")
    if req.fees_gbp < 0:
        raise TradeError("fees cannot be negative")
    q, px, fees = req.quantity, req.price_gbp, req.fees_gbp
    gross = q * px
    if last_price_gbp:
        ratio = float(px) / last_price_gbp
        if ratio > 50 or ratio < 0.02:
            raise TradeError(f"£{px} per share is about {ratio:.0f}x the latest quote (£{last_price_gbp:,.2f}). That looks like pence entered as pounds "
                             f"(or the reverse) - enter the price in POUNDS.")
        if abs(ratio - 1) > 0.25:
            warnings.append(f"The price is {abs(ratio - 1) * 100:.0f}% away from the latest quote (£{last_price_gbp:,.2f}); check it.")
    i = _find(rows, req.account, t)
    q0 = _qty(rows[i]) if i is not None else Decimal(0)
    c0 = _cost(rows[i]) if i is not None else None
    cash_i = _find(rows, req.account, CASH)
    cash_before = _qty(rows[cash_i]) if cash_i is not None else Decimal(0)
    realised: Decimal | None = None
    ledger_note = clean_text(req.note)

    if kind == "BUY":
        total = q2(gross + fees)
        if req.adjust_cash and cash_before < total:
            raise TradeError(f"Not enough cash in {req.account}: £{cash_before:,.2f} available, this buy costs £{total:,.2f}. "
                             f"Log a deposit first, or untick 'adjust cash'.")
        if i is None or q0 == 0:
            new_q, new_c = q, (gross + fees) / q
        else:
            new_q = q0 + q
            new_c = None if c0 is None else (q0 * c0 + gross + fees) / new_q          # allowable costs (fees, stamp duty) join the pool
        if c0 is None and i is not None and q0 > 0:
            warnings.append("The earlier cost basis for this holding is unknown, so the average cost stays unknown (gains are tax-free inside an ISA).")
        row = {**{f: "" for f in fields}, **(rows[i] if i is not None else {"account": req.account, "ticker": t, "note": ""})}
        row.update({"quantity": _num(new_q), "avg_cost_gbp": _num(new_c, 6), "as_of": req.when.isoformat()})
        if i is None:
            rows.append(row)
        else:
            rows[i] = row
        cash_after = cash_before - total if req.adjust_cash else cash_before
        preview.append(f"BUY {_num(q)} × {t} @ £{px:,.4f}" + (f" + £{fees:,.2f} fees" if fees else "") + f" = £{total:,.2f} in {req.account}")
        preview.append(f"Holding: {_num(q0)} → {_num(new_q)} shares; average cost "
                       f"{'unknown' if c0 is None and q0 > 0 else ('£' + _num(c0, 4) if c0 is not None and q0 > 0 else '—')} → "
                       f"{'unknown' if new_c is None else '£' + _num(new_c, 4)}")
        if acc.kind == "GIA":
            recent = _recent_sells(books.trades, req.account, t, req.when)
            if recent:
                warnings.append(f"You sold {t} in this GIA on {recent} - within 30 days. HMRC's same-day / 30-day matching rule may apply to this "
                                f"purchase; that rule is NOT modelled here, so check any gain/loss with your broker or an adviser.")
    else:                                                                              # SELL
        if i is None or q0 <= 0:
            raise TradeError(f"You hold no {t} in {req.account}.")
        if q > q0:
            raise TradeError(f"You hold {_num(q0)} {t} in {req.account}; you cannot sell {_num(q)}.")
        proceeds = q2(gross - fees)
        if acc.kind == "GIA":
            if c0 is None:
                raise TradeError(f"{t} in {req.account} has no average cost recorded; add it before logging a GIA sale (needed for CGT).")
            realised = q2(gross - fees - q * c0)                                      # Section 104 pooled average cost
        new_q = q0 - q
        if new_q == 0:
            rows.pop(i)
        else:
            rows[i] = {**rows[i], "quantity": _num(new_q), "as_of": req.when.isoformat()}
        cash_after = cash_before + proceeds if req.adjust_cash else cash_before
        preview.append(f"SELL {_num(q)} × {t} @ £{px:,.4f}" + (f" - £{fees:,.2f} fees" if fees else "") + f" = £{proceeds:,.2f} from {req.account}")
        preview.append(f"Holding: {_num(q0)} → {_num(new_q)} shares" + (" (position closed)" if new_q == 0 else ""))
        if realised is not None:
            preview.append(f"Realised {'gain' if realised >= 0 else 'loss'} (Section 104 average cost): £{realised:,.2f} - a CGT disposal in the GIA")
        else:
            preview.append("Sold inside an ISA: no CGT, and the sale does not free any subscription allowance.")
    if req.adjust_cash:
        _set_cash(rows, fields, req.account, cash_after, req.when)
        preview.append(f"Cash in {req.account}: £{cash_before:,.2f} → £{cash_after:,.2f}")
    total_row = q2(gross + fees) if kind == "BUY" else q2(gross - fees)
    trade_row = {"date": req.when.isoformat(), "account": req.account, "ticker": t, "side": kind, "quantity": _num(q),
                 "price_gbp": _num(px, 6), "fees_gbp": _num(q2(fees), 2), "total_gbp": _num(total_row, 2), "note": ledger_note}
    return TradePlan(req, rows, fields, None, trade_row, _journal(req, kind, t), tuple(preview), tuple(warnings), False, realised,
                     cash_before if req.adjust_cash else None, cash_after if req.adjust_cash else None)


def _recent_sells(trades: Sequence[Mapping[str, str]], account: str, ticker: str, on: date) -> str | None:
    best = None
    for r in trades:
        if r.get("account") == account and r.get("ticker") == ticker and (r.get("side") or "").upper() == "SELL":
            try:
                d = date.fromisoformat(r["date"])
            except (KeyError, ValueError):
                continue
            if d <= on <= d + timedelta(days=30) and (best is None or d > best):
                best = d
    return best.isoformat() if best else None


def _journal(req: TradeRequest, action: str, ticker: str | None) -> dict[str, str] | None:
    if not (req.reason or "").strip():
        return None
    return {"date": req.when.isoformat(), "account": req.account, "ticker": ticker or "", "action": action,
            "reason": clean_text(req.reason), "rule": (req.rule or "").strip()}


def _plan_cash_move(req, kind, acc, books, accounts, rows, fields, today, warnings, preview) -> TradePlan:
    if req.amount_gbp is None or req.amount_gbp <= 0:
        raise TradeError("amount must be greater than zero")
    amt = q2(req.amount_gbp)
    cash_i = _find(rows, req.account, CASH)
    cash_before = _qty(rows[cash_i]) if cash_i is not None else Decimal(0)
    sign = 1 if kind == "DEPOSIT" else -1
    if sign < 0 and req.adjust_cash and cash_before < amt:
        raise TradeError(f"Only £{cash_before:,.2f} cash in {req.account}; you cannot withdraw £{amt:,.2f}. Sell something first.")
    cash_after = cash_before + sign * amt if req.adjust_cash else cash_before
    ledger_row = None
    breach = False
    if acc.is_isa:
        entry_type = "deposit" if kind == "DEPOSIT" else "withdrawal"
        entry = LedgerEntry(req.when, req.account, entry_type, amt, clean_text(req.note))
        specs = _specs(accounts)
        before = compute_isa_status(books.ledger, specs, as_of=today)
        after = compute_isa_status([*books.ledger, entry], specs, as_of=today)
        ledger_row = {"date": req.when.isoformat(), "account": req.account, "type": entry_type, "amount_gbp": f"{amt:.2f}", "note": clean_text(req.note)}
        if kind == "DEPOSIT":
            used_credit = max(Decimal(0), before.replacement_credit - after.replacement_credit)
            preview.append(f"DEPOSIT £{amt:,.2f} into {req.account}: ISA allowance used £{before.net_used:,.2f} → £{after.net_used:,.2f} of £{after.limit:,.2f}"
                           f" (headroom £{before.headroom:,.2f} → £{after.headroom:,.2f})")
            if used_credit > 0:
                preview.append(f"£{used_credit:,.2f} of this re-subscribes a flexible withdrawal made earlier this tax year, so it uses no new allowance.")
            if after.breach > 0:
                breach = True
                warnings.append(f"CRITICAL BREACH: this deposit takes the tax year £{after.breach:,.2f} over the £{after.limit:,.0f} ISA allowance. "
                                f"It is not capped or adjusted; logging it needs explicit confirmation.")
            if after.lisa_breach > 0:
                breach = True
                warnings.append(f"CRITICAL BREACH: this takes LISA subscriptions £{after.lisa_breach:,.2f} over the £{after.rules.lisa_limit:,.0f} LISA sub-limit "
                                f"(which counts inside the £{after.limit:,.0f}).")
        else:
            preview.append(f"WITHDRAW £{amt:,.2f} from {req.account}")
            if acc.kind == "LISA":
                preview.append("LISA withdrawals create no replacement room (a LISA is never flexible); check your provider for any charge.")
            elif acc.flexible:
                preview.append(f"Flexible ISA: replacement credit this tax year £{before.replacement_credit:,.2f} → £{after.replacement_credit:,.2f} "
                               f"(only usable in the same tax year, in this account).")
            else:
                preview.append("This account is not flagged flexible: the withdrawal creates no replacement room.")
    else:
        preview.append(f"{kind} £{amt:,.2f} {'into' if sign > 0 else 'from'} {req.account} (a GIA: not an ISA subscription, so no allowance is used)")
    if req.adjust_cash:
        _set_cash(rows, fields, req.account, cash_after, req.when)
        preview.append(f"Cash in {req.account}: £{cash_before:,.2f} → £{cash_after:,.2f}")
    return TradePlan(req, rows, fields, ledger_row, None, _journal(req, kind, None), tuple(preview), tuple(warnings), breach, None,
                     cash_before if req.adjust_cash else None, cash_after if req.adjust_cash else None)


# ------------------------------------------------------------------------------------------------ atomic file writes
def _csv_text(fields: Sequence[str], rows: Sequence[Mapping[str, str]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(fields), extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def atomic_write(path: Path, text: str, *, backup: bool = True, mode: int | None = None) -> None:
    """``.tmp`` in the same directory -> fsync -> ``os.replace``; the previous file is kept as ``<name>.bak``.

    ``mode`` (e.g. ``0o600`` for ``.env``) is applied to the temp file BEFORE the swap, so a secret is never briefly readable
    with default permissions. Without ``mode`` an existing file keeps its permissions (new files get ``0o644``).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    keep = mode if mode is not None else (stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644)
    if backup and path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, keep)
        else:                                  # Windows before Python 3.13 has no os.fchmod
            os.chmod(tmp, keep)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def atomic_write_csv(path: Path, fields: Sequence[str], rows: Sequence[Mapping[str, str]]) -> None:
    atomic_write(path, _csv_text(fields, rows))


def _append_text(path: Path, fields: Sequence[str], row: Mapping[str, str]) -> str:
    rows: list[dict[str, str]] = []
    if Path(path).exists():
        with open(path, newline="", encoding="utf-8-sig") as fh:
            rows = [{k.strip(): (v or "") for k, v in r.items() if k} for r in csv.DictReader(fh)]
    rows.append(dict(row))
    return _csv_text(fields, rows)


@dataclass(frozen=True)
class CommitResult:
    written: tuple[Path, ...]
    backups: tuple[Path, ...]


def commit_plan(plan: TradePlan, *, holdings_csv: Path, contributions_csv: Path, trades_csv: Path, journal_csv: Path) -> CommitResult:
    """Write every file the plan touches, all-or-nothing. A breach needs ``request.confirm_breach``."""
    for p in (holdings_csv, contributions_csv, trades_csv, journal_csv):
        if ".example." in Path(p).name:
            raise TradeError(f"{Path(p).name} is the shipped SAMPLE file and is never edited. Run `python setup_isa.py` to create your own files first. Nothing was written.")
    if plan.needs_confirmation and not plan.request.confirm_breach:
        raise TradeError("This would breach the ISA allowance; tick 'I understand' to log it anyway. Nothing was written.")
    texts: dict[Path, str] = {Path(holdings_csv): _csv_text(plan.holdings_fields, plan.holdings_rows)}
    if plan.ledger_row:
        texts[Path(contributions_csv)] = _append_text(contributions_csv, LEDGER_COLS, plan.ledger_row)
    if plan.trade_row:
        texts[Path(trades_csv)] = _append_text(trades_csv, TRADE_COLS, plan.trade_row)
    if plan.journal_row:
        texts[Path(journal_csv)] = _append_text(journal_csv, JOURNAL_COLS, plan.journal_row)
    snapshot = {p: (p.read_bytes() if p.exists() else None) for p in texts}
    done: list[Path] = []
    try:
        for p, text in texts.items():
            atomic_write(p, text)
            done.append(p)
    except BaseException:
        for p in done:                                    # roll back whatever was already replaced
            old = snapshot[p]
            if old is None:
                p.unlink(missing_ok=True)
            else:
                p.write_bytes(old)
        raise
    return CommitResult(tuple(texts), tuple(p.with_suffix(p.suffix + ".bak") for p in texts if snapshot[p] is not None))
