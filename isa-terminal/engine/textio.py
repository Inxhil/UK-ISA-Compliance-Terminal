"""Console text encoding: make sure the command-line tools can print their symbols (arrows, ticks, dashes) to any stream.

On Windows a real console handles Unicode, but a redirected or piped stdout (``--doctor > report.txt``, ``| more``, CI logs) uses the
local code page (Windows-1252), which cannot encode ``↳`` or ``✓`` and used to crash the command with ``UnicodeEncodeError``.
"""
from __future__ import annotations

import sys


def ensure_utf8_output() -> None:
    """Re-open stdout/stderr as UTF-8 if they are not already (unencodable characters become ``?`` rather than an error)."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if enc in ("utf8", "utf8sig"):
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
