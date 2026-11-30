#!/usr/bin/env python3
"""First-run wizard for the UK ISA Command Centre.

    python setup_isa.py                       # guided prompts
    python setup_isa.py --non-interactive --level beginner --remaining 7500 --monthly 500   # scripted

It configures, in order: (0) your real holdings across ISA / Lifetime ISA / GIA - by share count or £ value, with live ticker
validation and target weights - then your experience level, how much of this tax year's ISA allowance is left, your monthly
contribution, and (optionally) the Twelve Data / Finnhub API keys. Nothing is required: press Enter to skip any step.
Personal files (config.yaml, data/*.csv, .env) are created from the shipped *.example.* files and are git-ignored.

Safety: existing files are backed up (``*.bak``) before they are changed, API keys are typed hidden and stored only in
``.env`` (mode 600, git-ignored), and nothing here ever prints a key back.

Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.
"""
from __future__ import annotations

import argparse
import csv
import getpass
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from engine import DISCLAIMER, __version__
from engine.config import EXPERIENCE_LEVELS, ConfigError, load_config
from engine.textio import ensure_utf8_output
from engine.config_edit import set_experience_level, set_monthly_contribution
from engine.isa_engine import now_london, rules_for, tax_year_for
from engine.portfolio_builder import (KIND_WRAPPER, WRAPPER_KIND, BuilderError, HoldingDraft, TickerCheck, account_id, allocation_status,
                                      cost_scale_warning, draft_rows, merge_draft, parse_decimal, parse_wrapper, suggest_targets,
                                      units_from_value, validate_ticker)
from engine.providers import normalise_user_ticker
from engine.trade_log import atomic_write, atomic_write_csv

LEVEL_HELP = {"beginner": "plain English, no jargon, a visual allowance bar",
              "intermediate": "yield, P/E, analyst view and the monthly buy planner",
              "advanced": "the full Bloomberg-style density: technicals, rule IDs, simulator"}
KEY_NAMES = {"td": "TWELVEDATA_API_KEY", "fh": "FINNHUB_API_KEY"}
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{16,64}$")


class WizardError(ValueError):
    pass


# =============================================================================================== pure parsing helpers
def parse_level(text: str | None, default: str = "advanced") -> str:
    """'1'/'2'/'3', a full name, or an unambiguous prefix ('beg', 'int', 'adv'). Blank => default."""
    t = (text or "").strip().lower()
    if not t:
        return default
    if t in ("1", "2", "3"):
        return EXPERIENCE_LEVELS[int(t) - 1]
    hits = [l for l in EXPERIENCE_LEVELS if l.startswith(t)]
    if len(hits) == 1:
        return hits[0]
    raise WizardError(f"'{text}' is not a level — type 1, 2, 3 or beginner / intermediate / advanced")


def parse_money(text: str | None) -> Decimal | None:
    """'£7,500' / '7500.50' -> Decimal; blank -> None; negatives and junk raise."""
    t = (text or "").strip().replace("£", "").replace(",", "").replace(" ", "")
    if not t:
        return None
    try:
        v = Decimal(t)
    except InvalidOperation:
        raise WizardError(f"'{text}' is not an amount — e.g. 7500 or £7,500") from None
    if v < 0:
        raise WizardError("amount can't be negative")
    return v.quantize(Decimal("0.01"))


def valid_key(k: str) -> bool:
    return bool(KEY_PATTERN.match(k.strip()))


def mask(secret: str) -> str:
    return "•" * 6 + secret[-2:] if len(secret) > 4 else "set"


