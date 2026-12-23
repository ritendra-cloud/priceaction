"""`zones`: stocks in the LuxAlgo discount (or premium) zone, from the last completed bar.

    NSE DISCOUNT ZONES  |  Fri 4 Dec 2026  |  nifty500  |  478 stocks scanned
    Discount 38 | Lower half 141 | Equilibrium 20 | Upper half 187 | Premium 52

No new SMC calculations: everything comes from pa_scanner/engine/smc.py (LuxAlgo
trailing top/bottom, biases, structure events, order blocks, equal lows, sweeps)
and pa_scanner/engine/order_blocks.py (wugamlo), as computed by the scan
(pa_scanner.ratings.stock_features). The data update, liquidity filters and
"setup today" come from pa_scanner.scanner.scan itself. Nothing is written to
the paper journal.

    pos%  = (close - trailing bottom) / (trailing top - trailing bottom) * 100
    zone  = Discount pos <= 5 (LuxAlgo's discount band) | Lower half 5 < pos < 47.5
            | Equilibrium 47.5..52.5 | Upper half 52.5 < pos < 95 | Premium pos >= 95

Split (discount side; premium is the mirror):
    A "turning up"    the LATEST internal structure event is bullish (CHoCH up or
                      BOS up) and at most 20 sessions old (pa_scanner.ratings.turning)
    B "still falling" everything else (an old bullish swing bias is not enough)
STRUCTURE shows the latest internal event and, when it points the other way,
the swing bias: "int CHoCH up 4d | swing down".
"""

from __future__ import annotations

import datetime as dt
import logging
import math

import pandas as pd

from pa_scanner import ratings
from pa_scanner.engine import footprints
from pa_scanner.engine.setups import SETUP_NAMES
from pa_scanner.engine.smc import smc_features
from pa_scanner.terminal import BOLD, DIM, GREEN, RED, RESET, fmt_inr, stock

LOGGER = logging.getLogger(__name__)

ZONES = ("Discount", "Lower half", "Equilibrium", "Upper half", "Premium")
CHOICES = ("discount", "discount-band", "premium", "premium-band")
TURN_BARS = ratings.TURN_BARS        # "turning": latest internal event, at most 20 sessions old
SOURCES = (("LuxAlgo swing", "swing_{side}_ob_"), ("LuxAlgo internal", "internal_{side}_ob_"),
           ("wugamlo", "w_{side}_ob_"))
COLUMNS = ["#", "STOCK", "CLOSE", "POS%", "ZONE", "RANGE (bottom - top)", "TO BOTTOM", "TO EQ",
           "STRUCTURE", "BULL OB", "SETUP TODAY"]
FOOTER = {True: "Discount means cheap relative to the recent swing range, not a buy signal. "
                "Wait for a setup (run scan) or a structure turn.",
          False: "Premium means expensive relative to the recent swing range, not a sell signal. "
                 "Wait for a setup (run scan) or a structure turn."}


# ---- one stock ---------------------------------------------------------------------------

def zone_label(pos: float) -> str:
    """pos in percent of the range (0 = trailing bottom, 100 = trailing top)."""
    if pos is None or math.isnan(pos):
        return ""
    if pos <= 5:
        return "Discount"
    if pos < 47.5:
        return "Lower half"
    if pos <= 52.5:
        return "Equilibrium"
    if pos < 95:
        return "Upper half"
    return "Premium"


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def _event(name, bars) -> str:
    """'CHOCH_UP', 4 -> 'CHoCH up 4d'."""
    if not name or _nan(bars):
        return ""
    text = str(name).replace("CHOCH", "CHoCH").replace("_UP", " up").replace("_DN", " down")
    return f"{text} {int(bars)}d"


def _turned(last: dict, long: bool) -> int | None:
    """Bars since the most recent CHoCH up (down for premium), swing or internal; None if none."""
    want = "CHOCH_UP" if long else "CHOCH_DN"
    found = [last[f"bars_since_{k}_event"] for k in ("swing", "internal")
             if last.get(f"last_{k}_event") == want and not _nan(last.get(f"bars_since_{k}_event"))]
    return int(min(found)) if found else None


