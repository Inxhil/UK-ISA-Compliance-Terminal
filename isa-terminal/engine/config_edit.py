"""Surgical, comment-preserving edits to config.yaml.

``yaml.dump`` would destroy the comments and hand-tuned layout that make config.yaml readable, so edits here are
line-based: set one key under a top-level mapping, append a watchlist item or an account, set one target weight.
Every write is atomic (``.tmp`` -> ``os.replace``), keeps a ``.bak`` copy, is re-validated with
:func:`engine.config.load_config`, and is rolled back if the result no longer loads.

Each edit is a pure ``lines -> lines`` transformer, so several can be combined into ONE transaction with
:func:`edit_many` (the setup wizard needs this: target weights only sum to 100 once *all* its edits are in).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from engine.config import EXPERIENCE_LEVELS, SLEEVES, VALID_KINDS, ConfigError, load_config, parse_handbook_rules

_TOP_KEY = re.compile(r"^[A-Za-z_][\w-]*\s*:")
Edit = Callable[[list[str]], list[str]]


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


EXAMPLE_MSG = ("{name} is the shipped SAMPLE file and is never edited. Run `python setup_isa.py` to create your own config.yaml and data files first.")


def refuse_example(path: Path) -> None:
    if ".example." in Path(path).name:
        raise ConfigError(EXAMPLE_MSG.format(name=Path(path).name))


def _write_validated(path: Path, lines: list[str]) -> None:
    """Write atomically (with backup), validate by loading, roll back on failure."""
    refuse_example(path)
    backup = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, backup)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines).rstrip("\n") + "\n")
        os.replace(tmp, path)
        load_config(path)                                    # raises ConfigError if we broke something
    except Exception:
        shutil.copy2(backup, path)
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


_RESERVE_LINE = re.compile(r"^(\s*reserve_target_pct:[ \t]*)([0-9]+(?:\.[0-9]+)?)(.*)$", re.M)


def set_handbook_cash_reserve(path: str | Path, pct: float) -> float:
    """Set ``cash.reserve_target_pct`` in handbook.md and return the previous value.

    A single-line, comment-preserving edit (line endings are kept byte for byte). The new text is validated by parsing it BEFORE
    anything is written; the write is atomic and the old file is kept as ``handbook.md.bak``.
    """
    path = Path(path)
    refuse_example(path)
    if not (0.0 <= float(pct) <= 100.0):
        raise ConfigError(f"cash reserve must be between 0 and 100, got {pct:g}")
    text = path.read_bytes().decode("utf-8")
    found = _RESERVE_LINE.findall(text)
    if len(found) != 1:
        raise ConfigError("handbook.md: expected exactly one `reserve_target_pct:` line in the handbook-rules block")
    old = float(found[0][1])
    new_text = _RESERVE_LINE.sub(lambda m: f"{m.group(1)}{float(pct):g}{m.group(3)}", text, count=1)
    if abs(parse_handbook_rules(new_text).cash.reserve_target_pct - float(pct)) > 1e-9:
        raise ConfigError("handbook.md: the edited rules did not parse to the expected value; nothing was written")
    shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(new_text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return old


def edit_many(path: str | Path, *edits: Edit) -> None:
    """Apply several line transformers in order, then validate + write ONCE (all-or-nothing)."""
    path = Path(path)
    lines = _read(path)
    for e in edits:
        lines = e(list(lines))
    _write_validated(path, lines)


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return f"{value:g}" if isinstance(value, float) else str(value)
    return json.dumps(str(value), ensure_ascii=False) if re.search(r"[:#\[\]{},&*!|>'\"%@`]|^\s|\s$", str(value)) else str(value)


# ------------------------------------------------------------------------------------------------ transformers
def e_set_mapping_value(section: str, key: str, value: Any, comment: str | None = None) -> Edit:
    """Set ``section.key`` (a top-level mapping's direct child), preserving everything else, incl. the line's comment."""
    def edit(lines: list[str]) -> list[str]:
        sec = next((i for i, l in enumerate(lines) if re.match(rf"^{re.escape(section)}\s*:\s*(#.*)?$", l)), None)
        if sec is None:
            return lines + ["", f"{section}:", f"  {key}: {_scalar(value)}" + (f"   # {comment}" if comment else "")]
        end = next((i for i in range(sec + 1, len(lines)) if lines[i].strip() and not lines[i].startswith((" ", "\t", "#"))), len(lines))
        pat = re.compile(rf"^(\s+){re.escape(key)}\s*:\s*[^#\n]*?(\s+#.*)?$")
        for i in range(sec + 1, end):
            m = pat.match(lines[i])
            if m:
                lines[i] = f"{m.group(1)}{key}: {_scalar(value)}" + (m.group(2) or "")
                return lines
        last = max([i for i in range(sec + 1, end) if lines[i].strip()] or [sec])
        lines.insert(last + 1, f"  {key}: {_scalar(value)}" + (f"   # {comment}" if comment else ""))
        return lines
    return edit


def e_set_top_scalar(key: str, value: Any, comment: str | None = None, *, at_top: bool = False) -> Edit:
    """Set a top-level scalar such as ``cash_target_pct`` (keeps the trailing comment). ``at_top`` inserts a new key below the
    file's leading comment banner instead of just above ``watchlist:``."""
    def edit(lines: list[str]) -> list[str]:
        pat = re.compile(rf"^{re.escape(key)}\s*:\s*[^#\n]*?(\s+#.*)?$")
        for i, l in enumerate(lines):
            m = pat.match(l)
            if m:
                lines[i] = f"{key}: {_scalar(value)}" + (m.group(1) or "")
                return lines
        new = [f"{key}: {_scalar(value)}" + (f"   # {comment}" if comment else ""), ""]
        if at_top:
            at = next((i for i, l in enumerate(lines) if l.strip() and not l.lstrip().startswith("#")), len(lines))
        else:
            at = next((i for i, l in enumerate(lines) if re.match(r"^watchlist\s*:", l)), len(lines))
        lines[at:at] = new
        return lines
    return edit


def e_ensure_mapping_value(section: str, key: str, value: Any, comment: str | None = None) -> Edit:
    """Like :func:`e_set_mapping_value` but never overwrites: a value the user already set is left alone."""
    setter = e_set_mapping_value(section, key, value, comment)

    def edit(lines: list[str]) -> list[str]:
        sec = next((i for i, l in enumerate(lines) if re.match(rf"^{re.escape(section)}\s*:\s*(#.*)?$", l)), None)
        if sec is not None:
            end = next((i for i in range(sec + 1, len(lines)) if lines[i].strip() and not lines[i].startswith((" ", "\t", "#"))), len(lines))
            if any(re.match(rf"^\s+{re.escape(key)}\s*:", lines[i]) for i in range(sec + 1, end)):
                return lines
        return setter(lines)
    return edit


def e_ensure_block(name: str, block: str) -> Edit:
    """Add a whole top-level block (``name:`` + its indented lines + comments) only if ``name:`` is absent."""
    body = block.strip("\n").splitlines()

    def edit(lines: list[str]) -> list[str]:
        if any(re.match(rf"^{re.escape(name)}\s*:", l) for l in lines):
            return lines
        at = next((i for i, l in enumerate(lines) if re.match(r"^(alerts|cash_target_pct|watchlist)\s*:", l)), len(lines))
        while at > 0 and lines[at - 1].lstrip().startswith("#"):      # keep a section's own comment banner attached to it
            at -= 1
        lines[at:at] = ["", *body, ""]
        return lines
    return edit


def _block_bounds(lines: Sequence[str], ticker: str) -> tuple[int, int] | None:
    """[start, end) of the watchlist item whose ``ticker:`` equals ``ticker`` (block-style items only)."""
    pat = re.compile(rf"^\s{{2}}-\s*ticker:\s*[\"']?{re.escape(ticker)}[\"']?\s*(#.*)?$")
    start = next((i for i, l in enumerate(lines) if pat.match(l)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines))
                if re.match(r"^\s{2}-\s", lines[i]) or (lines[i].strip() and _TOP_KEY.match(lines[i]))), len(lines))
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
        end -= 1                                              # trailing blank/comment lines belong to the gap, not the item
    return start, end


