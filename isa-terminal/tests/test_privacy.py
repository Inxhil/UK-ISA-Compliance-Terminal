"""The privacy split: personal files are git-ignored at any depth, the shipped examples are tracked, a fresh clone runs on the
examples (labelled, read-only), the wizard creates your own copies, and no secret value ever appears in a project file."""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import setup_isa as W
import terminal
from conftest import ROOT
from engine.config import ConfigError, load_config
from engine.config_edit import set_experience_level
from engine.desk import Desk
from engine.trade_log import TradeError, TradeRequest, commit_plan, plan_trade, read_books
from datetime import date
from decimal import Decimal as Dec

GIT = shutil.which("git")
PERSONAL = ["config.yaml", "data/holdings.csv", "data/contributions.csv", "data/trades.csv", "data/journal.csv", ".env", ".env.local"]
SHIPPED = ["config.example.yaml", "data/holdings.example.csv", "data/contributions.example.csv", ".env.example", "reports/.gitkeep", "handbook.md"]


def fresh_clone(dest: Path) -> Path:
    """What a `git clone` gives you: only the shipped files (no personal config/data)."""
    (dest / "data").mkdir(parents=True)
    (dest / "reports").mkdir()
    for rel in ("config.example.yaml", "handbook.md", ".gitignore", ".env.example", "data/holdings.example.csv", "data/contributions.example.csv", "reports/.gitkeep"):
        src = ROOT / rel
        if src.exists():
            shutil.copy(src, dest / rel)
    return dest


