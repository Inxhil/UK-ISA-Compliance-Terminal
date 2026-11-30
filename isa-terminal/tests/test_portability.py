"""Regression tests for problems that only show up on some platforms or on first contact (``--help``)."""
from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
import types
from pathlib import Path
from unittest import mock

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


def test_broker_csv_saved_in_windows_1252_is_read(tmp_path):
    """Excel's "CSV (Comma delimited)" on Windows stores the pound sign as the single byte 0xA3, which is not valid UTF-8."""
    from engine.broker_import import _csv_rows
    p = tmp_path / "hl.csv"
    p.write_bytes("Trade date,Description,Value (\u00a3)\n07/04/2026,Test fund,\"-2,750.00\"\n".encode("cp1252"))
    headers, rows = _csv_rows(p)
    assert headers == ["Trade date", "Description", "Value (\u00a3)"] and rows[0]["Description"] == "Test fund"


def test_broker_csv_in_an_unknown_encoding_is_refused_clearly(tmp_path):
    from engine.broker_import import BrokerImportError, _csv_rows
    p = tmp_path / "bad.csv"
    p.write_bytes(b"a,b\n\x81,\x8d\n")                          # 0x81 and 0x8d are undefined in Windows-1252 and invalid in UTF-8
    with pytest.raises(BrokerImportError, match="text encoding"):
        _csv_rows(p)


def test_a_failed_pragma_never_leaks_the_database_handle(tmp_path):
    """Windows cannot move aside a corrupt database that is still open, so ``_connect`` must close it before re-raising."""
    from engine.barstore import BarStore
    fake = mock.MagicMock()
    fake.execute.side_effect = sqlite3.DatabaseError("file is not a database")
    store = BarStore.__new__(BarStore)
    store.path = tmp_path / "bars.sqlite3"
    with mock.patch("engine.barstore.sqlite3.connect", return_value=fake):
        with pytest.raises(sqlite3.DatabaseError):
            store._connect()
    fake.close.assert_called_once()


def test_doctor_does_not_nag_about_posix_modes_on_windows(tmp_path, monkeypatch):
    from engine import doctor
    (tmp_path / ".env").write_text("FINNHUB_API_KEY=fake\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "os", types.SimpleNamespace(name="nt"))
    found = doctor.check_env(tmp_path)
    assert any(c.level == doctor.INFO and "not checked on Windows" in c.title for c in found)
    assert not any(c.level == doctor.WARN for c in found)


@pytest.mark.parametrize("argv", [["terminal.py", "--doctor", "--config", "config.example.yaml"], ["terminal.py", "--demo", "--snapshot"]])
def test_commands_survive_a_windows_1252_stdout(argv):
    """A redirected or piped stdout on Windows uses Windows-1252, which cannot encode arrows and ticks: this used to crash."""
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    r = subprocess.run([sys.executable, *argv], cwd=ROOT, capture_output=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-400:]
    assert b"Traceback" not in r.stderr and len(r.stdout) > 100


def test_set_handbook_cash_reserve_is_a_single_validated_comment_preserving_edit(tmp_path):
    from engine.config import load_handbook_rules
    from engine.config_edit import set_handbook_cash_reserve
    src = (ROOT / "handbook.md").read_bytes().replace(b"\n", b"\r\n")                # Windows line endings survive
    hb = tmp_path / "handbook.md"
    hb.write_bytes(src)
    assert set_handbook_cash_reserve(hb, 8.5) == 5.0
    after = hb.read_bytes()
    assert load_handbook_rules(hb).cash.reserve_target_pct == 8.5 and (tmp_path / "handbook.md.bak").read_bytes() == src
    assert after.count(b"\r\n") == src.count(b"\r\n") and len(after.splitlines()) == len(src.splitlines())        # nothing else moved
    assert b"max_cash_drag_pct: 8" in after


def test_set_handbook_cash_reserve_refuses_bad_input_and_example_files(tmp_path):
    from engine.config import ConfigError
    from engine.config_edit import set_handbook_cash_reserve
    hb = tmp_path / "handbook.md"
    hb.write_bytes((ROOT / "handbook.md").read_bytes())
    with pytest.raises(ConfigError):
        set_handbook_cash_reserve(hb, 150)
    with pytest.raises(ConfigError):
        set_handbook_cash_reserve(hb.with_name("handbook.example.md"), 5)
    assert hb.read_bytes() == (ROOT / "handbook.md").read_bytes() and not (tmp_path / "handbook.md.bak").exists()


def test_a_handbook_with_windows_line_endings_is_read_not_silently_replaced_by_defaults():
    """CRLF line endings made the rules block unmatchable, so the parser quietly used the defaults instead of the user's numbers."""
    from engine.config import parse_handbook_rules
    text = (ROOT / "handbook.md").read_text(encoding="utf-8").replace("max_single_position_pct: 15", "max_single_position_pct: 11")
    assert parse_handbook_rules(text).position.max_single_position_pct == 11
    assert parse_handbook_rules(text.replace("\n", "\r\n")).position.max_single_position_pct == 11
    assert parse_handbook_rules(text.replace("\n", "\r")).position.max_single_position_pct == 11


def test_redact_hides_amounts_and_the_home_folder(monkeypatch):
    from pathlib import PureWindowsPath
    from engine.doctor import redact
    assert redact("used £12,500.00 of £20,000, cash £ 1,234.5 and £5") == "used £••• of £•••, cash £••• and £•••"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: PureWindowsPath("C:/Users/Alice")))
    assert redact(r"cache at C:\Users\Alice\proj\.cache and C:/Users/Alice/proj") == r"cache at ~\proj\.cache and ~/proj"


def test_doctor_share_is_safe_to_paste_and_share_needs_doctor():
    r = subprocess.run([sys.executable, "terminal.py", "--doctor", "--share", "--config", "config.example.yaml"], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    assert r.returncode == 0 and "safe to paste" in r.stdout and "£•••" in r.stdout
    import re
    assert not re.search(r"£\s?[0-9]", r.stdout) and str(Path.home()) not in r.stdout
    bad = subprocess.run([sys.executable, "terminal.py", "--share"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert bad.returncode == 2 and "--share only works together with --doctor" in bad.stderr