def _nearest_ob(last: dict, side: str) -> dict | None:
    best = None
    for name, pattern in SOURCES:
        p = pattern.format(side=side)
        top, bottom, dist = last.get(p + "top"), last.get(p + "bottom"), last.get(p + "distance_atr")
        if _nan(top) or _nan(bottom):
            continue
        dist = 0.0 if bool(last.get(p + "inside_now")) else (float("inf") if _nan(dist) else float(dist))
        if best is None or dist < best["distance_atr"]:
            touches = last.get(p + "touches")
            best = dict(source=name, top=float(top), bottom=float(bottom), distance_atr=dist,
                        inside=dist == 0.0, fresh=not _nan(touches) and touches <= 1)
    return best


def zone_row(symbol: str, last: dict, setup: dict | None = None) -> dict | None:
    """Every column for one stock from its last-bar features (``last``: column -> value,
    the columns of ratings.stock_features). None without a trailing range."""
    top, bottom, close = last.get("trailing_top"), last.get("trailing_bottom"), last.get("close")
    if _nan(top) or _nan(bottom) or _nan(close) or not top > bottom:
        return None
    pos = (close - bottom) / (top - bottom) * 100
    eq = (top + bottom) / 2
    swing, internal = int(last.get("swing_bias") or 0), int(last.get("internal_bias") or 0)
    sw_event = _event(last.get("last_swing_event"), last.get("bars_since_swing_event"))
    in_event = _event(last.get("last_internal_event"), last.get("bars_since_internal_event"))
    sw_bars, in_bars = last.get("bars_since_swing_event"), last.get("bars_since_internal_event")
    in_dir = ratings.event_direction(last.get("last_internal_event"))
    if in_event:
        structure = f"int {in_event}"
        if swing and swing != in_dir:
            structure += f" | swing {'up' if swing == 1 else 'down'}"
    else:
        structure = f"swing {sw_event}" if sw_event else ""
    row = dict(symbol=stock(symbol), close=float(close), pos=pos, zone=zone_label(pos),
               bottom=float(bottom), top=float(top), equilibrium=eq,
               to_bottom=(bottom - close) / close * 100, to_top=(top - close) / close * 100,
               to_eq=(eq - close) / close * 100,
               swing_bias=swing, internal_bias=internal,
               swing_event=sw_event, internal_event=in_event, structure=structure,
               internal_dir=in_dir, internal_bars=float("nan") if _nan(in_bars) else float(in_bars),
               choch_up_bars=_turned(last, True), choch_down_bars=_turned(last, False),
               bottom_strength=last.get("bottom_strength") or "", top_strength=last.get("top_strength") or "")
    for side in ("bull", "bear"):
        ob = _nearest_ob(last, side)
        row.update({f"{side}_ob_source": ob["source"] if ob else "",
                    f"{side}_ob_top": ob["top"] if ob else float("nan"),
                    f"{side}_ob_bottom": ob["bottom"] if ob else float("nan"),
                    f"{side}_ob_distance_atr": ob["distance_atr"] if ob else float("nan"),
                    f"{side}_ob_inside": bool(ob and ob["inside"]),
                    f"{side}_ob_fresh": bool(ob and ob["fresh"])})
    eql, eqh = last.get("eql"), last.get("eqh")
    row.update(eql=float(eql) if not _nan(eql) and eql < close else float("nan"),
               eqh=float(eqh) if not _nan(eqh) and eqh > close else float("nan"),
               sweep_low=bool(last.get("liquidity_sweep_low")), sweep_high=bool(last.get("liquidity_sweep_high")))
    for side in ("buy", "sell"):
        s = (setup or {}).get(side)
        row[f"{side}_setup"] = SETUP_NAMES.get(s["setup"], s["setup"]) if s else ""
        row[f"{side}_total"] = s["total"] if s else float("nan")
    row.update({k: v for k, v in last.items() if str(k).startswith("p_")})      # provisional ZONE levels
    return row


def turning(row, long: bool = True) -> bool:
    """Group A: the latest internal structure event is up (down for premium) and at most
    TURN_BARS sessions old: the same rule as pa_scanner.ratings.turning."""
    want = 1 if long else -1
    return row["internal_dir"] == want and not _nan(row["internal_bars"]) and row["internal_bars"] <= TURN_BARS


def select(rows: pd.DataFrame, zone: str = "discount") -> tuple[pd.DataFrame, pd.DataFrame]:
    """(A turning, B still going) for ``zone``, deepest first (discount: lowest pos%;
    premium: highest)."""
    long = zone.startswith("discount")
    wanted = {"discount": ("Discount", "Lower half"), "discount-band": ("Discount",),
              "premium": ("Premium", "Upper half"), "premium-band": ("Premium",)}[zone]
    if rows.empty:
        return rows, rows
    rows = rows[rows["zone"].isin(wanted)].sort_values(["pos", "symbol"], ascending=[long, True], kind="stable")
    mask = rows.apply(lambda r: turning(r, long), axis=1).astype(bool) if len(rows) else pd.Series([], dtype=bool)
    return rows[mask], rows[~mask]