# =============================================================================================== file operations
def write_env_keys(path: Path, updates: Mapping[str, str]) -> None:
    """Merge ``updates`` into ``.env`` (keeps unrelated lines and comments). Written atomically and created owner-only (0600)
    BEFORE the swap, so a key is never readable with default permissions. Values are never logged."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    done: set[str] = set()
    out: list[str] = []
    for line in lines:
        k = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and k in updates:
            out.append(f"{k}={updates[k]}")
            done.add(k)
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in updates.items() if k not in done]
    atomic_write(path, "\n".join(out).rstrip("\n") + "\n", backup=False, mode=0o600)     # no .env.bak: it would just copy the secret


def read_env_keys(path: Path) -> dict[str, str]:
    keys: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                keys[k.strip()] = v.strip().strip('"').strip("'")
    return keys


def _backup(path: Path) -> None:
    if path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))


def write_opening_ledger(path: Path, rows: Sequence[tuple[date, str, Decimal, str]]) -> None:
    """Replace contributions.csv with opening-balance rows (atomic; previous file kept as .bak)."""
    atomic_write_csv(path, ("date", "account", "type", "amount_gbp", "note"),
                     [{"date": d.isoformat(), "account": acct, "type": "deposit", "amount_gbp": f"{amt:.2f}", "note": note} for d, acct, amt, note in rows])


def write_empty_holdings(path: Path) -> None:
    atomic_write_csv(path, ("account", "ticker", "quantity", "avg_cost_gbp", "as_of", "note"), [])


def ensure_personal_files(root: Path) -> list[str]:
    """Create ``config.yaml`` and the two CSVs from their shipped ``*.example.*`` originals if they do not exist (never overwrites).

    The personal copies are git-ignored; the examples are the only files that get committed."""
    from engine.config import example_of
    made: list[str] = []
    for rel in ("config.yaml", "data/holdings.csv", "data/contributions.csv"):
        dst = Path(root) / rel
        src = example_of(dst)
        if dst.exists() or not src.exists():
            continue
        text = src.read_text(encoding="utf-8")
        lines = text.splitlines()
        if rel == "config.yaml" and len(lines) > 4 and "SHIPPED EXAMPLE" in lines[1]:
            text = "\n".join(lines[4:]) + "\n"                      # drop the 4-line 'this is the shipped example' banner from your copy
        atomic_write(dst, text, backup=False)
        made.append(rel)
    return made


# =============================================================================================== the wizard
@dataclass
class WizardResult:
    actions: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    level: str | None = None
    used: Decimal | None = None
    keys_set: list[str] = field(default_factory=list)


def run_wizard(root: Path, *, answers: Mapping[str, Any] | None = None, interactive: bool = True,
               input_fn: Callable[[str], str] = input, getpass_fn: Callable[[str], str] = getpass.getpass,
               out: Callable[[str], None] = print, now: datetime | None = None) -> WizardResult:
    """Run the setup. ``answers`` pre-fills (and suppresses) prompts: level, remaining, lisa_used, account, monthly,
    fresh_portfolio, td_key, fh_key. With ``interactive=False`` anything not pre-filled is skipped."""
    ans = dict(answers or {})
    root = Path(root)
    cfg_path = root / "config.yaml"
    env_path = root / ".env"
    res = WizardResult()
    for rel in ensure_personal_files(root):
        res.actions.append(f"created {rel} from the shipped example (your own copy; it is git-ignored)")
    cfg = load_config(cfg_path)
    ty = tax_year_for(now or now_london())
    rules = rules_for(ty.start_year)

    def ask(key: str, prompt: str, parse: Callable[[str], Any], default: Any = None, retries: int = 4):
        if key in ans:
            return parse(str(ans[key])) if ans[key] is not None else default
        if not interactive:
            return default
        for _ in range(retries):
            try:
                return parse(input_fn(prompt))
            except WizardError as exc:
                out(f"  ✗ {exc}")
        out("  (too many invalid answers — skipping this step)")
        return default

    out(f"\nUK ISA Command Centre v{__version__} — setup\n{'─' * 64}\n{DISCLAIMER}\n")

    # 1 ── experience level ------------------------------------------------------------------------
    out("1/4  Experience level — how much detail do you want?")
    for i, l in enumerate(EXPERIENCE_LEVELS, 1):
        out(f"     {i}) {l.title():<13} {LEVEL_HELP[l]}")
    level = ask("level", f"     Choose 1-3 [{cfg.experience_level}]: ", lambda t: parse_level(t, cfg.experience_level), cfg.experience_level)
    if level != cfg.experience_level or "level" in ans:
        set_experience_level(cfg_path, level)
        res.actions.append(f"experience level → {level}")
    res.level = level

    # 2 ── remaining allowance ---------------------------------------------------------------------
    limit = rules.annual_limit
    out(f"\n2/4  ISA allowance for {ty.label} (limit £{limit:,.0f}, all ISAs combined, ends 5 April {ty.end.year})")
    remaining = ask("remaining", f"     How much is STILL REMAINING to use? (£, Enter = keep my current records): ",
                    lambda t: _check_remaining(parse_money(t), limit))
    if remaining is None:
        res.skipped.append("allowance (kept existing ledger)")
    else:
        used = limit - remaining
        isa_accts = [a.id for a in cfg.accounts.values() if a.kind in ("SS_ISA", "CASH_ISA", "IFISA")]
        lisa_accts = [a.id for a in cfg.accounts.values() if a.kind == "LISA"]
        if not isa_accts:
            raise WizardError("config.yaml has no ISA account — add one under `accounts:` first")
        acct = ask("account", f"     Which account holds it? {isa_accts} [{isa_accts[0]}]: ",
                   lambda t: _pick(t, isa_accts, isa_accts[0]), isa_accts[0])
        lisa_used = Decimal("0")
        if lisa_accts and used > 0:
            lisa_used = ask("lisa_used", f"     Of the £{used:,.2f} used, how much went into your Lifetime ISA? (£, Enter = none): ",
                            lambda t: _check_lisa(parse_money(t), used, rules.lisa_limit), Decimal("0")) or Decimal("0")
        rows: list[tuple[date, str, Decimal, str]] = []
        note = f"Opening balance from setup wizard: {ty.label} allowance already used"
        if used - lisa_used > 0:
            rows.append((ty.start, acct, used - lisa_used, note))
        if lisa_used > 0:
            rows.append((ty.start, lisa_accts[0], lisa_used, note + " (LISA)"))
        write_opening_ledger(root / "data" / "contributions.csv", rows)
        res.used = used
        res.actions.append(f"ledger → £{used:,.2f} used, £{remaining:,.2f} remaining for {ty.label} (previous file saved as .bak)")
        fresh = ask("fresh_portfolio", "     Replace the SAMPLE holdings with an empty portfolio? [y/N]: ", _yes, False)
        if fresh:
            write_empty_holdings(root / "data" / "holdings.csv")
            res.actions.append("holdings.csv emptied (sample data saved as .bak) — add yours, or import a broker CSV")

    # 3 ── monthly contribution --------------------------------------------------------------------
    out("\n3/4  Monthly investing")
    monthly = ask("monthly", f"     How much do you plan to invest each month? (£, Enter keeps £{cfg.monthly_contribution_gbp:,.0f}): ",
                  lambda t: parse_money(t))
    if monthly is not None:
        set_monthly_contribution(cfg_path, float(monthly))
        res.actions.append(f"monthly contribution → £{monthly:,.2f}")
    else:
        res.skipped.append("monthly contribution")

    # 4 ── API keys (optional) -----------------------------------------------------------------------
    out("\n4/4  Market-data API keys (optional — the app works without them using Yahoo Finance)")
    out("     Twelve Data: free key at twelvedata.com · Finnhub: free key at finnhub.io. Typed hidden; stored only in .env (mode 600).")
    existing = read_env_keys(env_path)
    updates: dict[str, str] = {}
    for short, label in (("td", "Twelve Data"), ("fh", "Finnhub")):
        name = KEY_NAMES[short]
        have = f" (already set {mask(existing[name])}; Enter keeps it)" if existing.get(name) else " (Enter to skip)"
        raw = ans.get(f"{short}_key")
        if raw is None and interactive:
            raw = getpass_fn(f"     {label} API key{have}: ")
        raw = (raw or "").strip()
        if not raw:
            res.skipped.append(f"{label} key")
            continue
        if not valid_key(raw):
            out(f"  ✗ that doesn't look like a {label} key (16-64 letters/digits) — not saved")
            res.skipped.append(f"{label} key (invalid format)")
            continue
        updates[name] = raw
        res.keys_set.append(name)
    if updates:
        write_env_keys(env_path, updates)
        res.actions.append("API key(s) saved to .env: " + ", ".join(res.keys_set) + " (hidden, mode 600)")

    out(f"\n{'─' * 64}\nDone.")
    for a in res.actions:
        out(f"  ✓ {a}")
    for s in res.skipped:
        out(f"  – skipped: {s}")
    out("\nNext:  python terminal.py        (press `l` any time to change level, `?` for help)\n")
    return res


def _check_remaining(v: Decimal | None, limit: Decimal) -> Decimal | None:
    if v is not None and v > limit:
        raise WizardError(f"remaining can't be more than the £{limit:,.0f} allowance")
    return v


def _check_lisa(v: Decimal | None, used: Decimal, lisa_limit: Decimal) -> Decimal | None:
    if v is not None and v > used:
        raise WizardError(f"can't be more than the £{used:,.2f} you've used in total")
    if v is not None and v > lisa_limit:
        raise WizardError(f"the Lifetime ISA limit is £{lisa_limit:,.0f} a year")
    return v


def _pick(text: str, options: Sequence[str], default: str) -> str:
    t = text.strip()
    if not t:
        return default
    hit = next((o for o in options if o.lower() == t.lower()), None)
    if hit is None:
        raise WizardError(f"choose one of {list(options)}")
    return hit


def _yes(text: str) -> bool:
    return text.strip().lower() in ("y", "yes")


# =============================================================================================== portfolio builder
@dataclass
class BuilderResult:
    holdings: list[HoldingDraft] = field(default_factory=list)
    cash: dict[str, Decimal] = field(default_factory=dict)
    targets: dict[str, float] = field(default_factory=dict)
    cash_pct: float | None = None
    new_accounts: list[dict[str, Any]] = field(default_factory=list)
    removed_accounts: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    fresh: bool = False


def _market(root: Path, cfg):
    """A live-only MarketIntel (never DEMO: demo data must not 'validate' a ticker). Only ticker symbols ever leave the machine."""
    from engine.config import load_env
    from engine.market_intel import MarketIntel
    load_env(root / ".env")
    return MarketIntel(cfg.cache_dir, ttl=cfg.cache_ttl, mode="live", finnhub_key=os.environ.get("FINNHUB_API_KEY") or None,
                       td_key=os.environ.get("TWELVEDATA_API_KEY") or None)


def _same_as_example(root: Path, path: Path, example_name: str) -> bool:
    ex = root / "data" / example_name
    return ex.exists() and Path(path).exists() and ex.read_bytes() == Path(path).read_bytes()


def _is_sample(root: Path, cfg) -> bool:
    return _same_as_example(root, cfg.holdings_csv, "holdings.example.csv")


def run_portfolio_builder(root: Path, *, answers: Mapping[str, Any] | None = None, interactive: bool = True,
                          input_fn: Callable[[str], str] = input, out: Callable[[str], None] = print,
                          now: datetime | None = None, mi: Any | None = None) -> BuilderResult:
    """Enter your real holdings across ISA / LISA / GIA, as a share count or a £ value, with live ticker validation, an optional
    cost basis (required in a GIA), a running allocation total, and atomic, backed-up writes of holdings.csv and config.yaml.

    Scripted use: ``answers`` may hold ``builder_mode`` (fresh|add), ``accounts`` [{id, broker, wrapper, flexible}],
    ``holdings`` [{account, ticker, shares|value, cost}], ``cash`` {account: £}, ``targets`` ({ticker: %} or ``"current"``),
    ``remainder_to_cash``, ``whole_shares``, ``verify`` (False = skip live validation).
    """
    ans = dict(answers or {})
    root = Path(root)
    cfg_path = root / "config.yaml"
    res = BuilderResult()
    for rel in ensure_personal_files(root):
        res.actions.append(f"created {rel} from the shipped example (your own copy; it is git-ignored)")
    cfg = load_config(cfg_path)
    when = (now or now_london()).date()
    scripted = ans.get("holdings") is not None
    verify = ans.get("verify", True) is not False
    if not scripted and not interactive:
        res.skipped.append("portfolio builder (nothing to do)")
        return res
    if mi is None and verify:
        mi = _market(root, cfg)
    elif not verify:
        mi = None
    watch = {w.ticker: w for w in cfg.watchlist}

    def say(msg: str = "") -> None:
        out(msg)

    def prompt(text: str, parse: Callable[[str], Any], default: Any = None, retries: int = 5):
        for _ in range(retries):
            try:
                return parse(input_fn(text))
            except (WizardError, BuilderError) as exc:
                say(f"  ✗ {exc}")
        say("  (too many invalid answers — skipping)")
        return default

    # ---- mode -----------------------------------------------------------------------------------------------
    sample = _is_sample(root, cfg)
    if scripted:
        fresh = str(ans.get("builder_mode", "add")).lower().startswith("f")
    else:
        say("\nYour portfolio — add what you actually hold, in any mix of ISA / Lifetime ISA / GIA.")
        say("     Only ticker symbols are looked up online; amounts, costs and balances never leave this computer.")
        if sample:
            say("     (The files currently hold a fictional SAMPLE portfolio.)")
        fresh = bool(prompt("     1) Start fresh (replace the sample)   2) Add to / update my current records   "
                            f"[{'1' if sample else '2'}]: ",
                            lambda t: {"": sample, "1": True, "2": False}.get(t.strip(), None) if t.strip() in ("", "1", "2") else _bad("type 1 or 2"), sample))
        if fresh and not sample and not _yes(input_fn("     This REPLACES your current holdings and accounts (backups are kept as .bak). Continue? [y/N]: ")):
            fresh = False
            say("     Keeping your current records; new entries will be added to them.")
    res.fresh = fresh

    accounts: dict[str, dict[str, Any]] = {} if fresh else {a.id: {"id": a.id, "broker": a.broker, "kind": a.kind, "flexible": a.flexible} for a in cfg.accounts.values()}
    original_ids = set(cfg.accounts)
    drafts: list[HoldingDraft] = []
    cash: dict[str, Decimal] = {}
    checks: dict[str, Any] = {}                       # ticker -> TickerCheck (for names, prices, config entries)
    whole = ans.get("whole_shares")

    def need_account(acct_id: str, wrapper: str | None = None, broker: str = "", flexible: bool = False) -> dict[str, Any]:
        if acct_id in accounts:
            return accounts[acct_id]
        if wrapper is None:
            raise BuilderError(f"unknown account '{acct_id}' — declare it under `accounts` first")
        a = {"id": acct_id, "broker": broker or acct_id, "kind": WRAPPER_KIND[wrapper], "flexible": bool(flexible) and wrapper == "ISA"}
        accounts[acct_id] = a
        res.new_accounts.append(a)
        return a

    def resolve(raw: str, *, auto: bool) -> TickerCheck | None:
        chk = validate_ticker(raw, mi, watch)
        if not chk.ok:
            if auto:
                raise BuilderError(chk.message)
            say(f"     ✗ {chk.message}")
            return None
        if len(chk.alternatives) and chk.ticker and not chk.offline:
            if auto:
                raise BuilderError(f"'{raw}' is ambiguous (matches {chk.ticker} and {', '.join(chk.alternatives)}); give the exact symbol")
            opts = [chk.ticker, *chk.alternatives]
            say(f"     '{raw}' matches more than one listing: " + "  ".join(f"{i}) {o}" for i, o in enumerate(opts, 1)))
            pick = prompt(f"     Which one? [1]: ", lambda t: opts[int(t) - 1] if t.strip().isdigit() and 0 < int(t) <= len(opts) else (opts[0] if not t.strip() else _bad("pick a number from the list")), opts[0])
            chk = validate_ticker(pick, mi, watch)
        say(f"     ✓ {chk.message}")
        if chk.unit_line:
            say(f"       {chk.unit_line}")
        if chk.offline:
            res.warnings.append(f"{chk.ticker}: not verified ({chk.message})")
        if chk.corrected_from and chk.ticker != normalise_user_ticker(chk.corrected_from) and not auto:
            if not _yes(input_fn(f"     Use {chk.ticker} instead of '{chk.corrected_from}'? [Y/n]: ") or "y"):
                return None
        return chk

    def add_holding(acct: dict[str, Any], raw: str, shares: str | None, value: str | None, cost: str | None, *, auto: bool) -> bool:
        chk = resolve(raw, auto=auto)
        if chk is None:
            return False
        checks[chk.ticker] = chk
        wrapper = KIND_WRAPPER.get(acct["kind"], "ISA")
        qty: Decimal | None = None
        note = ""
        px = chk.price_gbp
        if shares is None and value is None and not auto:
            how = prompt("     Enter it as  1) number of shares   2) current £ value  [1]: ", lambda t: {"": 1, "1": 1, "2": 2}.get(t.strip()) or _bad("type 1 or 2"), 1)
            if how == 2:
                value = input_fn("     Current value of this holding in £: ")
            else:
                shares = input_fn("     Number of shares (fractions allowed): ")
        if shares is not None:
            qty = parse_decimal(str(shares), what="number of shares")
        elif value is not None:
            val = parse_decimal(str(value), what="£ value")
            if px is None:
                raise BuilderError(f"can't convert £{val:,.2f} to shares for {chk.ticker}: no live GBP price (enter a share count instead)")
            qty, left = units_from_value(val, px, whole_only=bool(whole))
            note = f"estimated from £{val:,.2f} at £{px:,.2f} on {when.isoformat()}"
            say(f"       ≈ {_fmt_q(qty)} shares at £{px:,.2f}" + (f" (£{left:,.2f} left over: whole shares only)" if whole else ""))
        if qty is None or qty <= 0:
            raise BuilderError("enter a number of shares or a £ value")
        # cost basis: optional in an ISA/LISA, required in a GIA
        c: Decimal | None = None
        raw_cost = cost
        while True:
            if raw_cost is None and not auto:
                hint = ("required for a GIA (needed for Bed & ISA gains; type 'skip' to leave this holding out) — average buy price per share in £: "
                        if wrapper == "GIA" else "optional (Enter to skip; gains inside an ISA are tax-free) — average buy price per share in £: ")
                raw_cost = input_fn(f"     Cost basis, {hint}")
            txt = (raw_cost or "").strip()
            if txt.lower() == "skip" and wrapper == "GIA" and not auto:
                say(f"     – {chk.ticker} left out")
                return False
            try:
                c = parse_decimal(txt, what="price per share")
            except BuilderError as exc:
                if auto:
                    raise
                say(f"  ✗ {exc}")
                raw_cost = None
                continue
            if c is None and wrapper == "GIA":
                if auto:
                    raise BuilderError(f"{chk.ticker} in a GIA needs a cost (avg buy price per share, £) for Bed & ISA gains")
                say("  ✗ a GIA holding needs its cost — type the price, or 'skip' to leave this holding out")
                raw_cost = None
                continue
            if c is not None and (warn := cost_scale_warning(c, px)):
                if auto:
                    raise BuilderError(warn)
                say(f"  ⚠ {warn}")
                if not _yes(input_fn("     Use this cost anyway? [y/N]: ")):
                    raw_cost = None
                    continue
            break
        merge_draft(drafts, HoldingDraft(acct["id"], chk.ticker, qty, c, note, (float(qty) * px) if px else None))
        say(f"     + {acct['id']}: {_fmt_q(qty)} × {chk.ticker}" + (f" @ avg £{c:,.2f}" if c else " (cost unknown)"))
        return True

    # ---- accounts + holdings ------------------------------------------------------------------------------------
    if scripted:
        for a in ans.get("accounts") or []:
            need_account(str(a["id"]), parse_wrapper(a.get("wrapper") or KIND_WRAPPER.get(str(a.get("kind", "")), "ISA")), str(a.get("broker", "")), bool(a.get("flexible")))
        for h in ans["holdings"]:
            acct = need_account(str(h["account"]))
            add_holding(acct, str(h["ticker"]), h.get("shares"), h.get("value"), h.get("cost"), auto=True)
        for a_id, amt in (ans.get("cash") or {}).items():
            need_account(str(a_id))
            cash[str(a_id)] = parse_decimal(str(amt), what="cash amount", positive=False) or Decimal(0)
    else:
        while True:
            say("")
            w = prompt("   Add holdings in which kind of account?  1) ISA  2) Lifetime ISA  3) GIA   (Enter = finished): ",
                       lambda t: None if not t.strip() else parse_wrapper(t), None)
            if w is None:
                break
            want = WRAPPER_KIND[w]
            have = [a["id"] for a in accounts.values() if KIND_WRAPPER.get(a["kind"]) == w]
            say(f"   Existing {w} accounts: {have}" if have else f"   No {w} account yet.")
            name = prompt("   Type its id, or a NEW broker name (e.g. 'Trading 212'): ", lambda t: t.strip() or _bad("enter a name"), None)
            if not name:
                continue
            ex = next((i for i in have if i.lower() == name.lower()), None)
            if ex:
                acct = accounts[ex]
            else:
                new_id = account_id(name, w, accounts)
                flexible = w == "ISA" and _yes(input_fn(f"   Is {new_id} a FLEXIBLE ISA? (ask your provider; a withdrawal can then be replaced the same tax year) [y/N]: "))
                acct = need_account(new_id, w, name, flexible)
                say(f"   → new account {new_id} ({w.lower()}{', flexible' if flexible else ''})")
            say(f"   Holdings in {acct['id']} — Enter on the ticker prompt when done.")
            while True:
                t = input_fn("   Ticker (e.g. VUAG.L, MSFT; Enter = done): ").strip()
                if not t:
                    break
                add_holding(acct, t, None, None, None, auto=False)
            c = prompt(f"   Uninvested cash in {acct['id']} in £ (Enter = none): ", lambda t: parse_decimal(t, what="cash amount", positive=False), None)
            if c:
                cash[acct["id"]] = cash.get(acct["id"], Decimal(0)) + c
    if not drafts and not cash:
        res.skipped.append("portfolio builder (no holdings entered)")
        return res
    if not any(KIND_WRAPPER.get(a["kind"]) == "ISA" for a in accounts.values()) and fresh:
        res.warnings.append("no ISA account was defined; add one before using the allowance tracker")

    # ---- allocation ---------------------------------------------------------------------------------------------
    isa_ids = {a["id"] for a in accounts.values() if a["kind"] in ("SS_ISA", "CASH_ISA", "IFISA", "LISA")}
    values: dict[str, float] = {}
    unpriced: list[str] = []
    for d in drafts:
        if d.account in isa_ids:
            if d.value_gbp is None:
                unpriced.append(d.ticker)
            else:
                values[d.ticker] = values.get(d.ticker, 0.0) + d.value_gbp
    isa_cash = float(sum(c for a, c in cash.items() if a in isa_ids))
    base_targets = {} if fresh else {w.ticker: w.target_weight_pct for w in cfg.watchlist if w.target_weight_pct > 0}
    base_cash = 0.0 if fresh else cfg.cash_target_pct
    targets: dict[str, float] = dict(base_targets)
    cash_pct = base_cash
    isa_tickers = sorted({d.ticker for d in drafts if d.account in isa_ids})
    if scripted:
        spec = ans.get("targets")
        if spec == "current":
            sug, cp = suggest_targets(values, isa_cash)
            targets = {**targets, **sug}
            cash_pct = cp
        elif isinstance(spec, Mapping):
            targets = {**targets, **{str(k): float(v) for k, v in spec.items()}}
            if ans.get("cash_pct") is not None:
                cash_pct = float(ans["cash_pct"])
        if ans.get("remainder_to_cash"):
            cash_pct = round(cash_pct + max(0.0, allocation_status(targets, cash_pct).remainder), 4)
    elif isa_tickers:
        say("\nTarget weights — your share of the ISA that each holding should be (the buy plan steers toward them).")
        total = sum(values.values()) + isa_cash
        for t in isa_tickers:
            say(f"   {t:<10} now {values.get(t, 0) / total * 100:5.1f}%" if total and t in values else f"   {t:<10} now   n/a")
        if total and not unpriced and _yes(input_fn("   Use today's weights as your targets? [Y/n]: ") or "y"):
            sug, cp = suggest_targets(values, isa_cash)
            targets = {**targets, **sug}
            cash_pct = cp
        else:
            while True:
                for t in isa_tickers:
                    cur = f" [{values[t] / total * 100:.1f}]" if total and t in values else ""
                    v = prompt(f"   Target % for {t}{cur}: ", lambda s, t=t: float(parse_decimal(s, what="percentage", positive=False)) if s.strip() else (values.get(t, 0) / total * 100 if total and t in values else 0.0), 0.0)
                    targets[t] = round(float(v), 2)
                    say("   " + allocation_status(targets, cash_pct).line)
                st = allocation_status(targets, cash_pct)
                if st.over:
                    say("   ✗ that's more than 100% — let's go through them again.")
                    targets = dict(base_targets)
                    continue
                break
        st = allocation_status(targets, cash_pct)
        say("\n   " + st.line)
        if st.remainder > 0.005:
            if _yes(input_fn(f"   Assign the remaining {st.remainder:g}% to your cash reserve sleeve? [Y/n]: ") or "y"):
                cash_pct = round(cash_pct + st.remainder, 4)
            else:
                say("   (config.yaml needs targets + cash to total exactly 100% — the remainder goes to cash.)")
                cash_pct = round(cash_pct + st.remainder, 4)
    st = allocation_status(targets, cash_pct)
    if st.over:
        raise BuilderError(f"target weights are over-allocated by {-st.remainder:g}% — they must total 100% with the cash sleeve")
    if st.remainder > 0.005:
        cash_pct = round(cash_pct + st.remainder, 4)                      # unallocated remainder always lands in the cash sleeve
    for t in list(targets):
        if t not in isa_tickers and t not in watch and t not in base_targets:
            targets.pop(t)
    res.targets, res.cash_pct = targets, cash_pct

    if whole is None and not scripted and drafts:
        whole = _yes(input_fn("\n   Do you buy WHOLE shares only (no fractions)? [y/N]: "))

    # ---- commit (config + holdings, all-or-nothing, with .bak) --------------------------------------------------------
    from engine.config_edit import apply_portfolio_setup
    from engine.trade_log import read_books
    used = {d.account for d in drafts} | set(cash)
    holdings_csv = cfg.holdings_csv
    ledger_sample = fresh and _same_as_example(root, cfg.contributions_csv, "contributions.example.csv")
    ledger_accts = set() if ledger_sample else _ledger_accounts(cfg.contributions_csv)          # a REAL ledger is never touched
    drop = [i for i in (original_ids if fresh else set()) if i not in used and i not in ledger_accts]
    kept = [i for i in (original_ids if fresh else set()) if i not in used and i in ledger_accts]
    watch_items = [dict(chk.item) for t, chk in checks.items() if t not in watch and chk.item and t in {d.ticker for d in drafts}]
    snap_cfg = cfg_path.read_bytes()
    snap_hold = holdings_csv.read_bytes() if holdings_csv.exists() else None
    ledger_csv = cfg.contributions_csv
    snap_ledger = ledger_csv.read_bytes() if ledger_csv.exists() else None
    try:
        apply_portfolio_setup(cfg_path, accounts=[a for a in res.new_accounts], watch_items=watch_items, targets=targets, cash_pct=cash_pct,
                              reset_other_targets=fresh, whole_shares_only=bool(whole) if whole is not None else None, remove_accounts=drop)
        fields = ["account", "ticker", "quantity", "avg_cost_gbp", "as_of", "note"]
        if fresh or not holdings_csv.exists():
            rows = draft_rows(drafts, cash, fields, when.isoformat())
        else:
            books = read_books(holdings_csv, cfg.contributions_csv, None)
            fields = books.holdings_fields
            touched = {(d.account, d.ticker) for d in drafts} | {(a, "CASH") for a in cash}
            rows = [r for r in books.holdings if (r.get("account"), r.get("ticker")) not in touched] + draft_rows(drafts, cash, fields, when.isoformat())
        atomic_write_csv(holdings_csv, fields, rows)
        if ledger_sample:
            write_opening_ledger(ledger_csv, [])                  # the fictional sample ledger goes too (the allowance step refills it)
            res.actions.append("sample contributions ledger cleared (kept as .bak)")
    except BaseException:
        if snap_ledger is None:
            ledger_csv.unlink(missing_ok=True)
        else:
            ledger_csv.write_bytes(snap_ledger)
        cfg_path.write_bytes(snap_cfg)
        if snap_hold is None:
            holdings_csv.unlink(missing_ok=True)
        else:
            holdings_csv.write_bytes(snap_hold)
        raise
    res.holdings, res.cash, res.removed_accounts = drafts, cash, drop
    res.actions.append(f"{len(drafts)} holding(s) across {len(used)} account(s) saved to {holdings_csv.name} (previous file kept as .bak)")
    if res.new_accounts:
        res.actions.append("accounts added to config.yaml: " + ", ".join(a["id"] for a in res.new_accounts))
    if drop:
        res.actions.append("sample accounts removed: " + ", ".join(sorted(drop)))
    if kept:
        res.warnings.append("kept sample account(s) " + ", ".join(sorted(kept)) + " because contributions.csv still refers to them")
    res.actions.append("target weights saved; " + allocation_status(targets, cash_pct).line)
    if isa_tickers and not targets and cash_pct >= 99.99:
        res.warnings.append("no target weights were set (usually because live prices were unavailable), so your cash target is 100% and the buy plan will not "
                            "invest anything yet. Set targets in config.yaml, or run the wizard again with an internet connection.")
    else:
        try:
            from engine.config import load_handbook_rules
            from engine.config_edit import set_handbook_cash_reserve
            hbr = load_handbook_rules(cfg.handbook_path).cash
            hb = hbr.reserve_target_pct
            if abs(hb - cash_pct) > 1e-9:
                sync = bool(ans.get("sync_handbook")) if scripted else _yes(input_fn(
                    f"\n   Your handbook's cash rule (R-CSH-01) says {hb:g}%, but your cash target is {cash_pct:g}%. "
                    f"Set the handbook to {cash_pct:g}% so they agree? [Y/n]: ") or "y")
                if sync:
                    set_handbook_cash_reserve(cfg.handbook_path, cash_pct)
                    res.actions.append(f"handbook.md cash.reserve_target_pct {hb:g}% → {cash_pct:g}% to match your cash target (previous file kept as .bak)")
                    if cash_pct > hbr.max_cash_drag_pct:
                        res.warnings.append(f"{cash_pct:g}% is above your handbook's max_cash_drag_pct ({hbr.max_cash_drag_pct:g}%), so rule R-CSH-01 will flag "
                                            "cash as excess until some is invested.")
                else:
                    res.warnings.append(f"your cash target is {cash_pct:g}% but handbook.md says cash.reserve_target_pct {hb:g}% — the buy plan uses {cash_pct:g}%, "
                                        f"rule R-CSH-01 uses {hb:g}%. The handbook was not changed; make them agree (or re-run with --sync-handbook).")
        except (ConfigError, OSError) as exc:
            res.warnings.append(f"could not compare or update the handbook cash reserve: {str(exc)[:140]}")
    if whole is not None:
        res.actions.append("whole-share orders: " + ("on" if whole else "off"))
    say("")
    for a in res.actions:
        say(f"  ✓ {a}")
    for w_ in res.warnings:
        say(f"  ⚠ {w_}")
    return res


def _bad(msg: str):
    raise BuilderError(msg)


def _fmt_q(q: Decimal) -> str:
    return f"{q:f}".rstrip("0").rstrip(".") if "." in f"{q:f}" else f"{q:f}"


def _ledger_accounts(path: Path) -> set[str]:
    try:
        from engine.isa_engine import parse_ledger_csv
        return {e.account for e in parse_ledger_csv(path)}
    except Exception:                                               # noqa: BLE001 - a missing/odd ledger just means nothing to protect
        return set()


# =============================================================================================== CLI
def _split_spec(spec: str, parts: tuple[int, int], what: str) -> list[str]:
    bits = [b.strip() for b in spec.split(":")]
    if not (parts[0] <= len(bits) <= parts[1]) or not all(bits[:parts[0]]):
        raise WizardError(f"{what}: expected {'ACCOUNT:TICKER:AMOUNT[:COST]' if parts[0] == 3 else 'a value like ACCOUNT:AMOUNT'}, got '{spec}'")
    return bits


def builder_answers(a: argparse.Namespace) -> dict[str, Any] | None:
    """Turn the scripted-portfolio flags into ``run_portfolio_builder`` answers (None when none were given)."""
    if not (a.holding or a.holding_value or a.cash or a.account_new):
        return None
    ans: dict[str, Any] = {"holdings": [], "builder_mode": "fresh" if a.fresh else "add", "verify": not a.no_verify}
    for spec in a.holding or []:
        b = _split_spec(spec, (3, 4), "--holding")
        ans["holdings"].append({"account": b[0], "ticker": b[1], "shares": b[2], "cost": b[3] if len(b) > 3 and b[3] else None})
    for spec in a.holding_value or []:
        b = _split_spec(spec, (3, 4), "--holding-value")
        ans["holdings"].append({"account": b[0], "ticker": b[1], "value": b[2], "cost": b[3] if len(b) > 3 and b[3] else None})
    ans["cash"] = {b[0]: b[1] for b in (_split_spec(c, (2, 2), "--cash") for c in a.cash or [])}
    ans["accounts"] = []
    for spec in a.account_new or []:
        b = _split_spec(spec, (3, 4), "--account-new")
        ans["accounts"].append({"id": b[0], "broker": b[1], "wrapper": b[2], "flexible": len(b) > 3 and b[3].lower().startswith("flex")})
    if a.target_current:
        ans["targets"] = "current"
    if a.remainder_to_cash:
        ans["remainder_to_cash"] = True
    if a.whole_shares:
        ans["whole_shares"] = True
    if a.sync_handbook:
        ans["sync_handbook"] = True
    return ans


def launch_terminal(root: Path) -> int:
    """Start the full-screen terminal in the same console and return its exit code."""
    import subprocess
    return subprocess.call([sys.executable, str(Path(root) / "terminal.py")], cwd=str(root))


def main(argv: Sequence[str] | None = None, *, root: Path | None = None, input_fn: Callable[[str], str] = input,
         getpass_fn: Callable[[str], str] = getpass.getpass, out: Callable[[str], None] = print, market: Any | None = None,
         launch_fn: Callable[[Path], int] = launch_terminal, offer_launch: bool | None = None) -> int:
    ensure_utf8_output()
    ap = argparse.ArgumentParser(description="First-run wizard for the UK ISA Command Centre. " + DISCLAIMER)
    ap.add_argument("--non-interactive", action="store_true", help="never prompt; use only the flags below")
    ap.add_argument("--level", choices=EXPERIENCE_LEVELS)
    ap.add_argument("--remaining", help="£ of this tax year's allowance still unused")
    ap.add_argument("--lisa-used", help="£ of the used allowance that went into your LISA")
    ap.add_argument("--account", help="account id (from config.yaml) holding the used allowance")
    ap.add_argument("--monthly", help="£ you plan to invest each month")
    ap.add_argument("--fresh-portfolio", action="store_true", help="empty data/holdings.csv (sample saved as .bak)")
    ap.add_argument("--td-key", help="Twelve Data key (prefer the hidden prompt: command-line args are visible in `ps`)")
    ap.add_argument("--finnhub-key", help="Finnhub key (prefer the hidden prompt)")
    g = ap.add_argument_group("portfolio builder (scripted; amounts never leave this computer, only ticker symbols are looked up)")
    g.add_argument("--account-new", action="append", metavar="ID:BROKER:ISA|LISA|GIA[:flexible]", help="declare an account (repeatable)")
    g.add_argument("--holding", action="append", metavar="ACCOUNT:TICKER:SHARES[:COST]", help="a holding by share count (repeatable); COST = £ per share")
    g.add_argument("--holding-value", action="append", metavar="ACCOUNT:TICKER:£VALUE[:COST]", help="a holding by current £ value (converted at the live price)")
    g.add_argument("--cash", action="append", metavar="ACCOUNT:£AMOUNT", help="uninvested cash in an account (repeatable)")
    g.add_argument("--fresh", action="store_true", help="replace the sample/current portfolio and accounts (backups kept)")
    g.add_argument("--target-current", action="store_true", help="use today's weights as the target weights")
    g.add_argument("--remainder-to-cash", action="store_true", help="assign any unallocated %% to the cash reserve sleeve")
    g.add_argument("--whole-shares", action="store_true", help="the buy planner uses whole shares only")
    g.add_argument("--sync-handbook", action="store_true", help="set the handbook's cash reserve (R-CSH-01) to the cash target chosen here")
    g.add_argument("--no-verify", action="store_true", help="skip live ticker validation (offline use)")
    a = ap.parse_args(argv)
    ans: dict[str, Any] = {}
    for src, dst in (("level", "level"), ("remaining", "remaining"), ("lisa_used", "lisa_used"), ("account", "account"), ("monthly", "monthly"),
                     ("td_key", "td_key"), ("finnhub_key", "fh_key")):
        if getattr(a, src) is not None:
            ans[dst] = getattr(a, src)
    if a.fresh_portfolio:
        ans["fresh_portfolio"] = "y"
    root = root or Path(__file__).resolve().parent
    interactive = not a.non_interactive
    try:
        bans = builder_answers(a)
        built = None
        if bans is not None:                                        # scripted portfolio: build first so later steps see the new accounts
            built = run_portfolio_builder(root, answers=bans, interactive=False, out=out, mi=market)
        elif interactive:
            ensure_personal_files(root)
            cfg0 = load_config(root / "config.yaml")
            sample = _is_sample(root, cfg0)
            yes = input_fn(f"\nEnter your own holdings now (ISA / Lifetime ISA / GIA, live-checked tickers)? [{'Y/n' if sample else 'y/N'}]: ").strip().lower()
            if yes in ("y", "yes") or (yes == "" and sample):
                built = run_portfolio_builder(root, interactive=True, input_fn=input_fn, out=out, mi=market)
        if built is not None and built.holdings:
            ans.setdefault("fresh_portfolio", "n")                  # never wipe holdings the user just entered
        run_wizard(root, answers=ans, interactive=interactive, input_fn=input_fn, getpass_fn=getpass_fn, out=out)
    except (WizardError, ConfigError, BuilderError) as exc:
        print(f"setup failed: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nsetup cancelled — nothing further was changed.", file=sys.stderr)
        return 130
    # the wizard only prepares your files; offer to open the terminal so the first run is one step, not two (interactive terminals only)
    if offer_launch is None:
        offer_launch = bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
    if interactive and offer_launch:
        try:
            if _yes(input_fn("Open the terminal now? [Y/n]: ") or "y"):
                return launch_fn(root)
        except (KeyboardInterrupt, EOFError):
            print("\n(not opening the terminal — run `python terminal.py` whenever you are ready)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