def sha(p: Path) -> str:
    return hashlib.sha1(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------ .gitignore
@pytest.mark.skipif(GIT is None, reason="git not installed")
@pytest.mark.parametrize("nested", [False, True], ids=["project-is-the-repo-root", "project-in-isa-terminal-subfolder"])
def test_personal_files_are_ignored_at_any_depth_and_the_examples_are_not(tmp_path, nested):
    repo = tmp_path / "repo"
    proj = repo / "isa-terminal" if nested else repo
    proj.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    shutil.copy(ROOT / ".gitignore", repo / ".gitignore")                  # a repo-root .gitignore must cover a nested project too

    def ignored(rel: str) -> bool:
        return subprocess.run(["git", "check-ignore", "-q", "--", str((proj / rel).relative_to(repo))], cwd=repo).returncode == 0
    for rel in PERSONAL:
        assert ignored(rel), f"{rel} would be committed by `git add .`"
    for rel in ("config.example.yaml", "data/holdings.example.csv", "data/contributions.example.csv", ".env.example", "reports/.gitkeep", "handbook.md"):
        assert not ignored(rel), f"{rel} must stay tracked"
    assert ignored("reports/memo.md") and ignored("config.yaml.bak") and ignored(".cache/x.json") and ignored("data/holdings.csv.bak")


def test_the_shipped_gitignore_lists_every_personal_file_explicitly():
    text = (ROOT / ".gitignore").read_text().splitlines()
    for needle in (".env", "config.yaml", "**/data/holdings.csv", "**/data/contributions.csv", "**/data/trades.csv", "**/data/journal.csv", "!config.example.yaml", "!**/data/*.example.csv"):
        assert needle in text, needle


# ------------------------------------------------------------------------------------------------ a fresh clone
def test_a_fresh_clone_runs_on_the_labelled_examples_and_reports_read_only(tmp_path):
    d = fresh_clone(tmp_path / "clone")
    cfg = load_config(d / "config.yaml")
    assert cfg.read_only and set(cfg.using_examples) == {"config.yaml", "holdings.csv", "contributions.csv"}
    assert cfg.holdings_csv.name == "holdings.example.csv" and len(cfg.watchlist) == 20
    desk = Desk(d / "config.yaml", mode="demo")
    assert desk.read_only and desk.refresh().portfolio.total_gbp > 0


def test_nothing_can_write_into_the_shipped_examples(tmp_path):
    d = fresh_clone(tmp_path / "clone")
    before = {p.name: sha(p) for p in (d / "config.example.yaml", d / "data" / "holdings.example.csv", d / "data" / "contributions.example.csv")}
    with pytest.raises(ConfigError, match="shipped SAMPLE file"):
        set_experience_level(d / "config.example.yaml", "beginner")
    cfg = load_config(d / "config.yaml")
    books = read_books(cfg.holdings_csv, cfg.contributions_csv, cfg.trades_csv)
    plan = plan_trade(TradeRequest("DEPOSIT", "T212_ISA", date(2026, 11, 18), amount_gbp=Dec("10")), books, cfg.accounts, today=date(2026, 11, 18))
    with pytest.raises(TradeError, match="shipped SAMPLE file"):
        commit_plan(plan, holdings_csv=cfg.holdings_csv, contributions_csv=cfg.contributions_csv, trades_csv=cfg.trades_csv, journal_csv=cfg.journal_csv)
    assert {p.name: sha(p) for p in (d / "config.example.yaml", d / "data" / "holdings.example.csv", d / "data" / "contributions.example.csv")} == before
    assert not (d / "data" / "trades.csv").exists() and not (d / "data" / "trades.example.csv").exists()


def test_the_app_shows_a_sample_data_badge_and_does_not_persist_into_the_example(tmp_path):
    d = fresh_clone(tmp_path / "clone")
    before = sha(d / "config.example.yaml")

    async def go():
        app = terminal.ISATerminal(Desk(d / "config.yaml", mode="demo"), auto_refresh=False)
        async with app.run_test(size=(170, 50)) as pilot:
            await pilot.pause(2.5)
            assert "SAMPLE DATA" in str(app.query_one(terminal.StatusBar).content)
            await pilot.press("l"); await pilot.pause(0.4)                                       # cycle the level: in memory only
            assert sha(d / "config.example.yaml") == before and not (d / "config.yaml").exists()
            await pilot.press("plus"); await pilot.pause(0.4)
            s = app.screen
            s.query_one("#tr-amt").value = "10"
            from textual.widgets import Select
            s.query_one("#tr-kind", Select).value = "DEPOSIT"; await pilot.pause(0.2)
            s.query_one("#tr-amt").value = "10"
            await pilot.click("#tr-commit"); await pilot.pause(0.5)
            assert "shipped SAMPLE file" in str(s.query_one("#tr-view").content)
    asyncio.run(go())
    assert sha(d / "config.example.yaml") == before


# ------------------------------------------------------------------------------------------------ the wizard creates your own copies
def test_ensure_personal_files_creates_copies_once_without_the_banner_and_never_overwrites(tmp_path):
    d = fresh_clone(tmp_path / "clone")
    made = W.ensure_personal_files(d)
    assert made == ["config.yaml", "data/holdings.csv", "data/contributions.csv"]
    assert "SHIPPED EXAMPLE" not in (d / "config.yaml").read_text() and (d / "config.yaml").read_text().startswith("# ====")
    assert (d / "data" / "holdings.csv").read_bytes() == (d / "data" / "holdings.example.csv").read_bytes()
    assert not load_config(d / "config.yaml").read_only
    (d / "data" / "holdings.csv").write_text("account,ticker,quantity,avg_cost_gbp,as_of,note\n")
    assert W.ensure_personal_files(d) == [] and (d / "data" / "holdings.csv").read_text().count("\n") == 1


@pytest.mark.skipif(GIT is None, reason="git not installed")
def test_after_the_wizard_writes_real_data_git_sees_nothing_to_commit(tmp_path):
    repo = fresh_clone(tmp_path / "repo")

    def git(*a):
        return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True).stdout
    git("init", "-q"); git("config", "user.email", "t@example.invalid"); git("config", "user.name", "t")
    git("add", "-A"); git("commit", "-qm", "clone")
    assert git("status", "--porcelain") == ""
    rc = W.main(["--non-interactive", "--no-verify", "--fresh", "--account-new", "ME_ISA:Me:ISA", "--holding", "ME_ISA:VUAG.L:5:90", "--cash", "ME_ISA:1234.56",
                 "--target-current", "--level", "beginner", "--remaining", "7000", "--account", "ME_ISA", "--td-key", "tdSECRETKEY0123456789abcdef"],
                root=repo, out=lambda s: None)
    assert rc == 0
    assert (repo / "config.yaml").exists() and "1234.56" in (repo / "data" / "holdings.csv").read_text() and (repo / ".env").exists()
    assert git("status", "--porcelain") == "", "real holdings/config/.env must be invisible to `git add .`"
    tracked = git("ls-files").split()
    assert "config.example.yaml" in tracked and "config.yaml" not in tracked and ".env" not in tracked


# ------------------------------------------------------------------------------------------------ no secret in any project file
def test_no_api_key_value_appears_in_any_project_file():
    env = ROOT / ".env"
    if not env.exists():
        pytest.skip("no .env on this machine")
    vals = [v.strip().strip('"\'').encode() for k, v in (l.split("=", 1) for l in env.read_text().splitlines() if "=" in l and not l.lstrip().startswith("#"))
            if len(v.strip()) >= 8]
    skip = {".venv", "__pycache__", ".pytest_cache", ".cache", ".git", "uk-isa-compliance-terminal"}
    hits = []
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [x for x in dn if x not in skip]
        for f in fn:
            p = Path(dp) / f
            if p.name == ".env" or p.suffix == ".zip":
                continue
            try:
                b = p.read_bytes()
            except OSError:
                continue
            if any(v in b for v in vals):
                hits.append(str(p.relative_to(ROOT)))
    assert hits == []
