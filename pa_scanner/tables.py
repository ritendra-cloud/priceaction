"""`pa`: the shortlist view, one compact table per module.

    NSE DAILY | data Tue 8 Dec 2026 | orders Wed 9 Dec | 993 scanned | 3 missing (A, B, C)
    Not proven to make money: shortlist only, check the chart.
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

Each section is also written in full to output/<date>/<n>_<name>.csv (``write_csvs``).
Nothing is computed here that the scan did not compute, except TREND/20 (display only).
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pandas as pd

from pa_scanner import cards, early, journal, zones
from pa_scanner.data.calendar import next_nse_session
from pa_scanner.engine import band_cloud
from pa_scanner.terminal import BOLD, DIM, GREEN, RESET, STALE_WARN_SHARE, YELLOW, fmt_inr, stock

LINE_WIDTH = 130
REASON_MAX, FLAGS_MAX = 40, 30
TITLES = {1: "PRICE ACTION + SMC SETUPS", 2: "EARLY ACCUMULATION", 3: "BAND + CLOUD PULLBACKS",
          4: "DISCOUNT ZONES, TURNING UP"}
FILES = {1: "1_setups.csv", 2: "2_early.csv", 3: "3_band.csv", 4: "4_zones.csv"}
ROW_KEYS = {1: "rows_setups", 2: "rows_early", 3: "rows_band", 4: "rows_zones"}
TRADE_COLUMNS = ["#", "STOCK", "ENTRY", "SL", "SL%", "T1", "T2", "T3", "SCORE", "REASON", "FLAGS", "ALSO"]
ZONE_COLUMNS = ["#", "STOCK", "CLOSE", "POS%", "RANGE", "TO BOTTOM", "TO EQ", "STRUCTURE", "BULL OB", "ALSO"]
NOT_PROVEN = "Not proven to make money: shortlist only, check the chart."
FOOTER = "Detail: pa stock SYMBOL | record: pa take/skip SYMBOL"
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
    return "-" if x is None or pd.isna(x) else fmt_inr(float(x))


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
           csv=None) -> dict:
    sl_pct = abs(float(entry) - float(sl)) / float(entry) * 100 if not pd.isna(sl) else float("nan")
    return dict(symbol=stock(symbol), entry=float(entry), sl=float(sl), sl_pct=sl_pct, t1=t1, t2=t2, t3=t3,
                score=score, reason=reason, flags=flags, alert=alert, rule_ok=bool(rule_ok), style=style,
                csv=csv or {})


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
                          rule_ok=not _false(r.get("rule_ok")), csv=_candidate_csv(r)))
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
                          csv={**_candidate_csv(r), "trend": score}))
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
                          rule_ok=rule_ok, style="trigger" if trigger else "watch", csv=csv))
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

def sections(result, daily: dict, fo: set[str] | None = None) -> dict:
    """{key: (title, kind, rows)} in display order; key 1-4 (+ "1b" sells, "4b" falling)."""
    c = result.candidates
    out = {1: (TITLES[1], "trade", setup_rows(c))}
    if daily.get("show_shorts"):
        out["1b"] = ("SELL SETUPS, F&O ONLY", "trade", setup_rows(c, long=False, fo=fo))
    out[2] = (TITLES[2], "trade", early_rows(c))
    out[3] = (TITLES[3], "trade", band_rows(c))
    out[4] = (TITLES[4], "zone", zone_rows(result.zone_rows))
    if daily.get("show_falling"):
        out["4b"] = ("DISCOUNT ZONES, STILL FALLING", "zone", zone_rows(result.zone_rows, falling=True))
    return out


def members(secs: dict) -> dict[int, set[str]]:
    """Stocks in each numbered section (every row, not only those shown)."""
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


def trade_table(rows: list[dict], key, groups: dict, color: bool = False) -> list[str]:
    """Header + one line per row (sections 1-3), at most LINE_WIDTH characters."""
    def build(reason_limit: int, flags_limit: int) -> list[list[str]]:
        body = []
        for n, r in enumerate(rows, 1):
            entry = price(r["entry"]) + ("a" if r["alert"] else "")
            reason = r["reason"][0] if r["style"] in ("trigger", "watch") else join_tags(r["reason"], reason_limit)
            if len(reason) > reason_limit:                 # early rows: one pre-joined string
                reason = join_tags(reason.split(", "), reason_limit)
            body.append([str(n), r["symbol"], entry, price(r["sl"]),
                         "-" if pd.isna(r["sl_pct"]) else f"{r['sl_pct']:.1f}", target(r["t1"]), target(r["t2"]),
                         target(r["t3"]), r["score"], reason, join_tags(r["flags"], flags_limit),
                         also(r["symbol"], key, groups)])
        return body

    right = {0, 2, 3, 4, 5, 6, 7, 8}
    gaps = [0, 1, 2, 1, 1, 2, 1, 1, 2, 2, 2, 2]
    reason_limit, flags_limit = REASON_MAX, FLAGS_MAX
    body = build(reason_limit, flags_limit)
    widths = _fit(body, TRADE_COLUMNS, right)
    # too wide (long tables: big prices, many flags): cut REASON and FLAGS in proportion
    # (40:30), whole tags first, never below their headers
    while sum(widths) + sum(gaps) > LINE_WIDTH and (reason_limit > len("REASON") or flags_limit > len("FLAGS")):
        if reason_limit / REASON_MAX >= flags_limit / FLAGS_MAX and reason_limit > len("REASON"):
            reason_limit = min(reason_limit, widths[9]) - 1
        else:
            flags_limit = min(flags_limit, widths[10]) - 1
        body = build(reason_limit, flags_limit)
        widths = _fit(body, TRADE_COLUMNS, right)
    out = [_paint(_line(TRADE_COLUMNS, widths, right, gaps), BOLD, color)]
    for cs, r in zip(body, rows):
        text = _line(cs, widths, right, gaps)
        if color:
            if r["style"] == "watch":
                text = _paint(text, DIM, True)
            else:
                start = sum(widths[:1]) + gaps[1]
                name = text[start:start + widths[1]]
                text = text[:start] + _paint(name, GREEN, True) + text[start + widths[1]:]
                if cs[10]:
                    at = text.rfind(cs[10])
                    text = text[:at] + _paint(cs[10], YELLOW, True) + text[at + len(cs[10]):]
        out.append(text)
    return out


def _structure(row) -> str:
    return (row.get("structure") or "-").replace("int ", "")


def zone_table(rows: pd.DataFrame, key, groups: dict, color: bool = False) -> list[str]:
    body = []
    for n, (_, r) in enumerate(rows.iterrows(), 1):
        body.append([str(n), r["symbol"], price(r["close"]), f"{r['pos']:.0f}%",
                     f"{target(r['bottom'])} - {target(r['top'])}", _pct(r["to_bottom"]), _pct(r["to_eq"]),
                     _structure(r), zones._ob_cell(r, True), also(r["symbol"], key, groups)])
    right = {0, 2, 3, 5, 6}
    gaps = [0] + [2] * (len(ZONE_COLUMNS) - 1)
    widths = _fit(body, ZONE_COLUMNS, right)
    out = [_paint(_line(ZONE_COLUMNS, widths, right, gaps), BOLD, color)]
    out += [_line(cs, widths, right, gaps) for cs in body]
    return out


# ---- the whole text -----------------------------------------------------------------------------

def rule(title: str) -> str:
    head = f"---- {title} "
    return head + "-" * max(4, 78 - len(head))


def header(attrs: dict, session: dt.date, color: bool = False) -> list[str]:
    """2 lines."""
    stale = list(attrs.get("stale_symbols") or [])
    upd = attrs.get("update") or {}
    missing = int(upd.get("missing", len(stale))) if upd else len(stale)
    names = stale[:5]
    more = f", +{len(stale) - 5}" if len(stale) > 5 else ""
    miss = f"{missing:,} missing" + (f" ({', '.join(names)}{more})" if names else "")
    first = (f"NSE DAILY | data {cards.long_day(session)} | orders {cards.short_day(next_nse_session(session))} | "
             f"{attrs.get('scanned', 0):,} scanned | {miss}")
    second = NOT_PROVEN
    late = (attrs.get("stale") or 0) > STALE_WARN_SHARE * (attrs.get("with_data") or 0)
    if late:
        second += " Data incomplete: run pa again later."
    return [_paint(first, BOLD, color), _paint(second, YELLOW, color) if late else second]


def journal_lines(info: dict) -> list[str]:
    """2 lines."""
    first = (f"Open paper trades: {info['open']} ({info['waiting']} waiting); since the last run "
             f"{info['filled']} filled, {info['t1']} hit T1, {info['t2']} hit T2, {info['stopped']} stopped.")
    judged = (f"Too early to judge ({info['closed']} closed of ~{journal.MIN_CLOSED} needed)."
              if info["closed"] < journal.MIN_CLOSED else "Enough closed trades to judge: pa journal.")
    return [first, (info["summary"] + ". " if info.get("summary") else "") + judged]


def render(result, daily: dict, color: bool = False, fo: set[str] | None = None) -> str:
    c = result.candidates
    session = dt.date.fromisoformat(c.attrs["session"])
    secs = sections(result, daily, fo)
    groups = members(secs)
    out = header(c.attrs, session, color)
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
            continue
        out += (trade_table(shown, key, groups, color) if kind == "trade" else zone_table(shown, key, groups, color))
        if total > len(shown):
            out.append(f"   {total - len(shown)} more: output/{session.isoformat()}/{FILES[num]}")
    out += ["", _paint(rule("5. JOURNAL"), BOLD, color)] + journal_lines(result.journal)
    out += ["", FOOTER]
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
                "also": also(r["symbol"], key, groups), "rule_ok": r["rule_ok"], **r["csv"]}
                for n, r in enumerate(rows, 1)], columns=None if rows else
                ["rank", "stock", "entry", "alert", "sl", "sl_pct", "t1", "t2", "t3", "score", "reason", "flags",
                 "also", "rule_ok"])
        frame.to_csv(folder / FILES[key], index=False, float_format="%.4f")
    if result.candidates.attrs.get("early"):                       # broke out (late): CSV only
        late = [r for r in early.rows(result.candidates) if r["stage"] == "BROKE OUT"]
        pd.DataFrame([{k: r.get(k) for k in ("symbol", "pattern_name", "accum", "pivot", "close", "broke_date",
                                             "broke_volx")} for r in late]).to_csv(
            folder / "2_early_broke_out.csv", index=False, float_format="%.4f")
    return folder
