"""Memory budget: the whole app, with 5Y charts, the stress test and the trade modal in use, stays well under 400 MB (target < 250 MB).

Measured in a fresh subprocess via the kernel's high-water mark (VmHWM), so test-suite memory does not pollute the figure.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HARD_LIMIT_MB = 400
TARGET_MB = 250

SCRIPT = textwrap.dedent('''
    import asyncio, sys, tempfile, pathlib
    sys.path.insert(0, {root!r}); sys.path.insert(0, {tests!r})
    from conftest import build_project
    import terminal
    from engine.desk import Desk

    def kb(key):
        for line in open("/proc/self/status"):
            if line.startswith(key):
                return int(line.split()[1]) / 1024

    async def main():
        proj = build_project(pathlib.Path(tempfile.mkdtemp()) / "p")
        app = terminal.ISATerminal(Desk(proj / "config.yaml", mode="demo"), auto_refresh=False)
        async with app.run_test(size=(180, 52)) as pilot:
            await pilot.pause(2.5)
            for pane in ("2", "3", "4", "5", "1"):
                await pilot.press(pane); await pilot.pause(0.5)
            await pilot.press("3"); await pilot.pause(1.0)
            for rng in ("5Y", "1Y", "1W", "6M", "1M", "5Y"):                 # every timeframe, three chart types, weekly, normalised
                await pilot.click("#tf-" + rng); await pilot.pause(0.3)
                for key in ("g", "g", "g", "w", "w", "n", "n", "v", "v"):
                    await pilot.press(key); await pilot.pause(0.05)
            for _ in range(3):
                await pilot.press("s"); await pilot.pause(0.3)
                await pilot.click("#sp-covid_2020"); await pilot.pause(0.4)
                await pilot.press("escape"); await pilot.pause(0.2)
                await pilot.press("plus"); await pilot.pause(0.3)
                await pilot.press("escape"); await pilot.pause(0.2)
        print("PEAK_MB", round(kb("VmHWM"), 1))
        print("FINAL_MB", round(kb("VmRSS"), 1))

    asyncio.run(main())
''')


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="needs Linux /proc")
def test_peak_memory_stays_inside_the_budget_with_every_view_exercised():
    out = subprocess.run([sys.executable, "-c", SCRIPT.format(root=str(ROOT), tests=str(ROOT / "tests"))], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-1500:]
    vals = dict(line.split() for line in out.stdout.splitlines() if line.startswith(("PEAK_MB", "FINAL_MB")))
    peak, final = float(vals["PEAK_MB"]), float(vals["FINAL_MB"])
    print(f"peak {peak} MB, final {final} MB")
    assert peak < HARD_LIMIT_MB, f"peak RSS {peak} MB exceeds the {HARD_LIMIT_MB} MB budget"
    assert peak < TARGET_MB, f"peak RSS {peak} MB is over the {TARGET_MB} MB target (still under the hard limit)"
