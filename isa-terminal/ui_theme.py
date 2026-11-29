"""Colours shared by the terminal and its modals (one definition, so they cannot drift apart)."""
BG, PANEL, BORDER = "#0B0E11", "#0F1318", "#2A313A"
AMBER, CYAN, UP, DOWN = "#FF9900", "#00E5FF", "#00D26A", "#FF4D4D"
TEXT, DIM, WHITE = "#D0D6DE", "#6B7683", "#FFFFFF"
TONE = {"head": f"bold {AMBER}", "good": f"bold {UP}", "ok": TEXT, "warn": f"bold {AMBER}", "bad": f"bold {DOWN}", "cool": f"bold {CYAN}", "dim": DIM}