def e_set_target(ticker: str, pct: float) -> Edit:
    """Set one watchlist item's ``target_weight_pct`` (inserting the key if absent)."""
    def edit(lines: list[str]) -> list[str]:
        b = _block_bounds(lines, ticker)
        if b is None:
            raise ConfigError(f"{ticker} is not in the watchlist")
        s, e = b
        pat = re.compile(r"^(\s+)target_weight_pct\s*:\s*[^#\n]*?(\s+#.*)?$")
        for i in range(s + 1, e):
            m = pat.match(lines[i])
            if m:
                lines[i] = f"{m.group(1)}target_weight_pct: {_scalar(float(pct))}" + (m.group(2) or "")
                return lines
        lines.insert(e, f"    target_weight_pct: {_scalar(float(pct))}")
        return lines
    return edit


def _account_line(acc: Mapping[str, Any]) -> str:
    kind = str(acc["kind"])
    if kind not in VALID_KINDS:
        raise ConfigError(f"account kind must be one of {sorted(VALID_KINDS)}, got '{kind}'")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", str(acc["id"])):
        raise ConfigError("account id may contain only letters, digits, '_' and '-' (max 32 chars)")
    return (f"  - {{id: {acc['id']}, broker: {json.dumps(str(acc.get('broker', '')), ensure_ascii=False)}, kind: {kind}, "
            f"flexible: {'true' if acc.get('flexible') else 'false'}}}")


