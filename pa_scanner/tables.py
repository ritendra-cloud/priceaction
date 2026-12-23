"""`pa`: the shortlist view, one compact table per module.

    NSE DAILY | data Tue 8 Dec 2026 | orders Wed 9 Dec | 993 scanned | 3 missing (A, B, C)
    Not proven to make money: shortlist only, check the chart.
    ---- 0. MY CURATED STOCKS (12) ----                   your list (pa_scanner/curated.py), see below
    ---- 1. PRICE ACTION + SMC SETUPS (15 of 30) ----     Brooks setups and smc_ob, by TOTAL
    ---- 2. EARLY ACCUMULATION (15 of 28) ----            TRIGGER first, then WATCH, by ACCUM
    ---- 3. BAND + CLOUD PULLBACKS (4) ----               by TREND
    ---- 4. DISCOUNT ZONES, TURNING UP (15 of 40) ----    deepest first (zones group A)
    ---- 5. JOURNAL ----                                  2 lines
    Detail: pa stock SYMBOL | record: pa take/skip SYMBOL

Sections 1-3, one line per stock (at most LINE_WIDTH characters):
    #  STOCK  ENTRY  SL  SL%  T1  T2  T3  SCORE  REASON  FLAGS  ALSO
ENTRY is the buy-stop price; a WATCH row shows its alert level with a trailing "a".
SCORE: section 1 TOTAL/30, section 2 stage letter + ACCUM (T8 = TRIGGER, ACCUM 8;
W6 = WATCH), section 3 TREND/20 (see trend_score). REASON (max 40 characters) and
FLAGS (max 30) are short tags; tags that do not fit are dropped from the end.
ALSO lists the other sections (1-4) the stock is in, counting every row of a section,
not only the rows shown.

Rows outside their setup's rule (a band + cloud stop more than 8% away, an early
accumulation stop more than 8% away or under the 20-day low) are shown, flagged
("wide SL", "SL=20d low") and sorted after the other rows of their section.

Section 0, MY CURATED STOCKS (``curated_rows``): one row per stock of your list with
anything today: a row in sections 1-4 or a NEW event on the last bar (CHoCH / BOS up,
band turned green, cloud breakout, EQL swept, tapped a bull OB; curated.events).
    #  STOCK  THEME  NOTE  WHAT  ENTRY  SL  SL%  T1  T2  T3  SCORE  REASON  FLAGS
THEME is the stock's theme group, short form (pa_scanner/themes.py); NOTE (from the
list) is left out when no stock shown has one (THEME too). WHAT is the strongest signal, SETUP (section 1) > TRIGGER (2) > PULLBACK (3) > WATCH (2)
> ZONE (4) > EVENT; ENTRY..T3, SCORE and FLAGS come from that signal (blank prices for
ZONE / EVENT). REASON starts with the signal's first tag, then the stock's other signals
("+trigger T7", "+discount 8%", "+CHoCH up today"), then the signal's other tags. FLAGS
adds the list's Style as "SME" (sme_high_risk) or "new listing" (recent_listing), "BSE" (BSE data), "BSE history" (NSE data with the BSE bars from before the NSE
listing in front) and "new listing" (fewer than 250 bars: setup stats come from the
whole universe). Sorted by WHAT, rows inside their rule first, then score; every row
unless config [curated] max_rows > 0. Above the table: curated stocks without the
session's bar, too new (< 60 bars) or not found (with the reason), then "Themes
active today: <group> N of M, ..." (top 6 by active share); below it: "Quiet today: N of M
curated" and up to 3 "Near:" lines (closest to a watch level or the cloud top, within 5%).
Curated stocks are not repeated in sections 1-4 (sells and falling zones excepted, where they
get a "*" after the name).

LEVEL CHECK (pa_scanner/levels.py, config [levels]): every row with levels is checked
(``sections``). A row that fails is hidden from its table, and the section ends with one dim
line "hidden 23 invalid rows (close below SL 17, SL too wide 4, entry too far 2) - pa stock
SYMBOL for detail"; T3 beyond 5R is capped ("T3 capped"); SL% between 8 and 12 adds "wide SL".
Provisional levels (section 0 ZONE / EVENT, section 4) that fail show as empty levels
("no valid levels"). Section 2 hides WATCH rows unless config [early] show_watch = true
("+ 91 WATCH rows hidden ..."); section 0 shows your stocks' WATCH rows unless [curated]
show_watch = false. A stock in sections 1 and 2 keeps ONE row, in the section with the
smaller SL% (ties: section 1); ALSO names the other. Curated stocks are shown in section 0
only (with an ALSO column), not again in sections 1-4. ALSO counts valid, visible-kind rows
of every section, before that de-duplication.
TODAY'S FOCUS (pa_scanner/focus.py) comes first, right under the header.

Each section is also written in full to output/<date>/<n>_<name>.csv (``write_csvs``),
hidden rows included with the reason in "hidden", section 0 as curated.csv (every listed
stock, quiet ones too).
Nothing is computed here that the scan did not compute, except TREND/20 (display only).
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pandas as pd

from pa_scanner import cards, curated, early, focus, journal, levels, lists, provisional, watch_plan, zones
from pa_scanner.config import EARLY_DEFAULTS, FOCUS_DEFAULTS, LEVELS_DEFAULTS
from pa_scanner.data.calendar import next_nse_session
from pa_scanner.engine import band_cloud
from pa_scanner.terminal import BOLD, DIM, GREEN, RESET, STALE_WARN_SHARE, YELLOW, fmt_inr, stock

LINE_WIDTH = 140
REASON_MAX, FLAGS_MAX = 26, 22               # cut in the table; the CSV and `pa stock` keep the full text
TITLES = {1: "PRICE ACTION + SMC SETUPS", 2: "EARLY ACCUMULATION", 3: "BAND + CLOUD PULLBACKS",
          4: "DISCOUNT ZONES, TURNING UP"}
FILES = {1: "1_setups.csv", 2: "2_early.csv", 3: "3_band.csv", 4: "4_zones.csv"}
ROW_KEYS = {1: "rows_setups", 2: "rows_early", 3: "rows_band", 4: "rows_zones"}
TRADE_COLUMNS = ["#", "STOCK", "CLOSE", "ENTRY", "TO ENT", "SL", "SL%", "T1", "T2", "T3", "SCORE", "REASON", "FLAGS",
                 "ALSO"]
ZONE_COLUMNS = ["#", "STOCK", "CLOSE", "POS%", "RANGE", "TO BOTTOM", "TO EQ", "STRUCTURE", "BULL OB", "ALSO",
                "ENTRY", "SL", "SL%", "T1", "T2", "T3"]
NOT_PROVEN = "Not proven to make money: shortlist only, check the chart."
FOOTER = "Detail: pa stock SYMBOL | record: pa take/skip SYMBOL"
CURATED_FOOTER = " | * = in your curated list (pa curated)"
LISTS_FOOTER = " | * = in one of your watch lists (pa list)"
CURATED_TITLE = "MY CURATED STOCKS"
CURATED_FILE = "curated.csv"
CURATED_COLUMNS = ["#", "STOCK", "THEME", "CLOSE", "NOTE", "WHAT", "ENTRY", "TO ENT", "SL", "SL%", "T1", "T2", "T3",
                   "SCORE", "REASON", "FLAGS", "ALSO"]
WHAT_SECTION = {"SETUP": 1, "TRIGGER": 2, "WATCH": 2, "PULLBACK": 3, "ZONE": 4}
NO_VALID = levels.NO_VALID
WATCH_HIDDEN = "WATCH"                        # row["hidden"] of a WATCH row hidden by config
WHAT_ORDER = ("SETUP", "TRIGGER", "PULLBACK", "WATCH", "ZONE", "EVENT")
NO_TRADE = ("ZONE", "EVENT")                 # no entry, stop or targets
NOTE_MAX = 16
THEMES_SHOWN = 6                             # "Themes active today": the top 6 groups
NEAR_PCT = 5.0                               # "Near:" lines: at most 5% below the level
NEAR_ROWS = 3
WIDE_SL_PCT = {1: cards.WIDE_STOP_PCT, 3: band_cloud.MAX_STOP_PCT}   # section 2: the row's own flag
GAP_PCT = cards.FAR_ENTRY_PCT
SHORT_SETUPS = {
    "h2_bull": "H2 pullback", "h1_strong": "H1 strong", "wedge_bottom": "wedge bottom",
    "db_bull_flag": "DB flag", "failed_bo_long": "failed breakdown", "ma_gap_bull": "MA gap",
    "smc_ob_long": "SMC OB", "l2_bear": "L2 pullback", "l1_strong": "L1 strong", "wedge_top": "wedge top",
    "dt_bear_flag": "DT flag", "failed_bo_short": "failed breakout", "ma_gap_bear": "MA gap",
    "smc_ob_short": "SMC OB",
}
EARLY_TAGS = {     # footprint -> REASON tag, in the order they are listed
    "volume_dryup": "vol dry-up", "spring": "spring", "absorption": "absorption", "higher_lows": "higher lows",
    "updown_volume": "up/down vol", "obv_divergence": "OBV div", "cmf_positive": "CMF+", "rs_leading": "RS lead",
    "range_contraction": "contraction", "in_discount_ob": "discount OB", "tight_near_high": "tight near high",
}
EARLY_TRIGGERS = {"pocket_pivot": "pocket pivot", "band_turn": "band turn", "choch_up": "CHoCH up"}


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color and text else text


def _false(x) -> bool:
    """An explicit False (rule_ok); None / NaN / missing count as True."""
    return x is not None and not (isinstance(x, float) and pd.isna(x)) and not bool(x)


# ---- small formatting ----------------------------------------------------------------------

def join_tags(tags: list[str], limit: int) -> str:
    """Tags joined by ', ', dropping whole tags from the end until the text fits ``limit``;
    a first tag longer than ``limit`` is cut."""
    tags = [t for t in tags if t]
    while tags:
        text = ", ".join(tags)
        if len(text) <= limit:
            return text
        if len(tags) == 1:
            return text[:limit]
        tags = tags[:-1]
    return ""


def price(x) -> str:
    """Prices in the tables: no decimals from 1,000, 2 below (the CSV keeps every digit)."""
    if x is None or pd.isna(x):
        return "-"
    x = float(x)
    return fmt_inr(x, 0 if x >= 1000 else 2)


def to_entry(entry, close) -> float:
    """% from the last close to the entry (negative: the close is already above a buy stop)."""
    if entry is None or close is None or pd.isna(entry) or pd.isna(close) or not float(close):
        return float("nan")
    return (float(entry) / float(close) - 1) * 100


def target(x) -> str:
    """Targets, compact: 2 decimals below 100, 1 below 1,000, none above."""
    if x is None or pd.isna(x):
        return "-"
    x = float(x)
    return fmt_inr(x, 2 if x < 100 else 1 if x < 1000 else 0)


def _pct(x) -> str:
    return "-" if x is None or pd.isna(x) else f"{x:+.1f}%"


def trend_score(row) -> int:
    """TREND/20 (display only): band EMAs up (0-5) + cloud (above 5, inside 2, below 0)
    + MTF EMAs up scaled to 0-10."""
    def num(key, default=0.0):
        v = row.get(key, default)
        return default if v is None or pd.isna(v) else float(v)
    band = num("band_up") / num("band_n", 1.0) * 5 if num("band_n") else 0.0
    cloud = {"above": 5, "inside": 2}.get(str(row.get("cloud_pos", "") or ""), 0)
    mtf = num("mtf_up") / num("mtf_n", 1.0) * 10 if num("mtf_n") and num("mtf_up", -1) >= 0 else 0.0
    return int(round(band + cloud + mtf))


# ---- tags -> REASON / FLAGS ---------------------------------------------------------------------

def setup_tags(row, long: bool = True) -> list[str]:
    """REASON tags of a Brooks / SMC row: setup name, structure, order block, zone, sweep."""
    up, side = ("up", "bull") if long else ("down", "bear")
    name = SHORT_SETUPS.get(row["setup"], str(row["setup"]))
    n = int(row.get("confluence", 1) or 1)
    out = [name + (f" +{n - 1}" if n > 1 else "")]
    tags = cards._tags(row)
    for t in tags:
        m = re.match(rf"internal (CHoCH|BOS) {up} (\d+) bars ago", t)
        if m:
            out.append(f"{m.group(1)} {up} {m.group(2)}d")
    for t in tags:
        m = re.match(rf"swing (CHoCH|BOS) {up}$", t)
        if m:
            out.append(f"swing {m.group(1)} {up}")
    for t in tags:
        m = re.match(rf"(in|[\d.]+ ATR (?:above|below)) (fresh )?{side} OB", t)
        if m:
            out.append(("" if m.group(1) == "in" else "near ") + (m.group(2) or "") + f"{side} OB")
            break
    good = "discount" if long else "premium"
    if f"{good} band" in tags:
        out.append(f"deep {good}")
    elif good in tags:
        out.append(good)
    if ("low swept" if long else "high swept") in tags:
        out.append("low swept" if long else "high swept")
    if "room to T2" in tags:
        out.append("room to T2")
    return out


def band_tags(row) -> list[str]:
    """'band+cloud break 8d', 'H2', 'TL break'."""
    tags = cards._tags(row)
    out = []
    ago = next((m.group(1) for t in tags if (m := re.match(r"band breakout (\d+) bars ago", t))), None)
    out.append(f"band+cloud break {ago}d" if ago is not None else "band+cloud break")
    bar = next((t for t in tags if re.fullmatch(r"(High|Low) [12]", t)), "")
    if bar:
        out.append(bar.replace("High ", "H").replace("Low ", "L"))
    if "trendline break" in tags:
        out.append("TL break")
    return out


def common_flags(row, long: bool, wide_pct: float | None) -> list[str]:
    """FLAGS of a candidate row (sections 1 and 3)."""
    tags = cards._tags(row)
    out = []
    if (wide_pct is not None and float(row["risk_pct"]) > wide_pct) or _false(row.get("rule_ok")):
        out.append("wide SL")
    bad = "premium" if long else "discount"
    if bad in tags or f"{bad} band" in tags:
        out.append(bad)
    other = "bear" if long else "bull"
    for t in ("T1", "T2"):
        if f"{other} OB before {t}" in tags:
            out.append(f"{other} OB<{t}")
            break
    cloud = row.get("cloud_pos")
    if isinstance(cloud, str) and cloud:
        if cloud == "inside":
            out.append("in cloud")
        elif cloud == ("below" if long else "above"):
            out.append(f"{cloud} cloud")
    if bool(row.get("universe", False)):
        out.append("few trades")
    gap = (float(row["entry_stop"]) / float(row["close"]) - 1) * 100 * (1 if long else -1)
    if gap > GAP_PCT:
        out.append(f"gap>{GAP_PCT:g}%")
    return out


# ---- the four sections as rows -----------------------------------------------------------------

def _trade(symbol, entry, sl, t1, t2, t3, score, reason, flags, *, alert=False, rule_ok=True, style="setup",
           csv=None, close=float("nan"), long: bool = True) -> dict:
    sl_pct = abs(float(entry) - float(sl)) / float(entry) * 100 if not pd.isna(sl) else float("nan")
    gap = to_entry(entry, close)
    if not pd.isna(gap) and (gap < 0 if long else gap > 0):
        flags = list(flags) + ["above entry" if long else "below entry"]
    return dict(symbol=stock(symbol), entry=float(entry), sl=float(sl), sl_pct=sl_pct, t1=t1, t2=t2, t3=t3,
                score=score, reason=reason, flags=flags, alert=alert, rule_ok=bool(rule_ok), style=style,
                csv=csv or {}, close=float(close) if not pd.isna(close) else float("nan"), invalid="", hidden="")


def _candidate_csv(r) -> dict:
    keys = ("setup", "setup_names", "signal_date", "close", "total", "pa", "smc", "ob", "filters", "risk_pct",
            "t3_basis", "orders_left", "qty", "tags", "cloud_pos", "cloud_green", "cloud_ahead_green", "band_up",
            "mtf_up")
    return {k: r.get(k) for k in keys if k in r}


def setup_rows(c: pd.DataFrame, long: bool = True, fo: set[str] | None = None) -> list[dict]:
    """Section 1: Brooks setups and smc_ob (not the band + cloud setup), one row per stock, by TOTAL."""
    base = c[~c["setup"].isin(cards.BAND_SETUPS)] if not c.empty and "setup" in c else c
    rows = cards.side_rows(base, "BUY" if long else "SELL", fo=fo)
    out = []
    for _, r in rows.iterrows():
        out.append(_trade(r["symbol"], r["entry_stop"], r["stop_loss"], r["t1"], r["t2"], r["t3"],
                          f"{int(r['total'])}/30", setup_tags(r, long), common_flags(r, long, WIDE_SL_PCT[1]),
                          rule_ok=not _false(r.get("rule_ok")), csv=_candidate_csv(r), close=r.get("close"),
                          long=long))
    return _rules_last(out)


def band_rows(c: pd.DataFrame, long: bool = True, fo: set[str] | None = None) -> list[dict]:
    """Section 3: band + cloud pullbacks, one row per stock, by TREND/20 then TOTAL."""
    if c.empty or "setup" not in c:
        return []
    rows = cards.side_rows(c[c["setup"].isin(cards.BAND_SETUPS)], "BUY" if long else "SELL", fo=fo)
    out = []
    for _, r in rows.iterrows():
        score = trend_score(r)
        out.append(_trade(r["symbol"], r["entry_stop"], r["stop_loss"], r["t1"], r["t2"], r["t3"],
                          f"{score}/20", band_tags(r), common_flags(r, long, WIDE_SL_PCT[3]),
                          rule_ok=not _false(r.get("rule_ok")),
                          csv={**_candidate_csv(r), "trend": score}, close=r.get("close"), long=long))
        out[-1]["_key"] = (-score, -int(r["total"]))
    out.sort(key=lambda x: x.pop("_key"))
    return _rules_last(out)


def early_rows(c: pd.DataFrame) -> list[dict]:
    """Section 2: TRIGGER rows first, then WATCH, by ACCUM."""
    out = []
    for r in early.rows(c):
        if r["stage"] not in early.STAGE_ORDER or pd.isna(r.get("stop", float("nan"))):
            continue
        trigger = r["stage"] == "TRIGGER"
        tags = []
        if r["pattern"] in ("A", "A+B") and not pd.isna(r.get("base_length", float("nan"))):
            tags.append(f"base {int(r['base_length'])}d")
        elif r["pattern"] == "B" and not pd.isna(r.get("b_depth", float("nan"))):
            tags.append(f"pullback {r['b_depth']:.0%}")
        fps = set(r["footprints"])
        tags += [t for k, t in EARLY_TRIGGERS.items() if k in fps]
        tags += [t for k, t in EARLY_TAGS.items() if k in fps]
        reason = ("" if trigger else "watch: ") + join_tags(tags, REASON_MAX - (0 if trigger else 7))
        flags = []
        if r.get("wide_sl"):
            flags.append("wide SL")
        if r.get("stop_basis") == "20d low":
            flags.append("SL=20d low")
        zp = r.get("zone_pos", float("nan"))
        if not pd.isna(zp) and zp > 0.5:
            flags.append("premium")
        cloud = r.get("cloud_pos", "")
        if cloud in ("inside", "below"):
            flags.append("in cloud" if cloud == "inside" else "below cloud")
        if (r["entry"] / r["close"] - 1) * 100 > GAP_PCT:
            flags.append(f"gap>{GAP_PCT:g}%")
        rule_ok = r.get("rule_ok", not r["skip"])
        csv = {k: r.get(k) for k in ("stage", "pattern_name", "accum", "pivot", "close", "risk_pct", "stop_basis",
                                     "t3_basis", "skip", "base_length", "b_depth", "zone_pos", "cloud_pos")}
        csv["footprints"] = " ".join(r["footprints"])
        csv["why"] = "; ".join(r["why"])
        out.append(_trade(r["symbol"], r["entry"], r["stop"], r["t1"], r["t2"], r["t3"],
                          f"{'T' if trigger else 'W'}{r['accum']}", [reason], flags, alert=not trigger,
                          rule_ok=rule_ok, style="trigger" if trigger else "watch", csv=csv,
                          close=r.get("close")))
        out[-1]["_key"] = (early.STAGE_ORDER[r["stage"]], -r["accum"], stock(r["symbol"]))
    out.sort(key=lambda x: x.pop("_key"))
    return _rules_last(out)


def zone_rows(rows: pd.DataFrame, falling: bool = False) -> pd.DataFrame:
    """Section 4: discount zone, group A (turning up), deepest first; ``falling``: group B."""
    a, b = zones.select(rows, "discount")
    return b if falling else a


def _rules_last(rows: list[dict]) -> list[dict]:
    """Stable: rows inside their rule first, then the flagged ones, each in their order."""
    return [r for r in rows if r["rule_ok"]] + [r for r in rows if not r["rule_ok"]]


# ---- sections, ALSO, table text ----------------------------------------------------------------

def view(daily: dict) -> dict:
    """The display settings beyond [daily] (config.load_view, kept in daily["view"] by the
    CLI): defaults for whatever is missing."""
    v = daily.get("view") or {}
    return {"levels": {**LEVELS_DEFAULTS, **(v.get("levels") or {})},
            "early": {**EARLY_DEFAULTS, **(v.get("early") or {})},
            "focus": {**FOCUS_DEFAULTS, **(v.get("focus") or {})},
            "curated_show_watch": bool(v.get("curated_show_watch", True))}


class Sections(dict):
    """{key: (title, kind, shown rows)} in display order, plus ``all`` {key: every row built
    for the section, each with "hidden" ("" = shown, a level-check reason, "WATCH", "shown in
    section 1", "in section 0")} and ``groups`` (the stocks with a valid, visible-kind row in
    each numbered section: ALSO)."""

    def __init__(self):
        super().__init__()
        self.all: dict = {}
        self.groups: dict[int, set[str]] = {}


def _check_zones(frame: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Zone rows with "p_invalid" (the provisional levels' level-check reason, "" when fine or
    when there are none) and "hidden" ("")."""
    frame = frame.copy()
    reasons = []
    for _, r in frame.iterrows():
        lv = provisional.unflat(r)
        reason = ""
        if lv:
            reason = lv.get("invalid") or levels.check_levels(
                "BUY", lv["close"], lv["entry"], lv["sl"], lv["t1"], lv["t2"], lv["t3"], cfg)[1]
        reasons.append(reason)
    frame["p_invalid"] = reasons
    frame["hidden"] = ""
    return frame


def sections(result, daily: dict, fo: set[str] | None = None) -> Sections:
    """{key: (title, kind, rows)} in display order; key 1-4 (+ "1b" sells, "4b" falling).
    Level check, WATCH view, de-duplication of sections 1 and 2 and curated stocks: see the
    module docstring."""
    c = result.candidates
    plain = c.copy(deep=False)        # without attrs: pandas deep-copies them on every row access
    plain.attrs = {}
    v = view(daily)
    cfg = v["levels"]
    trades = {1: (TITLES[1], setup_rows(plain))}
    if daily.get("show_shorts"):
        trades["1b"] = ("SELL SETUPS, F&O ONLY", setup_rows(plain, long=False, fo=fo))
    trades[2] = (TITLES[2], early_rows(c))
    trades[3] = (TITLES[3], band_rows(plain))
    for key, (_, rows) in trades.items():
        for r in rows:
            ok, reason = levels.screen(r, "SELL" if key == "1b" else "BUY", cfg)
            r["hidden"] = reason
    if not v["early"]["show_watch"]:
        for r in trades[2][1]:
            if r["style"] == "watch":
                r["hidden"] = WATCH_HIDDEN
    zone_frames = {4: (TITLES[4], _check_zones(zone_rows(result.zone_rows), cfg))}
    if daily.get("show_falling"):
        zone_frames["4b"] = ("DISCOUNT ZONES, STILL FALLING",
                             _check_zones(zone_rows(result.zone_rows, falling=True), cfg))
    out = Sections()
    for key, (_, rows) in trades.items():
        if isinstance(key, int):
            out.groups[key] = {r["symbol"] for r in rows if not r["hidden"]}
    z = zone_frames[4][1]
    out.groups[4] = set(z["symbol"].map(stock)) if len(z) and "symbol" in z else set()
    # one row per stock across sections 1 and 2: the smaller SL% (ties: section 1)
    first = {r["symbol"]: r for r in trades[1][1] if not r["hidden"]}
    for r in trades[2][1]:
        other = first.get(r["symbol"])
        if r["hidden"] or other is None:
            continue
        if r["sl_pct"] < other["sl_pct"]:
            other["hidden"] = "shown in section 2"
        else:
            r["hidden"] = "shown in section 1"
    # curated stocks: section 0 only (sells stay: section 0 has none)
    marks = curated_marks(c.attrs)
    for key in (1, 2, 3):
        for r in trades[key][1]:
            if r["symbol"] in marks and not r["hidden"]:
                r["hidden"] = "in section 0"
    for key, (_, frame) in zone_frames.items():
        if len(frame) and "symbol" in frame:
            frame.loc[frame["symbol"].map(stock).isin(marks), "hidden"] = "in section 0"
    order = [1, "1b", 2, 3, 4, "4b"]
    for key in order:
        if key in trades:
            title, rows = trades[key]
            out[key] = (title, "trade", [r for r in rows if not r["hidden"]])
            out.all[key] = rows
        elif key in zone_frames:
            title, frame = zone_frames[key]
            out[key] = (title, "zone", frame[frame["hidden"] == ""] if len(frame) else frame)
            out.all[key] = frame
    return out


def hidden_lines(secs: Sections, key, color: bool = False) -> list[str]:
    """The dim lines at the end of a section: invalid rows hidden, WATCH rows hidden (section
    2), provisional levels blanked (section 4)."""
    rows = secs.all.get(key)
    out = []
    if rows is None:
        return out
    if isinstance(rows, pd.DataFrame):
        if len(rows) and "p_invalid" in rows:
            mine = rows[rows["hidden"] == ""]
            bad = [x for x in mine["p_invalid"] if x]
            if bad:
                out.append(f"no valid levels on {len(bad)} row{'s' if len(bad) != 1 else ''} "
                           f"({levels.summary(bad)}) - pa stock SYMBOL for detail")
    else:
        bad = [r["invalid"] for r in rows if r["invalid"] and r["hidden"] == r["invalid"]]
        if bad:
            out.append(f"hidden {len(bad)} invalid row{'s' if len(bad) != 1 else ''} "
                       f"({levels.summary(bad)}) - pa stock SYMBOL for detail")
        watch = sum(r["hidden"] == WATCH_HIDDEN for r in rows)
        if watch:
            out.append(f"+ {watch} WATCH row{'s' if watch != 1 else ''} hidden (config: early.show_watch = true)")
    return [_paint(x, DIM, color) for x in out]


def members(secs: dict) -> dict[int, set[str]]:
    """Stocks in each numbered section (Sections.groups: valid rows, before the
    de-duplication; for a plain dict every row)."""
    if isinstance(secs, Sections):
        return secs.groups
    out = {}
    for key, (_, kind, rows) in secs.items():
        if not isinstance(key, int):
            continue
        if kind == "zone":
            out[key] = set(rows["symbol"].map(stock)) if len(rows) and "symbol" in rows else set()
        else:
            out[key] = {r["symbol"] for r in rows}
    return out


def also(symbol: str, key, groups: dict[int, set[str]]) -> str:
    return ",".join(str(k) for k in sorted(groups) if k != key and symbol in groups[k]) or ""


def _fit(cells: list[list[str]], header: list[str], right: set[int]) -> list[int]:
    return [max(len(r[k]) for r in [header, *cells]) for k in range(len(header))]


def _line(cs: list[str], widths: list[int], right: set[int], gaps: list[int]) -> str:
    parts = []
    for k, (cell, w) in enumerate(zip(cs, widths)):
        parts.append((" " * gaps[k] if k else "") + (cell.rjust(w) if k in right else cell.ljust(w)))
    return "".join(parts).rstrip()


RIGHT = {"#", "CLOSE", "ENTRY", "TO ENT", "SL", "SL%", "T1", "T2", "T3", "SCORE"}
GAPS = {"STOCK": 1, "THEME": 1, "SL": 1, "SL%": 1, "T2": 1, "T3": 1}   # every other column: 2 spaces
LIST_GAPS = {**GAPS, "CLOSE": 1, "PLAN": 1, "ENTRY": 1, "TO ENT": 1, "T1": 1}   # show = "all": REASON / FLAGS room
PRICE_COLUMNS = ("ENTRY", "TO ENT", "SL", "SL%", "T1", "T2", "T3")


def _reason(r: dict, limit: int) -> str:
    if r["style"] in ("trigger", "watch") and len(r["reason"]) == 1:     # early rows: one pre-joined string
        reason = r["reason"][0]
        return join_tags(reason.split(", "), limit) if len(reason) > limit else reason
    return join_tags(r["reason"], limit)


def _cell(n: int, r: dict, column: str, key, groups: dict, marks: set[str] | None,
          reason_limit: int, flags_limit: int) -> str:
    if (r.get("what") in (*NO_TRADE, QUIET) and column in PRICE_COLUMNS and not r.get("provisional")
            and not r.get("plan_kind")):
        return ""
    if column == "#":
        return str(n)
    if column == "CALL":
        return str(r.get("call") or "")[:5]
    if column == "STOCK":
        return r["symbol"] + ("*" if marks and r["symbol"] in marks else "")
    if column == "NOTE":
        return join_tags([r.get("note") or ""], NOTE_MAX)
    if column == "THEME":
        return r.get("theme_short") or ""
    if column == "WHAT":
        return r.get("what", "")
    if column == "PLAN":
        return r.get("plan_code", "")
    if column == "ENTRY":
        return price(r["entry"]) + ("p" if r.get("provisional") or r.get("plan_kind") else "a" if r["alert"] else "")
    if column == "CLOSE":
        return price(r.get("close"))
    if column == "TO ENT":
        return _pct(to_entry(r["entry"], r.get("close")))
    if column == "SL":
        return price(r["sl"])
    if column == "SL%":
        return "-" if pd.isna(r["sl_pct"]) else f"{r['sl_pct']:.1f}"
    if column in ("T1", "T2", "T3"):
        return target(r[column.lower()])
    if column == "SCORE":
        return r["score"]
    if column == "REASON":
        return _reason(r, reason_limit)
    if column == "FLAGS":
        return join_tags(r["flags"], flags_limit)
    if "also" in r:                                                    # section 0 / focus: precomputed
        return r["also"]
    return also(r["symbol"], key, groups)                              # ALSO


def trade_table(rows: list[dict], key, groups: dict, color: bool = False, marks: set[str] | None = None,
                columns: list[str] = TRADE_COLUMNS, spacing: dict | None = None) -> list[str]:
    """Header + one line per row (sections 0-3), at most LINE_WIDTH characters. ``marks``:
    stocks shown with a "*" (your curated list); ``columns``: TRADE_COLUMNS (sections 1-3)
    or CURATED_COLUMNS (section 0)."""
    def build(reason_limit: int, flags_limit: int) -> list[list[str]]:
        return [[_cell(n, r, c, key, groups, marks, reason_limit, flags_limit) for c in columns]
                for n, r in enumerate(rows, 1)]

    right = {k for k, c in enumerate(columns) if c in RIGHT}
    gaps = [0] + [(spacing or GAPS).get(c, 2) for c in columns[1:]]
    at = {c: k for k, c in enumerate(columns)}
    reason_limit, flags_limit = REASON_MAX, FLAGS_MAX
    body = build(reason_limit, flags_limit)
    widths = _fit(body, columns, right)
    # too wide (long tables: big prices, many flags): cut REASON and FLAGS in proportion
    # (40:30), whole tags first, never below their headers
    while sum(widths) + sum(gaps) > LINE_WIDTH and (reason_limit > len("REASON") or flags_limit > len("FLAGS")):
        if reason_limit / REASON_MAX >= flags_limit / FLAGS_MAX and reason_limit > len("REASON"):
            reason_limit = min(reason_limit, widths[at["REASON"]]) - 1
        else:
            flags_limit = min(flags_limit, widths[at["FLAGS"]]) - 1
        body = build(reason_limit, flags_limit)
        widths = _fit(body, columns, right)
    out = [_paint(_line(columns, widths, right, gaps), BOLD, color)]
    for cs, r in zip(body, rows):
        text = _line(cs, widths, right, gaps)
        if color:
            if r["style"] == "watch" or r.get("dim"):
                text = _paint(text, DIM, True)
            else:
                start = widths[0] + gaps[1]
                name = text[start:start + widths[1]]
                text = text[:start] + _paint(name, GREEN, True) + text[start + widths[1]:]
                flags = cs[at["FLAGS"]]
                if flags:
                    pos = text.rfind(flags)
                    text = text[:pos] + _paint(flags, YELLOW, True) + text[pos + len(flags):]
        out.append(text)
    return out


def _structure(row) -> str:
    return (row.get("structure") or "-").replace("int ", "")


def _level_cells(r) -> list[str]:
    """ENTRY SL SL% T1 T2 T3 of a zone row's provisional levels ("p" after the entry)."""
    lv = provisional.unflat(r)
    if not lv or r.get("p_invalid") or lv.get("invalid"):
        return ["-", "", "", "", "", ""]
    return [price(lv["entry"]) + "p", price(lv["sl"]), f"{lv['sl_pct']:.1f}", target(lv["t1"]), target(lv["t2"]),
            target(lv["t3"])]


def zone_table(rows: pd.DataFrame, key, groups: dict, color: bool = False,
               marks: set[str] | None = None) -> list[str]:
    """Section 4, at most LINE_WIDTH wide: one space between columns (two before the
    provisional ENTRY); if still too wide, STRUCTURE drops its "| swing ..." part."""
    def build(short: bool) -> list[list[str]]:
        body = []
        for n, (_, r) in enumerate(rows.iterrows(), 1):
            structure = _structure(r).split(" | ")[0] if short else _structure(r)
            body.append([str(n), r["symbol"] + ("*" if marks and r["symbol"] in marks else ""), price(r["close"]),
                         f"{r['pos']:.0f}%", f"{target(r['bottom'])}-{target(r['top'])}", _pct(r["to_bottom"]),
                         _pct(r["to_eq"]), structure, zones._ob_cell(r, True).replace("(internal)", "(int)"),
                         also(r["symbol"], key, groups), *_level_cells(r)])
        return body

    right = {0, 2, 3, 5, 6, 10, 11, 12, 13, 14, 15}
    gaps = [0] + [1] * 9 + [2, 1, 1, 2, 1, 1]
    body = build(False)
    widths = _fit(body, ZONE_COLUMNS, right)
    if sum(widths) + sum(gaps) > LINE_WIDTH:
        body = build(True)
        widths = _fit(body, ZONE_COLUMNS, right)
    out = [_paint(_line(ZONE_COLUMNS, widths, right, gaps), BOLD, color)]
    out += [_line(cs, widths, right, gaps) for cs in body]
    return out


# ---- section 0: your watch lists (my curated stocks, video picks, ...) -------------------------------

LIST_COLUMNS = ["#", "STOCK", "CALL", "CLOSE", "WHAT", "PLAN", "ENTRY", "TO ENT", "SL", "SL%", "T1", "T2", "T3",
                "REASON", "FLAGS", "ALSO"]       # a show = "all" list
QUIET = "-"                                      # WHAT of a show = "all" row with no signal today
PLAN_CODES = {"SETUP": "SET", "TRIGGER": "TRG", "WATCH": "WCH", "PULLBACK": "PB-", "ZONE": "ZON", "EVENT": "EVT"}
SECTION_SHORT = {1: "setups", 2: "early", 3: "band", 4: "zones"}
NO_DATA = "no data"
NEAR_TO_ENT = 2.0                                # show = "all": rows within +/-2% of the entry first
LIST_DEFAULT = {"name": "My curated stocks", "show": "firing", "max_rows": 0, "show_watch": True, "about": "",
                "points": 2, "why": "curated", "curated": True, "label": "0", "key": "curated"}


def list_infos(attrs: dict) -> list[dict]:
    """attrs["lists"]: one dict per watch list in display order (pa_scanner/daily.py
    resolve_lists), or the curated list alone (attrs["curated"]) for older results."""
    infos = attrs.get("lists")
    if infos:
        return list(infos)
    cur = attrs.get("curated")
    if cur and cur.get("entries"):
        return [{**LIST_DEFAULT, **cur, "curated": True}]
    return []


def curated_info(attrs: dict) -> dict | None:
    return next((x for x in list_infos(attrs) if x.get("curated")), None)


def curated_entries(attrs: dict) -> list[dict]:
    """attrs["curated"]["entries"]: one dict per listed stock (curated.Resolved.as_dict)."""
    return list((attrs.get("curated") or {}).get("entries") or [])


def curated_marks(attrs: dict) -> set[str]:
    """The stocks of every watch list as sections 1-4 name them (RELIANCE, ASMTEC.BO, EFFWA-SM)."""
    return {stock(e["symbol"]) for info in list_infos(attrs) for e in info.get("entries") or [] if e.get("symbol")}


def _score_key(what: str, row) -> float:
    try:
        if what in ("SETUP", "PULLBACK"):
            return -float(str(row["score"]).split("/")[0])
        if what in ("TRIGGER", "WATCH"):
            return -float(str(row["score"])[1:])
    except (ValueError, KeyError):
        pass
    return 0.0


def _other_tag(what: str, row) -> str:
    if what == "SETUP":
        return "+" + (row["reason"][0] if row["reason"] else "setup")
    if what in ("TRIGGER", "WATCH"):
        return f"+{what.lower()} {row['score']}"
    if what == "PULLBACK":
        return "+band pullback"
    return f"+discount {row['pos']:.0f}%"                               # ZONE


def _main_tags(what: str, row) -> list[str]:
    if what in ("TRIGGER", "WATCH"):
        return [t for t in row["reason"][0].removeprefix("watch: ").split(", ") if t]
    if what == "ZONE":
        return [f"discount {row['pos']:.0f}%", row.get("internal_event") or ""]
    return list(row["reason"])


def state_tag(zone, ev: dict | None) -> str:
    """REASON of a watch-list stock with no signal today: one short tag from what the scan
    computed (the zone row: structure, zone, order blocks; the 20 EMA: curated.events).
    In this order: downtrend (swing structure down), below 20 EMA, in discount, no turn yet
    (discount / lower half without the turn of section 4), in bull OB, no trigger, above OB,
    no setup, in premium, no setup, no setup."""
    ev = ev or {}
    state = ev.get("state") or {}
    close = ev.get("close", float("nan"))
    if zone is not None and (close is None or pd.isna(close)):
        close = zone.get("close", float("nan"))
    if zone is not None and int(zone.get("swing_bias") or 0) == -1:
        return "downtrend"
    ema = state.get("ema", float("nan"))
    if ema is not None and not pd.isna(ema) and not pd.isna(close) and close < ema:
        return "below 20 EMA"
    if zone is None:
        return "no setup"
    if zone.get("zone") in ("Discount", "Lower half"):
        return "in discount, no turn yet"
    if zone.get("bull_ob_source"):
        return "in bull OB, no trigger" if bool(zone.get("bull_ob_inside")) else "above OB, no setup"
    if zone.get("zone") == "Premium":
        return "in premium, no setup"
    return "no setup"


def _zone_by_stock(result) -> dict:
    z = getattr(result, "zone_rows", None)
    if z is None or not len(z) or "symbol" not in z:
        return {}
    return {stock(r["symbol"]): r for r in z.to_dict("records")}


def _quiet_row(e: dict, name: str, reason: str, close, flags: list[str] | None = None) -> dict:
    """A show = "all" row with no signal: blank prices, WHAT "-", REASON the state."""
    close = float("nan") if close is None else float(close)
    return dict(symbol=name, entry=float("nan"), sl=float("nan"), sl_pct=float("nan"), t1=float("nan"),
                t2=float("nan"), t3=float("nan"), score="-", reason=[reason], flags=list(flags or []), alert=False,
                rule_ok=True, style="setup", csv={"state": reason}, close=close, invalid="", hidden="")


def _not_scanned(e: dict, attrs: dict, session: dt.date) -> str:
    """Why a listed stock has no row today ("" when it was scanned)."""
    if e.get("status") == "not found":
        check = e.get("name_check") or ""
        return check if check.startswith("name") else "not found"
    if e.get("status") == "too new":
        return f"too new: {e.get('bars', 0)} bars"
    skipped = next((r for r in attrs.get("skipped_rows") or [] if r["symbol"] == e.get("symbol")), None)
    if skipped is not None:
        return (f"no bar for {cards.short_day(session)}" if skipped["reason"] == "stale"
                else f"not scanned: {skipped['detail']}")
    if e.get("symbol") not in set(attrs.get("eligible") or []):
        return "not scanned"
    return ""


def _flagged(row: dict, reason: str) -> dict:
    """A row whose levels failed the check keeps its numbers: the reason goes first in FLAGS
    ("SL wide 14%", "entry far +12%"), and the row never goes into TODAY'S FOCUS."""
    flag = levels.fail_flag(reason, row.get("entry"), row.get("sl"), row.get("close"))
    drop = {flag, NO_VALID} | ({levels.WIDE_SL} if reason == levels.TOO_WIDE else set())
    row["flags"] = [flag] + [f for f in row["flags"] if f not in drop]
    row.update(check=reason, fail_flag=flag, no_focus=True)
    row["csv"] = {**row.get("csv", {}), "check": reason}
    return row


def _plan_row(name: str, p: dict, reason: list[str], close) -> dict:
    """A show = "all" row with the watch plan's levels (pa_scanner/watch_plan.py). Not a
    setup: never in TODAY'S FOCUS."""
    close = float("nan") if close is None else float(close)
    row = dict(symbol=name, entry=float(p["entry"]), sl=float(p["sl"]), sl_pct=float(p["sl_pct"]), t1=p["t1"],
               t2=p["t2"], t3=p["t3"], score="-", reason=list(reason), flags=list(p["flags"]), alert=False,
               rule_ok=True, style="setup", close=close, invalid="", hidden="", plan_kind=p["kind"], no_focus=True,
               plan_levels=p, csv={"plan": p["kind"], "order": p["order"], "t3_basis": p["t3_basis"],
                                   "plan_how": " | ".join(p["how"])})
    return _flagged(row, p["invalid"]) if p.get("invalid") else row


def _all_row(e: dict, name: str, signals: list, events: list[str], secs, happened: dict, zones_: dict,
             attrs: dict, session) -> tuple[dict, str]:
    """(row, WHAT) of a show = "all" list: every stock, with levels (see list_rows)."""
    label = name if e.get("symbol") else e["name"]
    why = _not_scanned(e, attrs, session) if session else ("" if e.get("symbol") else "not found")
    if why:
        return _quiet_row(e, label, f"{NO_DATA} ({why})", None), QUIET
    ev = happened.get(e.get("symbol")) or {}
    zrow = zones_.get(name)
    state = state_tag(zrow, ev)
    if any(w != "ZONE" for w, _ in signals):                 # signals: strongest first
        row, what, _ = _signal_row(name, signals, events, ev)
        return dict(row, plan_code=PLAN_CODES[what]), what
    bad = [("SETUP" if k == 1 else "PULLBACK" if k == 3 else "TRIGGER" if r["style"] == "trigger" else "WATCH", r)
           for k in (1, 2, 3) for r in secs.all.get(k, []) if r["symbol"] == name and r["invalid"]]
    if bad:
        what, main = sorted(bad, key=lambda x: WHAT_ORDER.index(x[0]))[0]
        tags = _main_tags(what, main) + [_other_tag(w, r) for w, r in signals] + ["+" + t for t in events]
        row = dict(main, reason=tags, flags=list(main["flags"]), csv=dict(main.get("csv") or {}))
        return dict(_flagged(row, main["invalid"]), plan_code=PLAN_CODES[what]), what
    plan = ev.get("plan")
    close = ev.get("close", zrow.get("close") if zrow is not None else None)
    if signals or events:                                    # a ZONE / EVENT: its provisional levels
        row, what, _ = _signal_row(name, signals, events, ev, keep=True)
        if not pd.isna(row["entry"]):
            return dict(row, plan_code=PLAN_CODES[what]), what
        if plan:                                             # no provisional rule fits: the plan
            out = _plan_row(name, plan, row["reason"], close)
            return dict(out, plan_code=plan["kind"]), what
        return dict(row, plan_code=PLAN_CODES[what]), what
    if plan:
        return dict(_plan_row(name, plan, [state], close), plan_code=plan["kind"]), QUIET
    return _quiet_row(e, label, state, close), QUIET


def _signal_row(name: str, signals: list, events: list[str], ev: dict, keep: bool = False
                ) -> tuple[dict, str, object]:
    """(row, WHAT, the main signal's row) for a stock with a signal or a new event today: the
    strongest signal (WHAT_ORDER), the others as "+" tags. ``keep``: provisional levels that
    fail the check keep their numbers, flagged (show = "all"). ``ev``: the stock's
    candidates.attrs["curated_events"] entry."""
    what, main = signals[0] if signals else ("EVENT", None)
    others = [_other_tag(w, r) for w, r in signals[1:]] + ["+" + t for t in events]
    if what == "EVENT":
        lv = ev.get("levels")
        reason = [lv["event"]] + lv["others"] if lv else list(events)
        return _provisional_row(name, lv, reason, ev.get("close"), {}, keep=keep), what, main
    if what == "ZONE":
        tags = [t for t in _main_tags(what, main) if t]
        lv = provisional.unflat(main)
        if lv is not None and main.get("p_invalid"):
            lv["invalid"] = lv.get("invalid") or main["p_invalid"]
        return (_provisional_row(name, lv, tags[:1] + others + tags[1:], main["close"], {"pos": main["pos"]},
                                 keep=keep), what, main)
    tags = _main_tags(what, main)
    return dict(main, reason=tags[:1] + others + tags[1:], flags=list(main["flags"])), what, main


def list_rows(result, daily: dict, secs: dict | None = None, info: dict | None = None) -> list[dict]:
    """The rows of one watch list (default: the curated list). show = "firing": one row per
    stock with a signal (sections 1-4) or a new event today, in WHAT_ORDER, rows inside their
    rule first, then by score. show = "all": a row for every listed stock, with levels: a
    real signal's (SETUP / TRIGGER / WATCH / PULLBACK; one that failed the level check keeps
    its numbers, flagged), else a ZONE / EVENT's provisional levels, else the watch plan
    (pa_scanner/watch_plan.py, WHAT "-", REASON the state: state_tag); "no data (...)" with
    blank levels only when the stock was not scanned. Sorted by TO ENT: within +/-2% first,
    closest first, then the rest by distance, then the ones without levels."""
    attrs = result.candidates.attrs
    info = info if info is not None else curated_info(attrs)
    if not info:
        return []
    every = list(info.get("entries") or [])
    show_all = info.get("show") == "all"
    entries = every if show_all else [e for e in every if e.get("symbol")]
    if not entries:
        return []
    secs = secs if isinstance(secs, Sections) else sections(result, daily)
    show_watch = (view(daily)["curated_show_watch"] if info.get("curated")
                  else bool(info.get("show_watch", True)))
    found: dict[str, list[tuple[str, object]]] = {}
    for r in secs.all[1]:
        if not r["invalid"]:
            found.setdefault(r["symbol"], []).append(("SETUP", r))
    for r in secs.all[2]:
        if not r["invalid"] and (show_watch or r["style"] != "watch"):
            found.setdefault(r["symbol"], []).append(("TRIGGER" if r["style"] == "trigger" else "WATCH", r))
    for r in secs.all[3]:
        if not r["invalid"]:
            found.setdefault(r["symbol"], []).append(("PULLBACK", r))
    zone = secs.all[4]
    for _, z in (zone.iterrows() if len(zone) else []):
        found.setdefault(z["symbol"], []).append(("ZONE", z))
    happened = attrs.get("curated_events") or {}
    zones_ = _zone_by_stock(result) if show_all else {}
    session = dt.date.fromisoformat(attrs["session"]) if attrs.get("session") else None
    out = []
    for n, e in enumerate(entries):
        name = stock(e["symbol"]) if e.get("symbol") else e["name"]
        signals = sorted(found.get(name, []), key=lambda x: WHAT_ORDER.index(x[0])) if e.get("symbol") else []
        events = list((happened.get(e.get("symbol")) or {}).get("events") or [])
        main = None
        if show_all:
            row, what = _all_row(e, name, signals, events, secs, happened, zones_, attrs, session)
            if what not in (QUIET, "EVENT"):
                main = next((r for w, r in signals if w == what), None)
        elif not signals and not events:
            continue
        else:
            row, what, main = _signal_row(name, signals, events, happened.get(e["symbol"]) or {})
        if e.get("via_bse"):
            row["flags"].append("BSE")
        if e.get("bse_rows"):
            row["flags"].append("BSE history")
        if e.get("former_rows"):
            row["flags"].append(f"{stock(str(e.get('former') or '')).removesuffix('.BO')} history")
        style = curated.STYLE_FLAGS.get(e.get("style") or "")
        if style:
            row["flags"].insert(0, style)
        if e.get("series") in ("SM", "ST") and "SME" not in row["flags"]:
            row["flags"].insert(0, "SME")
        if 0 < int(e.get("bars") or 0) < curated.FULL_BARS and "new listing" not in row["flags"]:
            row["flags"].append("new listing")
        broke = lists.break_flag(e)
        if broke:
            row["flags"].insert(0, broke)
        for first in ("provisional", watch_plan.FLAG, NO_VALID, row.get("fail_flag")):   # always the first flags
            if first and first in row["flags"]:
                row["flags"] = [first] + [f for f in row["flags"] if f != first]
        if show_all:
            gap = to_entry(row["entry"], row.get("close"))
            entry_ok = not pd.isna(row["entry"]) and not pd.isna(row["sl"]) and not pd.isna(gap)
            sort = (not entry_ok, abs(gap) > NEAR_TO_ENT if entry_ok else False, abs(gap) if entry_ok else 0.0, n)
        else:
            sort = (WHAT_ORDER.index(what), not row["rule_ok"],
                    row["csv"].get("pos", 0.0) if what == "ZONE" else -len(events) if what == "EVENT"
                    else _score_key(what, main), e["name"])
        call = str(e.get("call") or "").upper()
        row.update(symbol=e["name"], note=e.get("note") or "", what=what, ticker=e.get("ticker", ""),
                   theme_group=e.get("theme_group") or "", theme_short=e.get("theme_short") or "",
                   signals=[w for w, _ in signals] + (["EVENT"] if events else []), events=events,
                   also="" if show_all else also(name, WHAT_SECTION.get(what), secs.groups),
                   section=WHAT_SECTION.get(what), show_all=show_all,
                   key_symbol=name, curated=bool(info.get("curated")), list=info.get("name", ""),
                   list_points=int(info.get("points", 2 if info.get("curated") else 1)),
                   list_tag=info.get("why") or ("curated" if info.get("curated") else ""),
                   call=call, when=e.get("when") or "", dim=call == "WAIT",
                   no_focus=call == "WAIT" or bool(row.get("no_focus")), _key=sort)
        out.append(row)
    out.sort(key=lambda x: x["_key"])
    for row in out:
        row.pop("_key")
    return out


def curated_rows(result, daily: dict, secs: dict | None = None) -> list[dict]:
    """Section 0: the curated list's rows (list_rows)."""
    return list_rows(result, daily, secs, curated_info(result.candidates.attrs))


def plan_rows(result, daily: dict, secs: dict | None = None) -> list[dict]:
    """The watch plans section 0b shows with levels that pass the check, for the journal
    (journal.plan_rows): [{"symbol", "list", "plan"}], once per stock (the first list)."""
    secs = secs if isinstance(secs, Sections) else sections(result, daily)
    out, seen = [], set()
    for lv in list_views(result, daily, secs):
        if lv["info"].get("show") != "all":
            continue
        for r in lv["all"]:
            p = r.get("plan_levels")
            if p and not p.get("invalid") and r.get("ticker") and r["key_symbol"] not in seen:
                seen.add(r["key_symbol"])
                out.append({"symbol": r["key_symbol"], "list": lv["info"].get("name", ""), "plan": p})
    return out


def _list_short(info: dict) -> str:
    """ALSO of a show = "all" row: "0 curated", "0c swing" (the label and the name's first word)."""
    name = "curated" if info.get("curated") else (str(info.get("name") or "list").split() or ["list"])[0].lower()
    return f"{info.get('label', '0')} {name}"


def list_views(result, daily: dict, secs: dict) -> list[dict]:
    """One dict per watch list in display order: {"info", "rows" (shown in the terminal
    before max_rows), "shown" (after it), "omitted" (stocks already shown by an earlier
    list: their row there gets this list's name in ALSO), "all" (every row, for the CSV)}.
    A stock whose call is WAIT in any list never goes into TODAY'S FOCUS (row["no_focus"]).

    A show = "all" list keeps every stock and takes none away from another list: its ALSO
    says where else the stock is today ("0 curated", "1 setups", "4 zones"), and a firing
    list's row of a stock it holds gets its label in ALSO ("2,0b")."""
    infos = list_infos(result.candidates.attrs)
    if not infos:
        return []
    calls: dict[str, set[str]] = {}
    for info in infos:
        for e in info.get("entries") or []:
            if e.get("symbol") and e.get("call"):
                calls.setdefault(stock(e["symbol"]), set()).add(str(e["call"]).upper())
    shown_at: dict[str, dict] = {}
    out = []
    for info in infos:
        rows = list_rows(result, daily, secs, info)
        show_all = info.get("show") == "all"
        kept, omitted = [], []
        for r in rows:
            if "WAIT" in calls.get(r["key_symbol"], set()):
                r["no_focus"] = True
            earlier = shown_at.get(r["key_symbol"]) if r.get("ticker") and not show_all else None
            if earlier is not None:
                earlier["also"] = ",".join(x for x in (earlier.get("also", ""), info["name"]) if x)
                omitted.append(r)
                continue
            kept.append(r)
        limit = int(info.get("max_rows", 0) or 0)
        shown = kept[:limit] if limit > 0 else kept
        if not show_all:
            for r in shown:
                if r.get("ticker"):
                    shown_at.setdefault(r["key_symbol"], r)
        out.append({"info": info, "rows": kept, "shown": shown, "omitted": omitted, "all": rows})
    groups = members(secs)
    for lv in out:
        if lv["info"].get("show") != "all":
            continue
        held = {r["key_symbol"] for r in lv["all"] if r.get("ticker")}
        for other in out:                                    # the firing lists' rows: + "0b"
            if other is lv or other["info"].get("show") == "all":
                continue
            for r in other["all"]:
                if r["key_symbol"] in held:
                    r["also"] = ",".join(x for x in (r.get("also", ""), str(lv["info"].get("label", ""))) if x)
        for r in lv["all"]:
            if not r.get("ticker"):
                continue
            where = [_list_short(o["info"]) for o in out if o is not lv
                     and any(x["key_symbol"] == r["key_symbol"] for x in o["shown"])]
            where += [f"{k} {SECTION_SHORT[k]}" for k in sorted(groups) if isinstance(k, int)
                      and k in SECTION_SHORT and k != r.get("section") and r["key_symbol"] in groups[k]]
            r["also"] = ", ".join(where)
    return out


def _provisional_row(name: str, levels: dict | None, reason: list[str], close, csv: dict, keep: bool = False
                     ) -> dict:
    """A ZONE / EVENT row of section 0: provisional levels (pa_scanner/provisional.py), or blank
    prices and FLAGS "no valid levels" when there are none or they failed the level check.
    ``keep`` (show = "all"): levels that failed keep their numbers, flagged (_flagged)."""
    close = float("nan") if close is None else float(close)
    if keep and levels and levels.get("invalid") and not pd.isna(levels.get("entry", float("nan"))):
        bad = dict(levels, invalid="")
        return _flagged(_provisional_row(name, bad, reason, close, csv), levels["invalid"])
    if not levels or levels.get("invalid"):
        why = (levels or {}).get("invalid") or "no rule fits"
        return dict(symbol=name, entry=float("nan"), sl=float("nan"), sl_pct=float("nan"), t1=float("nan"),
                    t2=float("nan"), t3=float("nan"), score="-", reason=reason, flags=[NO_VALID],
                    alert=False, rule_ok=True, style="setup", csv={**csv, "levels_invalid": why}, close=close,
                    invalid="", hidden="")
    row = _trade(name, levels["entry"], levels["sl"], levels["t1"], levels["t2"], levels["t3"],
                 provisional.score_text(levels), reason, list(levels["flags"]), close=close,
                 csv={**csv, "t3_basis": levels["t3_basis"], "provisional": True,
                      "levels_how": " | ".join(levels["how"])})
    row["provisional"] = True
    return row


def curated_hidden(result, daily: dict, secs: Sections, rows: list[dict], info: dict | None = None
                   ) -> tuple[list[str], int]:
    """A firing list's hidden rows: (level-check reasons of listed stocks whose every signal
    failed it, number of stocks whose only valid signal is a WATCH hidden by show_watch =
    false)."""
    info = info if info is not None else curated_info(result.candidates.attrs)
    show_watch = (view(daily)["curated_show_watch"] if (info or {}).get("curated")
                  else bool((info or {}).get("show_watch", True)))
    shown = {r["symbol"] for r in rows}
    reasons, watch = [], 0
    for e in (info or {}).get("entries") or []:
        if not e.get("symbol") or e["name"] in shown:
            continue
        name = stock(e["symbol"])
        mine = [r for k in (1, 2, 3) for r in secs.all.get(k, []) if r["symbol"] == name]
        if not mine:
            continue
        if not show_watch and any(not r["invalid"] and r["style"] == "watch" for r in mine):
            watch += 1
        else:
            reasons.append(next((r["invalid"] for r in mine if r["invalid"]), "no valid levels"))
    return reasons, watch


def _names(items: list[str], show: int = 10) -> str:
    return ", ".join(items[:show]) + (f", +{len(items) - show}" if len(items) > show else "")


def curated_status(attrs: dict, session: dt.date, entries: list[dict] | None = None) -> list[str]:
    """Lines under a firing list's title: its stocks not scanned today, and why."""
    entries = curated_entries(attrs) if entries is None else entries
    by_symbol = {e["symbol"]: e for e in entries if e.get("symbol")}
    skipped = {r["symbol"]: r for r in attrs.get("skipped_rows") or [] if r["symbol"] in by_symbol}
    stale = [by_symbol[s]["name"] for s, r in skipped.items() if r["reason"] == "stale"]
    other = [f"{by_symbol[s]['name']} ({r['detail']})" for s, r in skipped.items()
             if r["reason"] not in ("stale",)]
    out = []
    if stale:
        out.append(f"No bar for {cards.short_day(session)} (not scanned): {_names(stale)}.")
    new = [f"{e['name']} {e['bars']} bar{'s' if e['bars'] != 1 else ''}" for e in entries if e["status"] == "too new"]
    if new:
        out.append(f"Too new (under {curated.MIN_BARS} bars): {_names(new)}.")
    if other:
        out.append(f"Not scanned: {_names(other, 5)}.")
    lost: dict[str, list[str]] = {}
    for e in entries:
        if e["status"] == "not found":
            lost.setdefault(e.get("reason") or curated.NOT_ON_YAHOO, []).append(e["name"])
    for reason, names in lost.items():
        out.append(f"Not found, {reason}: {_names(names)}." if reason != curated.NOT_ON_YAHOO
                   else f"Not found on Yahoo (NSE or BSE): {_names(names)}.")
    return out


def near_lines(result, rows: list[dict], secs: dict, entries_: list[dict] | None = None) -> list[str]:
    """Up to NEAR_ROWS listed stocks closest below a watch level (WATCH rows) or, when quiet,
    below the cloud top, within NEAR_PCT: 'Near: TITAN 1.2% below its watch level 3,620.00'."""
    attrs = result.candidates.attrs
    entries_ = curated_entries(attrs) if entries_ is None else entries_
    entries = {stock(e["symbol"]): e for e in entries_ if e.get("symbol")}
    firing = {r["symbol"] for r in rows}
    found = []
    for r in (secs.all[2] if isinstance(secs, Sections) else secs[2][2]):
        e = entries.get(r["symbol"])
        close = (r.get("csv") or {}).get("close")
        if (e is None or r["style"] != "watch" or r.get("invalid") or close is None or pd.isna(close)
                or not close > 0):
            continue
        found.append(((r["entry"] / close - 1) * 100, e["name"], "its watch level", r["entry"]))
    for symbol, ev in (attrs.get("curated_events") or {}).items():
        e = entries.get(stock(symbol))
        top, close = ev.get("cloud_top", float("nan")), ev.get("close", float("nan"))
        if e is None or e["name"] in firing or pd.isna(top) or pd.isna(close) or not 0 < close < top:
            continue
        found.append(((top / close - 1) * 100, e["name"], "the cloud top", top))
    found = sorted(x for x in found if 0 <= x[0] <= NEAR_PCT)[:NEAR_ROWS]
    return [f"Near: {name} {dist:.1f}% below {what} {price(level)}" for dist, name, what, level in found]


def themes_line(entries: list[dict], rows: list[dict], show: int = THEMES_SHOWN) -> list[str]:
    """'Themes active today: Defence & aerospace 7 of 31, Power equipment 5 of 18, ...': per theme
    group, the stocks with a section 0 row of all the group's listed stocks; groups with any,
    by active share (then count), the top ``show``; wrapped at LINE_WIDTH. [] without themes."""
    total: dict[str, int] = {}
    group_of = {}
    for e in entries:
        group = e.get("theme_group") or ""
        if group:
            total[group] = total.get(group, 0) + 1
            group_of[e["name"]] = group
    if not total:
        return []
    active: dict[str, int] = {}
    for r in rows:
        group = group_of.get(r["symbol"])
        if group:
            active[group] = active.get(group, 0) + 1
    if not active:
        return ["Themes active today: none"]
    top = sorted(active, key=lambda g: (-active[g] / total[g], -active[g], g))[:show]
    head = "Themes active today: "
    items = [f"{g} {active[g]} of {total[g]}" for g in top]
    out, line = [], head
    for k, item in enumerate(items):
        text = item + ("," if k < len(items) - 1 else "")
        if line.strip() and len(line) + len(text) + 1 > LINE_WIDTH and line != head:
            out.append(line.rstrip())
            line = " " * len(head)
        line += text + " "
    out.append(line.rstrip())
    return out


def _list_columns(info: dict, shown: list[dict]) -> list[str]:
    if info.get("show") == "all":
        base = list(LIST_COLUMNS)
    else:
        base = list(CURATED_COLUMNS)
        if any(r.get("call") for r in shown):
            base.insert(base.index("STOCK") + 1, "CALL")
    return [c for c in base if not (c == "NOTE" and not any(r.get("note") for r in shown))
            and not (c == "THEME" and not any(r.get("theme_short") for r in shown))
            and not (c == "CALL" and not any(r.get("call") for r in shown))
            and not (c == "ALSO" and info.get("show") == "all" and not any(r.get("also") for r in shown))]


def list_title(info: dict) -> str:
    return CURATED_TITLE if info.get("curated") else str(info.get("name", "")).upper()


def list_section(result, daily: dict, secs: dict, lv: dict, color: bool = False) -> list[str]:
    """One watch list as text lines ([] without entries); ``lv``: a list_views item."""
    attrs = result.candidates.attrs
    info = lv["info"]
    entries = list(info.get("entries") or [])
    if not entries:
        return []
    session = dt.date.fromisoformat(attrs["session"])
    rows, shown = lv["rows"], lv["shown"]
    label = info.get("label", "0")
    show_all = info.get("show") == "all"
    columns = _list_columns(info, shown)
    if show_all:
        about = f" ({info['about']})" if info.get("about") else ""
        head = f"{info['name']}{about}: {len(entries)} stock{'s' if len(entries) != 1 else ''}"
        out = ["", _paint(rule(f"{label}. {list_title(info)}"), BOLD, color), head]
        out += trade_table(shown, label, {}, color, columns=columns, spacing=LIST_GAPS) if shown else ["None to show."]
        if len(rows) > len(shown):
            out.append(f"   {len(rows) - len(shown)} more: output/{session.isoformat()}/{info.get('key', 'list')}.csv")
        return out
    count = f"{len(shown)} of {len(rows)}" if len(rows) > len(shown) else f"{len(rows)}"
    out = ["", _paint(rule(f"{label}. {list_title(info)} ({count})"), BOLD, color)]
    out += curated_status(attrs, session, entries)
    out += themes_line(entries, rows)
    out += trade_table(shown, label, {}, color, columns=columns) if rows else ["None today."]
    if len(rows) > len(shown):
        name = CURATED_FILE if info.get("curated") else f"{info.get('key', 'list')}.csv"
        out.append(f"   {len(rows) - len(shown)} more: output/{session.isoformat()}/{name}")
    if lv["omitted"]:
        out.append(f"Shown above in an earlier list: {_names([r['symbol'] for r in lv['omitted']])}.")
    if isinstance(secs, Sections):
        bad, watch = curated_hidden(result, daily, secs, rows + lv["omitted"], info)
        key = "curated" if info.get("curated") else f'lists "{info["name"]}"'
        if bad:
            out.append(_paint(f"hidden {len(bad)} invalid row{'s' if len(bad) != 1 else ''} "
                              f"({levels.summary(bad)}) - pa stock SYMBOL for detail", DIM, color))
        if watch:
            out.append(_paint(f"+ {watch} WATCH row{'s' if watch != 1 else ''} hidden "
                              f"(config: {key}.show_watch = true)", DIM, color))
    eligible = set(attrs.get("eligible") or [])
    scanned = [e for e in entries if e.get("symbol") in eligible]
    firing = {r["symbol"] for r in rows + lv["omitted"]}
    quiet = sum(1 for e in scanned if e["name"] not in firing)
    if info.get("curated"):
        out.append(f"Quiet today: {quiet} of {len(entries)} curated (pa curated to see the list)")
    else:
        out.append(f'Quiet today: {quiet} of {len(entries)} (pa list "{info["name"]}" to see the list)')
    out += near_lines(result, rows, secs, entries)
    return out


def curated_section(result, daily: dict, secs: dict, color: bool = False,
                    rows: list[dict] | None = None) -> list[str]:
    """Section 0, the curated list alone, as text lines ([] without a curated list)."""
    info = curated_info(result.candidates.attrs)
    if not info:
        return []
    rows = curated_rows(result, daily, secs) if rows is None else rows
    limit = int(info.get("max_rows", 0) or 0)
    return list_section(result, daily, secs, {"info": info, "rows": rows, "omitted": [], "all": rows,
                                              "shown": rows[:limit] if limit > 0 else rows}, color)


# ---- the whole text -----------------------------------------------------------------------------

def rule(title: str) -> str:
    head = f"---- {title} "
    return head + "-" * max(4, 78 - len(head))


def header(attrs: dict, session: dt.date, color: bool = False) -> list[str]:
    """2 lines."""
    stale = list(attrs.get("stale_symbols") or [])
    upd = attrs.get("update") or {}
    missing = int(upd.get("missing", len(stale))) if upd else len(stale)
    head = (f"NSE DAILY | data {cards.long_day(session)} | orders {cards.short_day(next_nse_session(session))} | "
            f"{attrs.get('scanned', 0):,} scanned | ")
    show = 5
    while True:                                 # at most 5 names, fewer if the line gets too long
        names = stale[:show]
        more = f", +{len(stale) - show}" if len(stale) > show else ""
        miss = f"{missing:,} missing" + (f" ({', '.join(names)}{more})" if names else "")
        if len(head + miss) <= LINE_WIDTH or show <= 1:
            break
        show -= 1
    first = head + miss
    second = NOT_PROVEN
    late = (attrs.get("stale") or 0) > STALE_WARN_SHARE * (attrs.get("with_data") or 0)
    if late:
        second += " Data incomplete: run pa again later."
    return [_paint(first, BOLD, color), _paint(second, YELLOW, color) if late else second]


def journal_lines(info: dict) -> list[str]:
    """2 lines."""
    first = (f"Open paper trades: {info['open']} ({info['waiting']} waiting); since the last run "
             f"{info['filled']} filled, {info['t1']} hit T1, {info['t2']} hit T2, {info['stopped']} stopped.")
    if info["closed"] < journal.MIN_CLOSED:
        judged = f"Too early to judge ({info['closed']} closed of ~{journal.MIN_CLOSED} needed)."
    elif info.get("too_early"):
        judged = f"Too early to judge (needs {journal.MIN_DAYS} calendar days). Against random stocks: pa journal."
    else:
        judged = "Against random stocks: pa journal."
    return [first, (info["summary"] + ". " if info.get("summary") else "") + judged]


def render(result, daily: dict, color: bool = False, fo: set[str] | None = None) -> str:
    c = result.candidates
    session = dt.date.fromisoformat(c.attrs["session"])
    v = view(daily)
    secs = sections(result, daily, fo)
    groups = members(secs)
    marks = curated_marks(c.attrs)
    views = list_views(result, daily, secs)
    head = header(c.attrs, session, color)
    block = focus.lines(focus.pick(secs, [r for lv in views for r in lv["rows"]], v["focus"]), color)
    if v["focus"]["only"]:
        return "\n".join(head[:1] + [""] + block + [""] + journal_lines(result.journal)[1:])
    out = head + [""] + block
    for lv in views:
        out += list_section(result, daily, secs, lv, color)
    for key, (title, kind, rows) in secs.items():
        num = key if isinstance(key, int) else int(str(key)[0])
        limit = int(daily.get(ROW_KEYS[num], 15))          # 0 (or less): every row
        total = len(rows)
        if limit <= 0:
            limit = total
        shown = rows[:limit] if kind == "trade" else rows.head(limit)
        count = f"{len(shown)} of {total}" if total > len(shown) else f"{total}"
        out += ["", _paint(rule(f"{key}. {title} ({count})"), BOLD, color)]
        if not total:
            out.append("None today.")
        else:
            out += (trade_table(shown, key, groups, color, marks) if kind == "trade"
                    else zone_table(shown, key, groups, color, marks))
            if total > len(shown):
                out.append(f"   {total - len(shown)} more: output/{session.isoformat()}/{FILES[num]}")
        out += hidden_lines(secs, key, color)
    out += ["", _paint(rule("5. JOURNAL"), BOLD, color)] + journal_lines(result.journal)
    starred = any(r["symbol"] in marks for key, (_, kind, rows) in secs.items() if kind == "trade" for r in rows) \
        or any(len(rows) and "symbol" in rows and rows["symbol"].map(stock).isin(marks).any()
               for _, kind, rows in secs.values() if kind == "zone")
    out += ["", FOOTER + ((CURATED_FOOTER if len(views) < 2 else LISTS_FOOTER) if starred else "")]
    return "\n".join(out)


# ---- CSV ------------------------------------------------------------------------------------------

def write_csvs(result, daily: dict, out_dir: Path, fo: set[str] | None = None) -> Path:
    """Every row of every section, one file per section, in output/<date>/ (overwritten)."""
    session = result.candidates.attrs["session"]
    folder = Path(out_dir) / session
    folder.mkdir(parents=True, exist_ok=True)
    secs = sections(result, daily, fo)
    groups = members(secs)
    for key, (_, kind, rows) in secs.items():
        if not isinstance(key, int):
            continue
        rows = secs.all.get(key, rows)                       # hidden rows too, with the reason
        if kind == "zone":
            frame = rows.copy()
            if not frame.empty:
                frame.insert(0, "rank", range(1, len(frame) + 1))
                frame["also"] = [also(s, key, groups) for s in frame["symbol"]]
        else:
            frame = pd.DataFrame([{
                "rank": n, "stock": r["symbol"], "entry": r["entry"], "alert": r["alert"], "sl": r["sl"],
                "sl_pct": round(r["sl_pct"], 2), "t1": r["t1"], "t2": r["t2"], "t3": r["t3"], "score": r["score"],
                "reason": ", ".join(r["reason"]), "flags": ", ".join(r["flags"]),
                "also": also(r["symbol"], key, groups), "rule_ok": r["rule_ok"], "hidden": r.get("hidden", ""),
                **r["csv"]}
                for n, r in enumerate(rows, 1)], columns=None if rows else
                ["rank", "stock", "entry", "alert", "sl", "sl_pct", "t1", "t2", "t3", "score", "reason", "flags",
                 "also", "rule_ok", "hidden"])
        frame.to_csv(folder / FILES[key], index=False, float_format="%.4f")
    eligible = set(result.candidates.attrs.get("eligible") or [])
    for lv in list_views(result, daily, secs):
        info = lv["info"]
        entries = list(info.get("entries") or [])
        rows = lv["all"]
        by_entry = {e["name"]: e for e in entries}
        name = CURATED_FILE if info.get("curated") else f"{info.get('key') or 'list'}.csv"
        if info.get("show") == "all":                       # every stock, in table order, with its levels
            pd.DataFrame([{
                "rank": n, "stock": r["symbol"], "ticker": r["ticker"],
                "name": by_entry.get(r["symbol"], {}).get("company", ""), "call": r.get("call", ""),
                "when": r.get("when", ""), "note": r.get("note", ""), "close": r.get("close"), "what": r["what"],
                "plan": r.get("plan_code", ""), "entry": r["entry"], "to_entry": round(to_entry(r["entry"],
                                                                                            r.get("close")), 2),
                "sl": r["sl"], "sl_pct": round(r["sl_pct"], 2), "t1": r["t1"], "t2": r["t2"], "t3": r["t3"],
                "reason": ", ".join(r["reason"]), "flags": ", ".join(r["flags"]), "also": r.get("also", ""),
                "check": r.get("check", ""), "focus": "no" if r.get("no_focus") else "",
                "how": (r.get("csv") or {}).get("plan_how") or (r.get("csv") or {}).get("levels_how", "")}
                for n, r in enumerate(rows, 1)]).to_csv(folder / name, index=False, float_format="%.4f")
            continue
        by_name = {r["symbol"]: r for r in rows if r["what"] != QUIET}
        omitted = {r["symbol"] for r in lv["omitted"]}
        out = []
        for n, r in enumerate([r for r in rows if r["what"] != QUIET], 1):
            e = by_entry.get(r["symbol"], {})
            out.append({"rank": n, "stock": r["symbol"], "ticker": r["ticker"], "name": e.get("company", ""),
                        "theme_group": e.get("theme_group", ""), "theme": e.get("theme", ""),
                        "style": e.get("style", ""), "call": e.get("call", ""), "when": e.get("when", ""),
                        "note": r["note"], "what": r["what"],
                        "entry": r["entry"], "alert": r["alert"], "sl": r["sl"], "sl_pct": round(r["sl_pct"], 2),
                        "t1": r["t1"], "t2": r["t2"], "t3": r["t3"], "score": r["score"],
                        "reason": ", ".join(r["reason"]), "flags": ", ".join(r["flags"]),
                        "signals": " ".join(r["signals"]), "events": ", ".join(r["events"]),
                        "rule_ok": r["rule_ok"], "status": "firing",
                        "shown_in": "an earlier list" if r["symbol"] in omitted else ""})
        quiet = {r["symbol"]: r for r in rows if r["what"] == QUIET}
        for e in entries:
            if e["name"] in by_name:
                continue
            status = ("quiet" if e.get("symbol") in eligible else e["status"] if e["status"] != "ok"
                      else "not scanned")
            q = quiet.get(e["name"])
            out.append({"rank": "", "stock": e["name"], "ticker": e.get("ticker", ""),
                        "name": e.get("company", ""), "theme_group": e.get("theme_group", ""),
                        "theme": e.get("theme", ""), "style": e.get("style", ""), "call": e.get("call", ""),
                        "when": e.get("when", ""), "note": e.get("note", ""), "status": status,
                        "reason": ", ".join(q["reason"]) if q else "", "flags": ", ".join(q["flags"]) if q else "",
                        "why": e.get("reason", "")})
        pd.DataFrame(out).to_csv(folder / name, index=False, float_format="%.4f")
    if result.candidates.attrs.get("early"):                       # broke out (late): CSV only
        late = [r for r in early.rows(result.candidates) if r["stage"] == "BROKE OUT"]
        pd.DataFrame([{k: r.get(k) for k in ("symbol", "pattern_name", "accum", "pivot", "close", "broke_date",
                                             "broke_volx")} for r in late]).to_csv(
            folder / "2_early_broke_out.csv", index=False, float_format="%.4f")
    return folder