# ---- text -------------------------------------------------------------------------------

def _pct(x: float) -> str:
    return "-" if _nan(x) else f"{x:+.1f}%"


def _ob_cell(row, long: bool) -> str:
    side = "bull" if long else "bear"
    source = row[f"{side}_ob_source"]
    if not source:
        return "-"
    short = source.replace("LuxAlgo ", "")
    if row[f"{side}_ob_inside"]:
        return f"inside ({short})"
    return f"{row[f'{side}_ob_distance_atr']:.1f} ATR ({short})"


def _setup_cell(row, long: bool) -> str:
    side = "buy" if long else "sell"
    name = row[f"{side}_setup"]
    return f"{name} {int(row[f'{side}_total'])}/30" if name else "-"


def cells(n: int, row, long: bool = True) -> list[str]:
    return [str(n), row["symbol"], fmt_inr(row["close"]), f"{row['pos']:.0f}%", row["zone"],
            f"{fmt_inr(row['bottom'])} - {fmt_inr(row['top'])}",
            _pct(row["to_bottom"] if long else row["to_top"]), _pct(row["to_eq"]),
            row["structure"] or "-", _ob_cell(row, long), _setup_cell(row, long)]


def _ago(event: str) -> str:
    """'CHoCH up 19d' -> 'CHoCH up 19 days ago'."""
    head, _, bars = event.rpartition(" ")
    n = bars[:-1]
    if not (head and n.isdigit()):
        return event
    return f"{head} today" if n == "0" else f"{head} {n} day{'s' if n != '1' else ''} ago"


def explain(row, long: bool = True) -> str:
    """One plain-English line for --details."""
    pos = row["pos"]
    parts = [f"Price is in the bottom {max(pos, 0):.0f}% of its range" if long
             else f"Price is in the top {max(100 - pos, 0):.0f}% of its range"]
    want, word = (1, "up") if long else (-1, "down")
    swing = {1: "up", -1: "down"}.get(row["swing_bias"], "not set yet")
    event = _ago(row["internal_event"]) or "none yet"
    if turning(row, long):
        choch = row["internal_event"].startswith("CHoCH")
        n = int(row["internal_bars"])
        when = "today" if n == 0 else f"{n} day{'s' if n != 1 else ''} ago"
        parts.append(f"structure {'turned' if choch else 'broke'} {word} {when} "
                     f"(internal {'CHoCH' if choch else 'BOS'}); swing structure is {swing}")
    elif row["internal_dir"] == want:
        parts.append(f"the last internal break was {word} but old (internal {event}); swing structure is {swing}")
    else:
        parts.append(f"structure is still {'down' if long else 'up'} (latest internal {event}); "
                     f"swing structure is {swing}")
    strength = row["bottom_strength" if long else "top_strength"]
    if strength:
        parts.append(f"the range {'low' if long else 'high'} is {strength}")
    side, kind = ("bull", "bullish") if long else ("bear", "bearish")
    if row[f"{side}_ob_source"]:
        fresh = "fresh " if row[f"{side}_ob_fresh"] else ""
        if row[f"{side}_ob_inside"]:
            parts.append(f"it is inside a {fresh}{kind} order block ({row[f'{side}_ob_source']})")
        else:
            parts.append(f"the nearest {fresh}{kind} order block is {row[f'{side}_ob_distance_atr']:.1f} ATR away "
                         f"({row[f'{side}_ob_source']}, {fmt_inr(row[f'{side}_ob_bottom'])} - "
                         f"{fmt_inr(row[f'{side}_ob_top'])})")
    else:
        parts.append(f"no unmitigated {kind} order block nearby")
    level = row["eql" if long else "eqh"]
    swept = row["sweep_low" if long else "sweep_high"]
    name = "equal lows" if long else "equal highs"
    if swept and not _nan(level):
        parts.append(f"a sweep of {name} at {fmt_inr(level)} was reclaimed")
    elif swept:
        parts.append(f"a sweep of the swing {'low' if long else 'high'} was reclaimed")
    elif not _nan(level):
        parts.append(f"{name} at {fmt_inr(level)} {'below' if long else 'above'} are liquidity a move may take first")
    side = "buy" if long else "sell"
    if row[f"{side}_setup"]:
        parts.append(f"a {row[f'{side}_setup']} setup fires today ({int(row[f'{side}_total'])}/30)")
    return "; ".join(parts) + "."


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def table(rows: pd.DataFrame, long: bool = True, details: bool = False, color: bool = False,
          marks: dict[str, str] | None = None) -> list[str]:
    """``marks``: stock -> text added at the end of its line."""
    header = list(COLUMNS)
    if not long:
        header[6], header[9], header[10] = "TO TOP", "BEAR OB", "SETUP TODAY"
    body = [cells(n, row, long) for n, (_, row) in enumerate(rows.iterrows(), 1)]
    widths = [max(len(r[k]) for r in [header, *body]) for k in range(len(header))]
    right = {0, 2, 3, 6, 7}

    def line(cs):
        return "  ".join(c.rjust(w) if k in right else c.ljust(w) for k, (c, w) in enumerate(zip(cs, widths))).rstrip()

    out = [_paint(line(header), BOLD, color)]
    for cs, (_, row) in zip(body, rows.iterrows()):
        mark = (marks or {}).get(row["symbol"])
        out.append(line(cs) + (f"  {mark}" if mark else ""))
        if details:
            out.append(_paint("    " + explain(row, long), DIM, color))
    return out