def e_append_account(acc: Mapping[str, Any]) -> Edit:
    new_line = _account_line(acc)                             # validates id/kind eagerly, when the edit is built

    def edit(lines: list[str]) -> list[str]:
        if any(re.search(rf"\bid:\s*{re.escape(str(acc['id']))}\s*[,}}]", l) for l in lines):
            raise ConfigError(f"account {acc['id']} already exists")
        start = next((i for i, l in enumerate(lines) if re.match(r"^accounts\s*:\s*(#.*)?$", l)), None)
        if start is None:
            return lines + ["", "accounts:", new_line]
        end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and _TOP_KEY.match(lines[i])), len(lines))
        last = max([i for i in range(start + 1, end) if lines[i].strip() and not lines[i].lstrip().startswith("#")] or [start])
        lines.insert(last + 1, new_line)
        return lines
    return edit


def e_remove_accounts(ids: Sequence[str]) -> Edit:
    """Delete the listed single-line ``accounts:`` items (comments and every other account are kept)."""
    ids = set(ids)

    def edit(lines: list[str]) -> list[str]:
        start = next((i for i, l in enumerate(lines) if re.match(r"^accounts\s*:\s*(#.*)?$", l)), None)
        if start is None or not ids:
            return lines
        end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and _TOP_KEY.match(lines[i])), len(lines))
        keep = [l for i, l in enumerate(lines[start + 1:end], start + 1)
                if not (re.match(r"^\s*-\s*\{", l) and (m := re.search(r"\bid:\s*([A-Za-z0-9_\-]+)", l)) and m.group(1) in ids)]
        return lines[:start + 1] + keep + lines[end:]
    return edit


def e_append_watch(item: Mapping[str, Any], note: str = "added from the terminal search bar") -> Edit:
    """Append one ticker to ``watchlist:`` (watch-only, target 0%) without touching comments or other items."""
    ticker = str(item["ticker"]).strip()
    sleeve = item.get("sleeve")
    if sleeve is not None and sleeve not in SLEEVES:
        raise ConfigError(f"sleeve must be one of {sorted(SLEEVES)}")
    block = [f"  - ticker: {_scalar(ticker)}", f"    name: {_scalar(item.get('name') or ticker)}", f"    kind: {item.get('kind', 'stock')}"]
    if sleeve:
        block.append(f"    sleeve: {sleeve}")
    block.append("    target_weight_pct: 0")
    for k in ("sector", "isin"):
        if item.get(k):
            block.append(f"    {k}: {_scalar(item[k])}")
    if item.get("ter_pct") is not None:
        block.append(f"    ter_pct: {float(item['ter_pct']):g}")
    if item.get("distribution") in ("acc", "dist"):
        block.append(f"    distribution: {item['distribution']}")

    def edit(lines: list[str]) -> list[str]:
        if _block_bounds(lines, ticker) is not None:
            raise ConfigError(f"{ticker} is already in the watchlist")
        start = next((i for i, l in enumerate(lines) if re.match(r"^watchlist\s*:\s*(#.*)?$", l)), None)
        if start is None:
            lines += ["", "watchlist:"]
            start = len(lines) - 1
        end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and _TOP_KEY.match(lines[i])), len(lines))
        insert_at = max([i for i in range(start + 1, end) if lines[i].strip() and not lines[i].lstrip().startswith("#")] or [start]) + 1
        lines[insert_at:insert_at] = ["", f"  # {note}", *block]
        return lines
    return edit


# ------------------------------------------------------------------------------------------------ one-shot edits
def set_mapping_value(path: str | Path, section: str, key: str, value: Any, comment: str | None = None) -> None:
    edit_many(path, e_set_mapping_value(section, key, value, comment))


