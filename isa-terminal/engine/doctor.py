"""``python terminal.py --doctor`` / ``python -m engine.doctor``: an offline health check of the project's own files.

Read-only and network-free. It reports (OK / INFO / WARN / FAIL), with a one-line fix for each problem, and exits non-zero
on any FAIL, so it is usable in CI and in a pre-commit hook. It never prints a key, a holding, a balance or a path outside
the project: only names, counts and verdicts.

Checks: Python version · config.yaml loads and is on the current schema · handbook rules parse (and the §2 tolerance is
machine-readable) · the cash-sleeve numbers agree · holdings / contributions parse and the ISA ledger has no breach · fund
data freshness (R-DAT-01) · ``.env`` mode and which key NAMES are set · personal files are git-ignored and not tracked ·
cache / bar-store / breaker health.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Sequence

from engine import __version__
from engine.config import SCHEMA_VERSION, ConfigError, load_config, load_handbook_rules
from engine.freshness import stale_funds

OK, INFO, WARN, FAIL = "OK", "INFO", "WARN", "FAIL"
KEY_NAMES = ("TWELVEDATA_API_KEY", "FINNHUB_API_KEY")
PERSONAL = (".env", "config.yaml", "data/holdings.csv", "data/contributions.csv", "data/trades.csv", "data/journal.csv")


@dataclass(frozen=True)
class Check:
    level: str
    area: str
    title: str
    fix: str = ""


def _run_git(root: Path, *args: str) -> tuple[int, str] | None:
    if shutil.which("git") is None:
        return None
    try:
        p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=8)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def check_privacy(root: Path) -> list[Check]:
    top = _run_git(root, "rev-parse", "--show-toplevel")
    if top is None or top[0] != 0:
        return [Check(INFO, "privacy", "not inside a git repository (or git is not installed): ignore/tracking checks skipped")]
    out: list[Check] = []
    for rel in PERSONAL:
        tracked = _run_git(root, "ls-files", "--error-unmatch", "--", rel)
        ignored = _run_git(root, "check-ignore", "-q", "--", rel)
        if tracked and tracked[0] == 0:
            out.append(Check(FAIL, "privacy", f"{rel} is TRACKED by git: it would be published with the repository",
                             f"git rm --cached {rel}   (then add it to .gitignore and commit)"))
        elif ignored and ignored[0] == 0:
            out.append(Check(OK, "privacy", f"{rel} is git-ignored"))
        else:
            out.append(Check(WARN, "privacy", f"{rel} is not git-ignored: `git add .` would stage it", f"add `{Path(rel).name}` to .gitignore"))
    return out


def check_env(root: Path) -> list[Check]:
    p = root / ".env"
    if not p.exists():
        return [Check(INFO, "keys", "no .env file: running keyless (yfinance + Bank of England only)", "optional: python setup_isa.py adds keys with a hidden prompt")]
    out: list[Check] = []
    if os.name == "nt":                                            # POSIX mode bits are not meaningful on Windows
        out.append(Check(INFO, "keys", ".env permissions are not checked on Windows (the file relies on your user profile's permissions)",
                         "keep the folder out of shared or synced locations"))
    else:
        mode = stat.S_IMODE(p.stat().st_mode)
        out.append(Check(OK, "keys", ".env permissions are owner-only") if mode & 0o077 == 0 else
                   Check(WARN, "keys", f".env is readable by other users (mode {mode:o})", "chmod 600 .env"))
    names = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            names[k.strip()] = bool(v.strip().strip('"').strip("'"))
    for k in KEY_NAMES:
        out.append(Check(OK if names.get(k) else INFO, "keys", f"{k}: {'set' if names.get(k) else 'not set (optional)'}"))
    return out


def check_project(root: str | Path | None = None, *, today: date | None = None) -> list[Check]:
    root = Path(root) if root else Path(__file__).resolve().parent.parent
    today = today or date.today()
    out: list[Check] = []
    out.append(Check(OK if sys.version_info >= (3, 11) else FAIL, "python", f"Python {sys.version_info.major}.{sys.version_info.minor} (need 3.11+)"))
    cfg_path = root / "config.yaml"
    if not cfg_path.exists():
        alt = root / "config.example.yaml"
        out.append(Check(WARN, "config", "no config.yaml" + (" (the shipped example is used, labelled as such)" if alt.exists() else ""),
                         "python setup_isa.py creates one"))
        cfg_path = alt if alt.exists() else cfg_path
    try:
        cfg = load_config(cfg_path)
    except (ConfigError, OSError) as exc:
        return out + [Check(FAIL, "config", f"{cfg_path.name} does not load: {str(exc)[:160]}", "fix the line named above (a .bak of the last good copy may exist)")]
    out.append(Check(OK, "config", f"{cfg_path.name} loads: {len(cfg.watchlist)} tickers, {len(cfg.accounts)} accounts, schema {cfg.schema_version}"))
    if cfg.schema_version < SCHEMA_VERSION:
        out.append(Check(WARN, "config", f"config is schema {cfg.schema_version}, current is {SCHEMA_VERSION}", "python -m engine.migrate   (keeps comments, writes a .bak)"))
    try:
        rules = load_handbook_rules(cfg.handbook_path)
    except (ConfigError, OSError) as exc:
        return out + [Check(FAIL, "handbook", f"handbook rules do not parse: {str(exc)[:160]}", "keep the ```yaml handbook-rules block valid YAML")]
    out.append(Check(OK, "handbook", "handbook rules parse"))
    if rules.risk.max_drawdown_pct is None:
        out.append(Check(WARN, "handbook", "no risk.max_drawdown_pct: the Macro Shock Simulator cannot test your §2 tolerance",
                         "add `risk: {max_drawdown_pct: 35}` (your own number) to the handbook-rules block"))
    if abs(rules.cash.reserve_target_pct - cfg.cash_target_pct) > 1e-9:
        out.append(Check(WARN, "handbook", f"cash sleeve differs: handbook cash.reserve_target_pct {rules.cash.reserve_target_pct:g}% vs config cash_target_pct "
                         f"{cfg.cash_target_pct:g}% (the buy plan uses the config value, rule R-CSH-01 the handbook value)", "make them the same number"))
    if not cfg.stress_presets:
        out.append(Check(INFO, "stress", "no stress presets configured (custom shocks still work)"))
    # ---- files
    try:
        from engine.isa_engine import AccountSpec, compute_isa_status, parse_ledger_csv
        from engine.portfolio import load_holdings_csv
        holdings = load_holdings_csv(cfg.holdings_csv, cfg.accounts)
        ledger = parse_ledger_csv(cfg.contributions_csv)
        out.append(Check(OK, "data", f"holdings.csv: {len(holdings)} rows; contributions.csv: {len(ledger)} rows"))
        unknown = sorted({h.ticker for h in holdings if h.ticker != "CASH" and cfg.watch(h.ticker) is None})
        if unknown:
            out.append(Check(INFO, "data", f"held but not in the watchlist (no targets/sector data): {', '.join(unknown)}", "add them to config.yaml (or use the search bar's Save)"))
        blank = [h.ticker for h in holdings if h.ticker != "CASH" and h.avg_cost_gbp is None]
        if blank:
            out.append(Check(INFO, "data", f"{len(blank)} holding(s) have no cost basis (fine inside an ISA; P&L shows them as unknown)"))
        specs = {a.id: AccountSpec(a.id, a.kind, a.flexible, a.broker) for a in cfg.accounts.values()}
        st = compute_isa_status(ledger, specs, as_of=today)
        out.append(Check(FAIL, "tax", f"CRITICAL: ISA over-subscription (allowance breach £{st.breach:,.2f}, LISA breach £{st.lisa_breach:,.2f})", "contact the provider; see handbook §7")
                   if st.has_breach else Check(OK, "tax", f"{st.tax_year.label}: £{st.net_used:,.2f} of £{st.limit:,.0f} used, no breach"))
        stale = stale_funds(cfg, [h.ticker for h in holdings if h.ticker != "CASH"], today, rules.freshness.max_age_days)
        out.append(Check(WARN, "data", "fund factsheet data is stale or undated for: " + ", ".join(s.ticker for s in stale) + " (R-DAT-01)",
                         "re-check the factsheet and set factsheet_as_of") if stale else Check(OK, "data", "fund factsheet data is within the freshness limit"))
    except Exception as exc:                                         # noqa: BLE001 - every parse error is the user's file, reported plainly
        out.append(Check(FAIL, "data", f"data files do not parse: {str(exc)[:200]}", "fix the line named above"))
    # ---- cache
    cache = cfg.cache_dir
    try:
        cache.mkdir(parents=True, exist_ok=True)
        probe = cache / ".doctor-probe"
        probe.write_text("x")
        probe.unlink()
        out.append(Check(OK, "cache", "cache directory is writable"))
    except OSError:
        out.append(Check(FAIL, "cache", "cache directory is not writable", "check permissions on the cache_dir in config.yaml"))
    legacy = list(cache.glob("hist_*.json")) if cache.exists() else []
    if legacy:
        mb = sum(f.stat().st_size for f in legacy) / 1e6
        out.append(Check(INFO, "cache", f"{len(legacy)} unused v0.2 history files ({mb:.1f} MB)", "safe to delete: rm .cache/hist_*.json"))
    db = cache / "bars.sqlite3"
    if db.exists():
        from engine.barstore import BarStore
        s = BarStore(db).stats()
        out.append(Check(OK, "cache", f"bar store: {s['series']} series, {s['bars']:,} bars, {s['bytes'] / 1e6:.1f} MB"))
    try:
        from engine.breaker import BreakerBoard
        for b in BreakerBoard(cache / "breakers.json").open_breakers():
            out.append(Check(INFO, "feed", f"{b.name} is cooling down ({b.reason}, {b.clock} left)"))
    except Exception:                                                # noqa: BLE001
        pass
    return out + check_env(root) + check_privacy(root)


MARK = {OK: "[ OK ]", INFO: "[info]", WARN: "[WARN]", FAIL: "[FAIL]"}


_AMOUNT = re.compile(r"£\s?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?")


def redact(text: str) -> str:
    """Hide pound amounts and the user's home folder (it contains their account name) so a report is safe to paste publicly."""
    text = _AMOUNT.sub("£•••", text)
    home = str(Path.home())
    for variant in {home, home.replace("\\", "/")}:
        if len(variant) > 3:
            text = text.replace(variant, "~")
    return text


