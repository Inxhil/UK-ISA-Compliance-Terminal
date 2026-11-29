"""Modal screens: the Macro Shock Simulator (``s``) and the Quick Trade logger (``+``).

Both are thin: parsing and arithmetic live in :mod:`engine.stress_test` / :mod:`engine.trade_log` (pure, unit-tested). Navigation is
the same everywhere: ``Tab``/``Shift+Tab`` move between fields, ``Esc`` closes without doing anything.
Wording follows the experience level and is always phrased as a rule evaluation, never as an instruction.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Callable

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, DataTable, Input, Select, Static

from engine import trade_log as tl
from engine.literacy import stress_view
from engine.stress_test import Scenario, StressInputError, known_sectors, parse_pct, parse_sector_text, run_stress
from ui_theme import AMBER, BORDER, CYAN, DIM, DOWN, PANEL, TEXT, TONE, UP, WHITE

MODAL_CSS = f"""
{{cls}} {{ align: center middle; }}
{{cls}} > Vertical.box {{ width: 118; max-width: 98%; height: auto; max-height: 96%; background: {PANEL}; border: round {AMBER}; padding: 0 1; }}
{{cls}} .title {{ height: 1; color: {AMBER}; text-style: bold; }}
{{cls}} .row {{ height: 3; }}
{{cls}} .row Input, {{cls}} .row Select {{ width: 1fr; }}
{{cls}} .lbl {{ width: auto; padding: 1 1 0 0; color: {DIM}; }}
{{cls}} Button {{ min-width: 12; margin-right: 1; }}
{{cls}} Button.on {{ background: {AMBER}; color: black; text-style: bold; }}
{{cls}} #out {{ height: auto; min-height: 3; max-height: 14; }}
"""


def _lines(lines: list[tuple[str, str]]) -> Text:
    t = Text()
    for tone, txt in lines:
        t.append(txt + "\n", style=TONE.get(tone, TEXT))
    return t


# =============================================================================================== Macro Shock Simulator
class StressScreen(ModalScreen[None]):
    DEFAULT_CSS = MODAL_CSS.replace("{cls}", "StressScreen") + "\nStressScreen #st-table { height: auto; max-height: 14; margin-top: 1; }\nStressScreen #st-sec { width: 2fr; }"
    BINDINGS = [Binding("escape", "dismiss", "Close")]

    def __init__(self, state, level: str) -> None:
        super().__init__()
        self.st, self.level = state, level
        self.sectors = known_sectors(state.config)
        self.result = None

    def compose(self) -> ComposeResult:
        with Vertical(classes="box"):
            yield Static(Text("MACRO SHOCK SIMULATOR — what would the handbook's rules say if…", style=f"bold {AMBER}"), classes="title")
            with Horizontal(classes="row", id="st-presets"):
                for p in self.st.config.stress_presets:
                    yield Button(p.name, id=f"sp-{p.id}", name=p.id)
                yield Button("Custom", id="sp-custom", name="custom", classes="on")
            with Horizontal(classes="row"):
                yield Static("Market %", classes="lbl")
                yield Input(placeholder="-20", id="st-mkt")
                yield Static("GBP/USD %", classes="lbl")
                yield Input(placeholder="-15 (sterling falls)", id="st-fx")
                yield Static("Sectors", classes="lbl")
                yield Input(placeholder="Technology -25, Energy -10", id="st-sec")
                yield Button("Run", id="st-run", variant="primary")
            with VerticalScroll(id="out"):
                yield Static(Text("Pick a preset or type your own shocks, then Run. Esc closes.", style=DIM), id="st-view")
            yield DataTable(id="st-table", cursor_type="row")

    def on_mount(self) -> None:
        self.query_one("#st-mkt", Input).focus()
        self.query_one("#st-table", DataTable).display = False
        if not self.st.config.stress_presets:
            self.query_one("#st-view", Static).update(Text("No presets in config.yaml (stress.presets) — custom shocks still work. Run `python -m engine.migrate` to add them.", style=DIM))

    @on(Button.Pressed, "#st-presets Button")
    def _preset(self, ev: Button.Pressed) -> None:
        for b in self.query("#st-presets Button"):
            b.set_class(b is ev.button, "on")
        pid = ev.button.name
        p = next((x for x in self.st.config.stress_presets if x.id == pid), None)
        if p is None:                                               # Custom: leave the fields as they are
            return
        self.query_one("#st-mkt", Input).value = f"{p.market_pct:g}"
        self.query_one("#st-fx", Input).value = f"{p.gbpusd_pct:g}"
        self.query_one("#st-sec", Input).value = ", ".join(f"{k} {v:g}" for k, v in p.sectors.items())
        self._run(p.name, p.id, p.note)

    @on(Button.Pressed, "#st-run")
    @on(Input.Submitted)
    def _go(self, _ev: Any) -> None:
        self._run("Custom", None, "")

    def _run(self, name: str, preset_id: str | None, note: str) -> None:
        view = self.query_one("#st-view", Static)
        try:
            sectors, warns = parse_sector_text(self.query_one("#st-sec", Input).value, self.sectors)
            sc = Scenario(name, parse_pct(self.query_one("#st-mkt", Input).value), sectors, parse_pct(self.query_one("#st-fx", Input).value), preset_id, note).validate()
            res = run_stress(self.st.portfolio, sc, rules=self.st.rules, config=self.st.config, snaps=self.st.snaps, quotes=self.st.quotes, today=self.st.now.date())
        except StressInputError as exc:
            view.update(Text(f"✗ {exc}", style=f"bold {DOWN}"))
            return
        self.result = res
        lines = stress_view(res, self.level, self.st.rules)
        if note and self.level != "beginner":
            lines.insert(1, ("dim", note))
        lines += [("warn", f"⚠ {w}") for w in warns]
        if self.st.data_label == "DEMO":
            lines.insert(0, ("bad", "DEMO DATA — prices and betas are synthetic; this result is not meaningful."))
        view.update(_lines(lines))
        self._table(res)

    def _table(self, res) -> None:
        t = self.query_one("#st-table", DataTable)
        t.clear(columns=True)
        if self.level == "beginner":
            t.display = False
            return
        t.display = True
        t.styles.height = min(14, len(res.holdings) + 2)            # fit the rows (a bare `auto` left a block of dead space below them)
        adv = self.level == "advanced"
        pc = lambda x: Text(f"{x * 100:+.1f}%", style=UP if x > 0.0005 else DOWN if x < -0.0005 else DIM)
        t.add_columns("Holding", "Value £", *(["β", "Mkt", "Sector", "FX"] if adv else []), "Change", "Δ £", "Weight after", *(["vs target"] if adv else []))
        for h in sorted(res.holdings, key=lambda h: h.delta_gbp):
            row = [h.ticker, f"{h.value_before:,.0f}"]
            if adv:
                row += [f"{h.beta:.2f}{'*' if h.beta_assumed else ''}", pc(h.r_market), pc(h.r_sector), pc(h.r_fx) if h.usd_weight is not None else Text("n/a", style=DIM)]
            row += [pc(h.r_total), Text(f"{h.delta_gbp:+,.0f}", style=UP if h.delta_gbp > 0 else DOWN), f"{h.weight_after * 100:.1f}%"]
            if adv:
                row.append("—" if h.drift_pp is None else f"{h.drift_pp:+.1f}pp")
            t.add_row(*row)


# =============================================================================================== Quick trade logger
KIND_LABEL = {"BUY": "Buy", "SELL": "Sell", "DEPOSIT": "Deposit", "WITHDRAW": "Withdraw"}


class TradeScreen(ModalScreen[bool]):
    """Log a buy / sell / deposit / withdrawal. Nothing is written until you press Log it; the preview shows exactly what changes."""
    DEFAULT_CSS = MODAL_CSS.replace("{cls}", "TradeScreen")
    BINDINGS = [Binding("escape", "cancel", "Close")]

    def __init__(self, state, *, ticker: str | None = None, today: date | None = None) -> None:
        super().__init__()
        self.st, self.hint, self.today = state, ticker or "", today or state.now.date()
        self.plan = None
        self._view_text = Text()

    def compose(self) -> ComposeResult:
        cfg = self.st.config
        accts = [(f"{a.id} · {a.kind}", a.id) for a in cfg.accounts.values()] or [("(no accounts — add one in config.yaml)", "")]
        px = ""
        q = self.st.quotes.get(self.hint)
        if q is not None and q.price_gbp is not None and self.st.data_label in ("LIVE", "STALE"):
            px = f"{q.price_gbp:.4f}".rstrip("0").rstrip(".")
        with Vertical(classes="box"):
            yield Static(Text("QUICK TRADE — log it in holdings.csv / contributions.csv (atomic, with .bak backups)", style=f"bold {AMBER}"), classes="title")
            with Horizontal(classes="row"):
                yield Select([(v, k) for k, v in KIND_LABEL.items()], value="BUY", allow_blank=False, id="tr-kind")
                yield Select(accts, value=accts[0][1], allow_blank=False, id="tr-acct")
                yield Input(value=self.today.isoformat(), id="tr-date", placeholder="date YYYY-MM-DD")
            with Horizontal(classes="row", id="row-sec"):
                yield Input(value=self.hint, placeholder="ticker", id="tr-ticker")
                yield Input(placeholder="shares", id="tr-qty", type="number")
                yield Input(value=px, placeholder="£ per share (pounds, not pence)", id="tr-px")
                yield Input(placeholder="fees £ (optional)", id="tr-fees")
            with Horizontal(classes="row", id="row-cash"):
                yield Input(placeholder="amount £", id="tr-amt")
            with Horizontal(classes="row"):
                yield Input(placeholder="reason (one line — handbook §1.7)", id="tr-reason")
                yield Input(placeholder="rule: R-REB-01 / §2 / discretionary", id="tr-rule")
                yield Input(placeholder="note (optional)", id="tr-note")
            with Horizontal(classes="row"):
                yield Checkbox("Adjust the account's cash", True, id="tr-cash")
                yield Checkbox("I understand — log it even though it breaches", False, id="tr-breach")
                yield Button("Preview", id="tr-preview")
                yield Button("Log it", id="tr-commit", variant="primary")
                yield Button("Cancel", id="tr-cancel")
            with VerticalScroll(id="out"):
                yield Static(Text("Preview first: it shows the exact change. Esc cancels.", style=DIM), id="tr-view")

    def on_mount(self) -> None:
        self.query_one("#tr-breach").display = False
        self._kind_changed()
        self.query_one("#tr-ticker" if not self.hint else "#tr-qty", Input).focus()

    @on(Select.Changed, "#tr-kind")
    def _kind_changed(self, _ev: Any = None) -> None:
        cash = self.query_one("#tr-kind", Select).value in ("DEPOSIT", "WITHDRAW")
        self.query_one("#row-sec").display = not cash
        self.query_one("#row-cash").display = cash

    def action_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#tr-cancel")
    def _cancel(self, _ev: Any) -> None:
        self.dismiss(False)

    # ---- building the request ----------------------------------------------------------------------------------
    def _request(self) -> tl.TradeRequest:
        g = lambda i: self.query_one(i, Input).value.strip()
        kind = str(self.query_one("#tr-kind", Select).value)
        try:
            when = date.fromisoformat(g("#tr-date"))
        except ValueError:
            raise tl.TradeError("date must look like 2026-11-18") from None
        common = dict(kind=kind, account=str(self.query_one("#tr-acct", Select).value), when=when, note=g("#tr-note"), reason=g("#tr-reason"), rule=g("#tr-rule"),
                      adjust_cash=self.query_one("#tr-cash", Checkbox).value, confirm_breach=self.query_one("#tr-breach", Checkbox).value)
        if kind in ("DEPOSIT", "WITHDRAW"):
            return tl.TradeRequest(amount_gbp=tl.D(g("#tr-amt") or "0"), **common)
        return tl.TradeRequest(ticker=g("#tr-ticker").upper(), quantity=tl.D(g("#tr-qty") or "0"), price_gbp=tl.D(g("#tr-px") or "0"),
                               fees_gbp=tl.D(g("#tr-fees") or "0"), **common)

    def _make_plan(self):
        req = self._request()
        cfg = self.st.config
        books = tl.read_books(cfg.holdings_csv, cfg.contributions_csv, cfg.trades_csv)
        q = self.st.quotes.get(req.ticker or "")
        last = q.price_gbp if (q is not None and self.st.data_label in ("LIVE", "STALE")) else None
        return tl.plan_trade(req, books, cfg.accounts, today=self.today, last_price_gbp=last)

    def _show(self, plan=None, error: str | None = None) -> None:
        v = self.query_one("#tr-view", Static)
        if error:
            v.update(Text(f"✗ {error}", style=f"bold {DOWN}"))
            return
        t = Text()
        for ln in plan.preview:
            t.append(f"• {ln}\n", style=TEXT)
        for w in plan.warnings:
            t.append(f"⚠ {w}\n", style=f"bold {DOWN if 'BREACH' in w else AMBER}")
        if plan.realised_gain_gbp is not None:
            t.append("GIA sale: record the gain in config.yaml → cgt.realised_gains_ytd_gbp yourself (handbook §8); it is not changed here.\n", style=DIM)
        if not plan.journal_row:
            t.append("No reason entered: nothing will be added to journal.csv (handbook §1.7 asks for one line).\n", style=DIM)
        v.update(t)
        self._view_text = t
        self.query_one("#tr-breach").display = plan.breach

    @on(Button.Pressed, "#tr-preview")
    def _preview(self, _ev: Any = None) -> None:
        try:
            self.plan = self._make_plan()
        except (tl.TradeError, ValueError) as exc:
            self.plan = None
            self._show(error=str(exc))
            return
        self._show(self.plan)

    @on(Button.Pressed, "#tr-commit")
    def _commit(self, _ev: Any = None) -> None:
        try:
            plan = self._make_plan()                                 # re-plan from the files as they are NOW
            self.plan = plan
            if plan.breach and not plan.request.confirm_breach:
                self._show(plan)
                self.query_one("#tr-view", Static).update(self._view_text + Text("\n✗ tick 'I understand' to log a breach. Nothing was written.", style=f"bold {DOWN}"))
                return
            cfg = self.st.config
            res = tl.commit_plan(plan, holdings_csv=cfg.holdings_csv, contributions_csv=cfg.contributions_csv, trades_csv=cfg.trades_csv, journal_csv=cfg.journal_csv)
        except (tl.TradeError, ValueError, OSError) as exc:
            self._show(error=str(exc))
            return
        self.app.notify("Logged: " + plan.preview[0] + f"  ·  {len(res.written)} file(s) updated, backups kept as .bak", timeout=8)
        self.dismiss(True)
