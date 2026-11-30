"""Regression tests for problems that only show up on some platforms or on first contact (``--help``)."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from engine.trade_log import atomic_write

ROOT = Path(__file__).resolve().parent.parent


def test_atomic_write_works_without_os_fchmod(tmp_path, monkeypatch):
    """Windows before Python 3.13 has no ``os.fchmod``; every wizard / trade-modal write used to crash there."""
    monkeypatch.delattr(os, "fchmod", raising=False)
    assert not hasattr(os, "fchmod")
    target = tmp_path / "holdings.csv"
    atomic_write(target, "a,b\n1,2\n")
    assert target.read_text() == "a,b\n1,2\n"
    atomic_write(target, "a,b\n3,4\n")                                   # second write keeps a backup
    assert target.read_text() == "a,b\n3,4\n" and (tmp_path / "holdings.csv.bak").read_text() == "a,b\n1,2\n"
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits are not meaningful on Windows")
def test_secret_file_mode_is_applied_even_without_fchmod(tmp_path, monkeypatch):
    monkeypatch.delattr(os, "fchmod", raising=False)
    env = tmp_path / ".env"
    atomic_write(env, "FINNHUB_API_KEY=fake\n", backup=False, mode=0o600)
    assert stat.S_IMODE(env.stat().st_mode) == 0o600 and not (tmp_path / ".env.bak").exists()


@pytest.mark.parametrize("argv", [["terminal.py", "--help"], ["setup_isa.py", "--help"], ["-m", "engine.broker_import", "--help"]])
def test_every_command_prints_its_help(argv):
    """``setup_isa.py --help`` used to crash: an unescaped ``%`` in an argparse help string."""
    r = subprocess.run([sys.executable, *argv], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-400:]
    assert "usage:" in r.stdout and "Traceback" not in r.stderr