def render(rows: pd.DataFrame, session: dt.date, universe: str, scanned: int, zone: str = "discount",
           top: int = 25, falling: bool = False, details: bool = False, color: bool = False) -> str:
    long = zone.startswith("discount")
    counts = rows["zone"].value_counts() if not rows.empty else pd.Series(dtype=int)
    out = [_paint(f"NSE {'DISCOUNT' if long else 'PREMIUM'} ZONES  |  {session:%a} {session.day} {session:%b %Y}  |  "
                  f"{universe}  |  {fmt_inr(scanned, 0)} stocks scanned", BOLD, color),
           " | ".join(f"{z} {int(counts.get(z, 0))}" for z in ZONES)
           + f"   (LuxAlgo swing range; zone = {zone})"]
    a, b = select(rows, zone)
    sections = [("A", a, "Discount + turning up" if long else "Premium + turning down", GREEN if long else RED)]
    for key, part, title, code in sections:
        out += ["", _paint(f"{key}) {title}: {len(part)} stock{'s' if len(part) != 1 else ''}", BOLD + code, color)]
        if not part.empty:
            out += table(part.head(top), long, details, color)
            if len(part) > top:
                out.append(f"   {len(part) - top} more: --top {len(part)}")
    still = "still falling" if long else "still rising"
    if falling:
        out += ["", _paint(f"B) {'Discount' if long else 'Premium'}, {still}: {len(b)} stock{'s' if len(b) != 1 else ''}",
                           BOLD, color)]
        if not b.empty:
            out += table(b.head(top), long, details, color)
            if len(b) > top:
                out.append(f"   {len(b) - top} more: --top {len(b)}")
    else:
        out += ["", f"B: {len(b)} stock{'s' if len(b) != 1 else ''} {still}, use --falling to list them."]
    out += ["", FOOTER[long]]
    return "\n".join(out)


# ---- run --------------------------------------------------------------------------------

def last_values(F: dict) -> dict:
    return {k: (v[-1] if len(v) else float("nan")) for k, v in F.items()}