def set_experience_level(path: str | Path, level: str) -> None:
    level = level.strip().lower()
    if level not in EXPERIENCE_LEVELS:
        raise ConfigError(f"experience level must be one of {list(EXPERIENCE_LEVELS)}, got '{level}'")
    set_mapping_value(path, "ui", "experience_level", level, "beginner | intermediate | advanced")


def set_monthly_contribution(path: str | Path, gbp: float) -> None:
    if gbp < 0:
        raise ConfigError("monthly contribution must be >= 0")
    set_mapping_value(path, "profile", "monthly_contribution_gbp", float(gbp))


def set_whole_shares_only(path: str | Path, on: bool) -> None:
    """The Buy Planner's whole-share switch. Stored as ``profile.fractional_shares`` (its inverse) - one key, one meaning."""
    set_mapping_value(path, "profile", "fractional_shares", not on, "false => whole-share orders only (the plan then reports leftover cash)")


def append_watch_item(path: str | Path, item: Mapping[str, Any]) -> None:
    """Append one ticker to ``watchlist:`` (watch-only, target 0%) without touching comments or other items."""
    existing = load_config(Path(path))
    ticker = str(item["ticker"]).strip()
    if existing.watch(ticker):
        raise ConfigError(f"{ticker} is already in the watchlist")
    edit_many(path, e_append_watch(item))


def apply_portfolio_setup(path: str | Path, *, accounts: Sequence[Mapping[str, Any]] = (), watch_items: Sequence[Mapping[str, Any]] = (),
                          targets: Mapping[str, float] | None = None, cash_pct: float | None = None,
                          reset_other_targets: bool = False, monthly: float | None = None,
                          whole_shares_only: bool | None = None, remove_accounts: Sequence[str] = ()) -> None:
    """The wizard's single config transaction: new accounts, new tickers, target weights, cash sleeve.

    Everything is applied to the text first and validated once at the end, so a half-finished allocation can never be
    written. ``reset_other_targets`` zeroes every target not named in ``targets`` (a fresh start).
    """
    path = Path(path)
    cur = load_config(path)
    known_acc = set(cur.accounts)
    edits: list[Edit] = [e_append_account(a) for a in accounts if str(a["id"]) not in known_acc]
    if remove_accounts:
        edits.append(e_remove_accounts(remove_accounts))
    known_t = {w.ticker for w in cur.watchlist}
    edits += [e_append_watch(w, "added by the setup wizard") for w in watch_items if str(w["ticker"]) not in known_t]
    tg = {k: float(v) for k, v in (targets or {}).items()}
    if reset_other_targets:
        for w in cur.watchlist:
            if w.ticker not in tg and w.target_weight_pct != 0:
                tg[w.ticker] = 0.0
    edits += [e_set_target(t, v) for t, v in tg.items()]
    if cash_pct is not None:
        edits.append(e_set_top_scalar("cash_target_pct", float(cash_pct)))
    if monthly is not None:
        edits.append(e_set_mapping_value("profile", "monthly_contribution_gbp", float(monthly)))
    if whole_shares_only is not None:
        edits.append(e_set_mapping_value("profile", "fractional_shares", not whole_shares_only))
    edit_many(path, *edits)


# ------------------------------------------------------------------------------------------------ suggestions
_TRUST = re.compile(r"\b(investment\s+trust|trust|investment\s+co(mpany)?)\b", re.I)


def suggest_watch_item(ticker: str, *, name: str | None, quote_type: str | None, sector: str | None,
                       currency: str | None, ter_pct: float | None = None) -> dict[str, Any]:
    """Best-effort config entry for an ad-hoc ticker. Conservative: unknown => plain stock, watch-only (0%)."""
    t = ticker.upper()
    uk = t.endswith(".L")
    qt = (quote_type or "").upper()
    nm = name or t
    if qt in ("ETF", "ETP", "MUTUALFUND") or re.search(r"\b(UCITS|ETF|ETP)\b", nm, re.I):
        kind = "etf"
    elif uk and _TRUST.search(nm):
        kind = "trust"
    else:
        kind = "stock"
    sleeve = {"etf": "core_etf", "trust": "trust"}.get(kind, "uk_div" if uk else "global_stock")
    item: dict[str, Any] = {"ticker": t, "name": nm, "kind": kind, "sleeve": sleeve}
    if sector and kind == "stock":
        item["sector"] = sector
    if ter_pct is not None and kind != "stock":
        item["ter_pct"] = ter_pct
    return item