def format_report(checks: Sequence[Check], *, share: bool = False) -> str:
    """The doctor report. ``share=True`` adds an environment line and hides amounts and your home folder (safe for a bug report)."""
    report = _format_report(checks)
    if not share:
        return report
    head, _, rest = report.partition("\n")
    env = f"{platform.platform()} · Python {platform.python_version()}"
    return redact(f"{head}\n(amounts and your home folder are hidden: safe to paste into a bug report)\n{env}\n{rest}")


def diagnostics(root: Path | None = None, *, feed: str | None = None, level: str | None = None) -> str:
    """Privacy-safe text for a bug report: the shared doctor report plus the current data-feed state and experience level."""
    extra = [f"feed: {feed}"] if feed else []
    if level:
        extra.append(f"level: {level}")
    body = format_report(check_project(root), share=True)
    return body if not extra else body + "\n\n" + "\n".join(extra)


def _format_report(checks: Sequence[Check]) -> str:
    lines = [f"UK ISA Command Centre v{__version__} — doctor (offline, read-only)", ""]
    for c in checks:
        lines.append(f"{MARK[c.level]} {c.area:<8} {c.title}")
        if c.fix and c.level in (WARN, FAIL, INFO):
            lines.append(f"{'':16}↳ {c.fix}")
    n = {k: sum(1 for c in checks if c.level == k) for k in (OK, INFO, WARN, FAIL)}
    lines += ["", f"{n[OK]} ok · {n[INFO]} info · {n[WARN]} warnings · {n[FAIL]} failures"]
    return "\n".join(lines)


def exit_code(checks: Sequence[Check]) -> int:
    return 1 if any(c.level == FAIL for c in checks) else 0


def main(argv: Sequence[str] | None = None, *, share: bool = False) -> int:
    root = Path(argv[0]) if argv else None
    checks = check_project(root)
    print(format_report(checks, share=share))
    return exit_code(checks)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