class _StockView:
    """scan's ``on_stock``: (last values, early accumulation row or None, today's events or
    None) of one stock. Picklable, so it can run in a scan worker, which sets ``store``."""

    def __init__(self, settings, swing_size, early_cfg, levels_cfg, mine: set[str], store=None):
        self.settings, self.swing_size, self.early_cfg = settings, swing_size, early_cfg
        self.levels_cfg, self.mine, self.store = levels_cfg, mine, store
        self._index: dict[str, pd.Series | None] = {}

    def __getstate__(self) -> dict:
        return {**self.__dict__, "store": None, "_index": {}}

    def index_close(self):
        if "close" not in self._index:          # loaded on first use: after the scan's update
            try:
                from pa_scanner.data.store import MASTER_INDEX, DailyStore
                self._index["close"] = (self.store or DailyStore()).load(MASTER_INDEX)["close"]
            except Exception:
                self._index["close"] = None
        return self._index["close"]

    def __call__(self, symbol, prepared, features) -> tuple[dict, dict | None, dict | None]:
        from pa_scanner import curated, provisional, watch_plan
        from pa_scanner.engine import band_cloud
        tick, F, row, ev = self.settings.tick, features[0], None, None
        if self.early_cfg is not None:
            try:
                row = footprints.latest(symbol, prepared, F, self.index_close(), self.early_cfg, tick)
            except Exception as exc:                # one bad stock must not stop the scan
                LOGGER.debug("%s footprints failed: %s", symbol, exc)
        if symbol in self.mine:
            try:
                band = band_cloud.features(prepared, self.settings.band_ema_set, mtf=False)
                found = curated.events(prepared, F, band)
                found["levels"] = provisional.event_levels(prepared, F, band, found, tick, cfg=self.levels_cfg)
                found["plan"] = watch_plan.plan(prepared, F, tick, cfg=self.levels_cfg)
                ev = found
            except Exception as exc:                # one bad stock must not stop the scan
                LOGGER.debug("%s events failed: %s", symbol, exc)
        last = last_values(F)
        try:
            last.update(provisional.flat(provisional.zone_levels(prepared, F, tick, cfg=self.levels_cfg)))
        except Exception as exc:                    # one bad stock must not stop the scan
            LOGGER.debug("%s provisional zone levels failed: %s", symbol, exc)
        if self.swing_size != ratings.SWING_SIZE:      # same engine, another swing length
            smc = smc_features(prepared, swing_size=self.swing_size, internal_size=ratings.INTERNAL_SIZE)
            last.update(smc.iloc[-1].to_dict())
        return last, row, ev


def collect(settings, swing_size: int = ratings.SWING_SIZE, early_cfg: dict | None = None,
            events_for: list[str] | None = None, levels_cfg: dict | None = None,
            **scan_kwargs) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run the scan (no backtest) and build one zone row per eligible stock.
    Returns (zone rows, scan candidates). With ``early_cfg`` (config [footprints]) the
    early accumulation rows of every eligible stock with a stage go to
    ``candidates.attrs["early"]`` (engine/footprints.latest). The curated symbols
    (``always``, see scanner.scan) also get today's events in
    ``candidates.attrs["curated_events"]`` ({symbol: pa_scanner.curated.events}, with
    "levels": the provisional EVENT levels, pa_scanner/provisional.py, and "plan": the
    watch plan, pa_scanner/watch_plan.py); ``events_for``
    names other symbols for that (`pa stock`). Every zone row carries the provisional ZONE
    levels as p_* columns. ``levels_cfg``: config [levels] for the provisional levels' check
    (pa_scanner/levels.py; defaults if None)."""
    from pa_scanner.scanner import scan

    lasts: dict[str, dict] = {}
    early: list[dict] = []
    happened: dict[str, dict] = {}

    def on_result(symbol, value):
        last, row, ev = value
        lasts[symbol] = last
        if row is not None:
            early.append(row)
        if ev is not None:
            happened[symbol] = ev

    on_stock = _StockView(settings, swing_size, early_cfg, levels_cfg,
                          set(scan_kwargs.get("always") or []) | set(events_for or []), scan_kwargs.get("store"))
    scan_kwargs.setdefault("backtest", False)
    candidates, _ = scan(settings, on_stock=on_stock, on_result=on_result, **scan_kwargs)
    setups = today_setups(candidates)
    rows = [zone_row(s, last, setups.get(stock(s))) for s, last in lasts.items()]
    if early_cfg is not None:
        candidates.attrs["early"] = early
    candidates.attrs["curated_events"] = happened
    out = pd.DataFrame([r for r in rows if r is not None])
    out.attrs.update(candidates.attrs)
    return out, candidates


def today_setups(candidates: pd.DataFrame) -> dict[str, dict]:
    """{stock: {'buy': best buy row, 'sell': best sell row}} for signals on the scan session,
    enabled setups only, best = highest TOTAL."""
    out: dict[str, dict] = {}
    if candidates.empty:
        return out
    enabled = ~candidates["disabled"].astype(bool) if "disabled" in candidates else True
    rows = candidates[(candidates["signal_date"].astype(str) == str(candidates.attrs.get("session"))) & enabled]
    for _, r in rows.sort_values("total", ascending=False, kind="stable").iterrows():
        side = "buy" if r["side"] == "BUY" else "sell"
        out.setdefault(stock(r["symbol"]), {}).setdefault(side, {"setup": r["setup"], "total": r["total"]})
    return out
