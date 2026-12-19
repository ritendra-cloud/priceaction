"""Your curated stock list: read it, find each stock's data, and today's events.

The list is config.toml [curated] file (default universe/curated.csv). Any of
these formats, detected from the text:

    lines        one symbol per line (.txt or .csv), with or without a header;
                 a second cell on the line is a note ("RELIANCE,core")
    csv          a CSV with a Symbol column; Note / Group / Tag / Comment /
                 Sector / Category columns are shown as NOTE; Theme (a fine
                 theme, grouped by pa_scanner/themes.py) and Style
                 (sme_high_risk, recent_listing, ...) columns are kept; a
                 Series column (SM / ST / BE / BZ, blank or EQ for EQ) is a series
                 hint (a .BO row may carry its BSE group there: ignored), a
                 Name / Company column is the company name (pa curated, curated.csv)
    tradingview  a TradingView watchlist export: "NSE:RELIANCE,NSE:TCS" and
                 "###Section" tokens (comma or line separated); a ### token is
                 the group (NOTE) of the symbols after it; "_" means "-"

Symbols may be bare (RELIANCE), Yahoo style (RELIANCE.NS, ASMTEC.BO) or carry
an SME / trade-to-trade suffix (EFFWA-SM.NS: name EFFWA, series SM), normalised
with pa_scanner.data.symbols. A stock without a series hint that trades only
in a non-EQ series in the latest stored NSE bhavcopy gets that series.

Resolution (``resolve``): for each stock the Yahoo tickers below are tried in
order; the first with at least MIN_BARS bars (from its latest price break) is
used. Stored files are used as they are; a ticker without enough stored bars
is downloaded once (``download=True``; Yahoo's "no data" marker stops repeats
for 24 h) before moving to the next.

    NSE name          NAME.NS, NAME.BO
    SME / BE name     NAME.NS, NAME-SM.NS (or -BE / -ST / -BZ), NAME.BO
    given as .BO      NAME.NS, NAME.BO (a numeric BSE code: only NAME.BO)

No ticker with MIN_BARS bars: the longest one is kept as "too new: N bars"
(not scanned), or the stock is "not found" (``Resolved.reason``: "no data source
(new SME listing)" for an SM / ST stock, else "not on Yahoo (NSE or BSE)").

BSE history (``splice``): a stock with NSE data shorter than FULL_BARS (listed on
NSE recently) that traded on BSE before gets its BSE bars (NAME.BO) in front of
the NSE ones (pa_scanner.data.bse.splice_bse: refused when the median close
difference over the first 5 common days is above 1%). It is then scanned on
NSE data with the BSE history in front (scanner.scan ``splice``), also when
the NSE data alone has fewer than MIN_BARS bars. The daily run always scans the
resolved stocks, even outside the configured universe, without the price and
turnover filters (only MIN_BARS bars and the latest session's bar).

NSE bhavcopy history (``nse_history``, before the BSE splice): a stock in the latest NSE
bhavcopy whose NSE file has fewer than FULL_BARS bars (SME stocks: Yahoo keeps almost no
history for NAME-SM.NS) gets the bars of the last 300 sessions' bhavcopies on the dates
its file lacks (pa_scanner/data/nse_history.py; raw prices, refused when the stored closes
differ by more than 1%), then is resolved again. The bhavcopies are downloaded once and
cached in data/nse_eod/.

``events``: what happened on a stock's last bar (CHoCH / BOS up, band turned
green, cloud breakout, equal lows swept, tapped a bullish order block), for the
EVENT rows of section 0 (pa_scanner/tables.py).
"""

from __future__ import annotations

import csv
import io
import logging
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from pa_scanner import DATA_DIR, PROJECT_ROOT
from pa_scanner.data.bse import splice_bse
from pa_scanner.engine.smc import SWEEP_BARS
from pa_scanner.data.symbols import canonical_symbol, normalize_market_symbol, resolve_symbol_identity

LOGGER = logging.getLogger(__name__)

MIN_BARS = 60                 # curated stocks are scanned from 60 bars (the others: min_bars)
FULL_BARS = 250               # below this: "new listing" (stats come from the whole universe)
SERIES = ("SM", "ST", "BE", "BZ")
SYMBOL_COLUMNS = ("symbol", "symbols", "ticker", "tradingsymbol", "scrip", "stock")
NOTE_COLUMNS = ("note", "notes", "group", "tag", "tags", "comment", "comments", "sector", "category",
                "list", "watchlist", "section")
THEME_COLUMNS = ("theme",)
STYLE_COLUMNS = ("style",)
STYLE_FLAGS = {"sme_high_risk": "SME", "recent_listing": "new listing"}   # section 0 FLAGS
SERIES_COLUMNS = ("series",)
NAME_COLUMNS = ("name", "company", "company name", "company_name")
CALL_COLUMNS = ("call",)                       # a watch list's call (BUY / WAIT), pa_scanner/lists.py
WHEN_COLUMNS = ("when",)
FORMER_COLUMNS = ("former", "old symbol", "old_symbol", "formerly")
OLD_SYMBOL = re.compile(r"\b[Oo]ld [Ss]ymbols?:?\s+([A-Z0-9][A-Z0-9&\-]*)")
NO_SOURCE = "no data source (new SME listing)"
NOT_ON_YAHOO = "not on Yahoo (NSE or BSE)"
VALID = re.compile(r"^[A-Z0-9][A-Z0-9&\-]*$")


# ---- the list -------------------------------------------------------------------------------------

@dataclass
class Entry:
    """One stock of the list."""
    name: str                     # display and NSE name: EFFWA, RELIANCE; BSE-only: ASMTEC, 544516
    exchange: str = "NSE"         # as written: NSE, or BSE for .BO / BSE: symbols
    series: str | None = None     # SM / ST / BE / BZ (None = EQ or unknown)
    note: str = ""
    given: str = ""               # the symbol as written in the file
    company: str = ""             # Name column of a CSV list
    theme: str = ""               # Theme column: a fine theme (defence_electronics)
    style: str = ""               # Style column (sme_high_risk, recent_listing, ...)
    call: str = ""                # Call column of a watch list (BUY / WAIT)
    when: str = ""                # When column of a watch list
    former: str = ""              # old symbols: Former column, or "old symbol X" in the note


def parse_symbol(text: str, series: str | None = None) -> Entry | None:
    """'EFFWA-SM.NS' -> Entry(EFFWA, NSE, SM); 'NSE:BAJAJ_AUTO' -> BAJAJ-AUTO; 'ASMTEC.BO' -> BSE;
    None for an empty / comment / invalid token."""
    raw = str(text or "").strip().strip('"').strip("'").strip()
    t = raw.upper()
    if not t or t.startswith("#"):
        return None
    exchange = "NSE"
    if ":" in t:                                      # TradingView: NSE:RELIANCE, BSE:ASMTEC
        prefix, t = t.split(":", 1)
        exchange = "BSE" if prefix.strip() == "BSE" else "NSE"
        t = t.strip().replace("_", "-")
    if t.endswith(".BO"):
        exchange = "BSE"
    hint = (series or "").strip().upper()
    hint = {"SME": "SM", "EQ": ""}.get(hint, hint)
    if exchange == "NSE":
        ident = resolve_symbol_identity(t if t.endswith(".NS") else f"{canonical_symbol(t)}.NS")
        name = ident.nse_symbol or ident.canonical_symbol
        hint = hint or (ident.series_hint or "")
        name = canonical_symbol(normalize_market_symbol(name))           # LTIM -> LTM
    else:
        name = canonical_symbol(t)
        for suffix in SERIES:
            name = name.removesuffix(f"-{suffix}")
    if not VALID.match(name):
        return None
    return Entry(name=name, exchange=exchange, series=hint if hint in SERIES else None, given=raw)


def _cells(line: str) -> list[str]:
    return next(csv.reader([line]), [])


def detect_format(text: str) -> str:
    """'tradingview', 'csv' (a header with a Symbol column) or 'lines'."""
    tokens = [t.strip() for t in re.split(r"[,\n\r]", text) if t.strip()]
    if any(t.startswith("###") or re.match(r"^(NSE|BSE):", t, re.I) for t in tokens):
        return "tradingview"
    first = next((x for x in text.splitlines() if x.strip()), "")
    header = [c.strip().lower() for c in _cells(first)]
    if any(c in SYMBOL_COLUMNS for c in header) and len(header) > 1:
        return "csv"
    return "lines"


def parse(text: str) -> list[Entry]:
    """Entries of a list file's text, in file order, one per stock (the first wins)."""
    kind = detect_format(text)
    out: list[Entry] = []
    if kind == "tradingview":
        group = ""
        for token in re.split(r"[,\n\r]", text):
            token = token.strip()
            if token.startswith("###"):
                group = token.lstrip("#").strip()
                continue
            entry = parse_symbol(token)
            if entry:
                entry.note = group
                out.append(entry)
    elif kind == "csv":
        reader = csv.DictReader(io.StringIO(text))
        fields = {str(f or "").strip().lower(): f for f in reader.fieldnames or []}
        sym = fields[next(c for c in SYMBOL_COLUMNS if c in fields)]
        notes = [fields[c] for c in NOTE_COLUMNS if c in fields]
        series = next((fields[c] for c in SERIES_COLUMNS if c in fields), None)
        company = next((fields[c] for c in NAME_COLUMNS if c in fields), None)
        theme = next((fields[c] for c in THEME_COLUMNS if c in fields), None)
        style = next((fields[c] for c in STYLE_COLUMNS if c in fields), None)
        call = next((fields[c] for c in CALL_COLUMNS if c in fields), None)
        when = next((fields[c] for c in WHEN_COLUMNS if c in fields), None)
        former = next((fields[c] for c in FORMER_COLUMNS if c in fields), None)
        for row in reader:
            entry = parse_symbol(row.get(sym) or "", (row.get(series) or "") if series else None)
            if entry:
                entry.note = " / ".join(str(row.get(c) or "").strip() for c in notes if str(row.get(c) or "").strip())
                entry.company = str(row.get(company) or "").strip() if company else ""
                entry.theme = str(row.get(theme) or "").strip() if theme else ""
                entry.style = str(row.get(style) or "").strip() if style else ""
                entry.call = str(row.get(call) or "").strip().upper() if call else ""
                entry.when = str(row.get(when) or "").strip() if when else ""
                entry.former = str(row.get(former) or "").strip().upper() if former else ""
                out.append(entry)
    else:
        for n, line in enumerate(text.splitlines()):
            cells = [c.strip() for c in _cells(line)] if line.strip() else []
            if not cells or cells[0].startswith("#"):
                continue
            if n == 0 or not out:
                if cells[0].lower() in SYMBOL_COLUMNS + ("name",):          # a header line
                    continue
            entry = parse_symbol(cells[0])
            if entry:
                entry.note = cells[1] if len(cells) > 1 else ""
                out.append(entry)
    seen: dict[str, Entry] = {}
    for entry in out:
        old = [x.upper() for x in re.split(r"[,;/ ]+", entry.former) if x.strip()] + OLD_SYMBOL.findall(entry.note)
        entry.former = " ".join(x for x in dict.fromkeys(old) if VALID.match(x) and x != entry.name)
        seen.setdefault(entry.name, entry)
    return list(seen.values())


def list_path(cfg: dict | None = None) -> Path:
    """config [curated] file, relative to the project folder."""
    from pa_scanner.config import CURATED_DEFAULTS
    path = Path((cfg or CURATED_DEFAULTS)["file"]).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def read_list(path: str | Path) -> list[Entry]:
    """The list's entries ([] if the file does not exist)."""
    path = Path(path)
    if not path.exists():
        return []
    return parse(path.read_text(encoding="utf-8-sig"))


# ---- add / remove ------------------------------------------------------------------------------------

def _style_ns(text: str) -> bool:
    """True when most symbols in the file are written with .NS."""
    tokens = [e.given.upper() for e in parse(text)]
    return bool(tokens) and sum(t.endswith(".NS") for t in tokens) * 2 >= len(tokens)


def _written(entry: Entry, ns: bool) -> str:
    if entry.exchange == "BSE":
        return f"{entry.name}.BO"
    base = entry.name + (f"-{entry.series}" if entry.series else "")
    return f"{base}.NS" if ns else base


def add(path: str | Path, symbol: str, note: str = "", theme: str = "", style: str = "", call: str = "") -> str:
    """Append ``symbol`` (and ``note``, ``theme``, ``style``, ``call``) in the file's own format;
    a CSV gets a Note / Theme / Style / Call column if it needs one. Returns a one-line message."""
    call = call.strip().upper()
    path = Path(path)
    entry = parse_symbol(symbol)
    if entry is None:
        raise ValueError(f"Not a stock symbol: {symbol!r}")
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    if any(e.name == entry.name for e in parse(text)):
        return f"{entry.name} is already in {path.name}"
    kind = detect_format(text) if text.strip() else "csv"
    if kind == "lines" and call and not note:
        note = call                                     # a plain list keeps the call as its note
    if kind == "lines" and (theme or style) and not note:
        first_cell = (_cells(next((x for x in text.splitlines() if x.strip()), "")) or [""])[0]
        if first_cell.strip().lower() not in SYMBOL_COLUMNS and text.strip():
            note = " ".join(x for x in (theme, style) if x)           # a plain list keeps them as its note
    first = next((x for x in text.splitlines() if x.strip()), "")
    if kind == "lines" and first and (_cells(first) or [""])[0].strip().lower() in SYMBOL_COLUMNS:
        kind = "csv"                                    # a one-column CSV with a Symbol header
    sep = "" if not text or text.endswith("\n") else "\n"
    if kind == "tradingview":
        token = f"{'BSE' if entry.exchange == 'BSE' else 'NSE'}:{entry.name.replace('-', '_')}"
        path.write_text(text.rstrip("\n") + ("," if text.strip() else "") + token + "\n", encoding="utf-8")
        extra = " (TradingView lists have no notes or themes)" if note or theme or style or call else ""
    elif kind == "csv" or not text.strip():
        rows = list(csv.reader(io.StringIO(text))) if text.strip() else [["Symbol"]]
        header = rows[0]
        lower = [h.strip().lower() for h in header]
        sym = next(i for i, h in enumerate(lower) if h in SYMBOL_COLUMNS)

        def column(names: tuple, title: str, value: str) -> int | None:
            at = next((i for i, h in enumerate(lower) if h in names), None)
            if value and at is None:                     # a column is added for it
                header.append(title)
                lower.append(title.lower())
                at = len(header) - 1
            return at

        at = {"note": column(NOTE_COLUMNS, "Note", note), "theme": column(THEME_COLUMNS, "Theme", theme),
              "style": column(STYLE_COLUMNS, "Style", style), "call": column(CALL_COLUMNS, "Call", call)}
        rows = [header] + [r + [""] * (len(header) - len(r)) for r in rows[1:]]
        new = [""] * len(header)
        new[sym] = _written(entry, _style_ns(text))
        for key, value in (("note", note), ("theme", theme), ("style", style), ("call", call)):
            if at[key] is not None:
                new[at[key]] = value
        series_at = next((i for i, h in enumerate(lower) if h in SERIES_COLUMNS), None)
        if series_at is not None and entry.series:
            new[series_at] = entry.series
        out = io.StringIO()
        csv.writer(out, lineterminator="\n").writerows(rows + [new])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(out.getvalue(), encoding="utf-8")
        extra = ""
    else:
        line = _written(entry, _style_ns(text)) + (f",{note}" if note else "")
        path.write_text(text + sep + line + "\n", encoding="utf-8")
        extra = ""
    return f"Added {entry.name} to {path.name}{extra}"


def remove(path: str | Path, symbol: str) -> str:
    """Remove every line / row / token of ``symbol``. Returns a one-line message."""
    path = Path(path)
    entry = parse_symbol(symbol)
    if entry is None or not path.exists():
        return f"{symbol.upper()} is not in the list"
    text = path.read_text(encoding="utf-8-sig")
    kind = detect_format(text)

    def same(token: str) -> bool:
        e = parse_symbol(token)
        return e is not None and e.name == entry.name

    if kind == "tradingview":
        lines = []
        for line in text.splitlines():
            tokens = [t for t in line.split(",") if not same(t.strip())]
            if tokens:
                lines.append(",".join(tokens))
        new = "\n".join(lines) + "\n"
    elif kind == "csv":
        rows = list(csv.reader(io.StringIO(text)))
        lower = [h.strip().lower() for h in rows[0]]
        sym = next(i for i, h in enumerate(lower) if h in SYMBOL_COLUMNS)
        kept = [rows[0]] + [r for r in rows[1:] if not (len(r) > sym and same(r[sym]))]
        out = io.StringIO()
        csv.writer(out, lineterminator="\n").writerows(kept)
        new = out.getvalue()
    else:
        new = "".join(line for line in text.splitlines(keepends=True)
                      if not (line.strip() and same(_cells(line)[0] if _cells(line) else "")))
    if new == text:
        return f"{entry.name} is not in {path.name}"
    path.write_text(new, encoding="utf-8")
    return f"Removed {entry.name} from {path.name}"


def rewrite_symbol(path: str | Path, given: str, written: str, remember: str = "") -> bool:
    """Replace the symbol cell / token written as ``given`` with ``written`` (a confirmed
    correction, pa_scanner/lists.py); every other cell is kept, except that ``remember``
    ("symbol was PRICOL") is added to the row's Note cell in a CSV with one. True when the
    file changed."""
    path = Path(path)
    if not path.exists() or not given or given.strip().upper() == written.strip().upper():
        return False
    text = path.read_text(encoding="utf-8-sig")
    kind = detect_format(text)
    want = given.strip().upper()
    if kind == "tradingview":
        new_entry = parse_symbol(written)
        if new_entry is None:
            return False
        token = f"{'BSE' if new_entry.exchange == 'BSE' else 'NSE'}:{new_entry.name.replace('-', '_')}"
        lines = [",".join(token if t.strip().upper() == want else t for t in line.split(","))
                 for line in text.splitlines()]
        new = "\n".join(lines) + "\n"
    elif kind == "csv":
        rows = list(csv.reader(io.StringIO(text)))
        lower = [h.strip().lower() for h in rows[0]]
        sym = next(i for i, h in enumerate(lower) if h in SYMBOL_COLUMNS)
        note = next((i for i, h in enumerate(lower) if h == "note"), None)
        for r in rows[1:]:
            if len(r) > sym and r[sym].strip().upper() == want:
                r[sym] = written
                if remember and note is not None:
                    r += [""] * (note + 1 - len(r))
                    r[note] = "; ".join(x for x in (r[note].strip(), remember) if x)
        out = io.StringIO()
        csv.writer(out, lineterminator="\n").writerows(rows)
        new = out.getvalue()
    else:
        lines = []
        for line in text.splitlines(keepends=True):
            cells = _cells(line) if line.strip() else []
            if cells and cells[0].strip().upper() == want:
                line = line.replace(cells[0].strip(), written, 1)
            lines.append(line)
        new = "".join(lines)
    if new == text:
        return False
    path.write_text(new, encoding="utf-8")
    return True


# ---- resolution -----------------------------------------------------------------------------------------

@dataclass
class Resolved:
    entry: Entry
    ticker: str | None = None             # store / Yahoo ticker: EFFWA-SM.NS, ASMTEC.BO
    bars: int = 0
    last: str | None = None               # last bar date (ISO)
    tried: list[str] = field(default_factory=list)
    bse_rows: int = 0                     # BSE bars spliced in front of the NSE ones (0: none)
    nse_rows: int = 0                     # bars from NSE bhavcopies in the stored file (0: none)
    history: str = ""                     # what the NSE bhavcopy backfill did, or why not
    splice: str = ""                      # what the splice did, or why it was refused
    former: str = ""                      # a former listing's ticker spliced in front (lists.py)
    former_rows: int = 0                  # its bars in front (0: none)
    found_by: str = ""                    # "name": found by company name (lists.py)
    renamed_from: str = ""                # the symbol as written, when it was corrected
    listed: str = ""                      # the listed company name (and where) of the ticker
    name_check: str = ""                  # confirmed / mismatch: ... / unchecked / name not found
    price_break: str = ""                 # a recent price break in the data (ISO date)
    own_from: str = ""                    # with bars spliced in front: the first bar of its own ticker (ISO)

    @property
    def symbol(self) -> str | None:
        """The scan symbol: RELIANCE (".NS" dropped), ASMTEC.BO (kept)."""
        if not self.ticker:
            return None
        return self.ticker[:-3] if self.ticker.endswith(".NS") else self.ticker

    @property
    def status(self) -> str:
        if not self.ticker:
            return "not found"
        return "ok" if self.bars >= MIN_BARS else "too new"

    @property
    def via_bse(self) -> bool:
        return bool(self.ticker and self.ticker.endswith(".BO"))

    @property
    def reason(self) -> str:
        """Why a stock is not found ("" when it is)."""
        if self.ticker:
            return ""
        return NO_SOURCE if self.entry.series in ("SM", "ST") else NOT_ON_YAHOO

    def as_dict(self) -> dict:
        e = asdict(self.entry)
        return dict(name=e["name"], exchange=e["exchange"], series=e["series"] or "", note=e["note"],
                    given=e["given"], company=e["company"], theme=e["theme"], style=e["style"], ticker=self.ticker or "", symbol=self.symbol or "",
                    bars=self.bars, last=self.last or "", status=self.status, via_bse=self.via_bse,
                    bse_rows=self.bse_rows, splice=self.splice, nse_rows=self.nse_rows, history=self.history,
                    reason=self.reason, call=e["call"], when=e["when"], former=self.former,
                    former_rows=self.former_rows, found_by=self.found_by, renamed_from=self.renamed_from,
                    listed=self.listed, name_check=self.name_check, price_break=self.price_break,
                    own_from=self.own_from)


def tickers(entry: Entry) -> list[str]:
    """The Yahoo tickers to try, in order."""
    name = entry.name
    if entry.exchange == "BSE" and name.isdigit():
        return [f"{name}.BO"]
    out = [f"{name}.NS"]
    if entry.series:
        out.append(f"{name}-{entry.series}.NS")
    out.append(f"{name}.BO")
    for old in (entry.former or "").split():          # the data may still be under an old symbol
        out += [f"{old}.NS", f"{old}.BO"]
    return out


def bhavcopy_series(names, folder: Path | None = None) -> dict[str, str]:
    """{name: series} for names that trade only in a non-EQ series (SM / ST / BE / BZ) in the
    latest stored NSE bhavcopy ({} without one)."""
    folder = Path(folder or DATA_DIR / "nse_eod")
    files = sorted(folder.glob("*.parquet")) if folder.exists() else []
    if not files:
        return {}
    try:
        frame = pd.read_parquet(files[-1], columns=["symbol", "series"])
    except Exception as exc:                       # an unreadable cache file is not fatal
        LOGGER.debug("bhavcopy %s unreadable: %s", files[-1], exc)
        return {}
    frame = frame[frame["symbol"].isin(set(names))]
    out = {}
    for name, group in frame.groupby("symbol"):
        series = set(group["series"].astype(str).str.upper())
        if "EQ" not in series:
            out[name] = sorted(series & set(SERIES))[0] if series & set(SERIES) else ""
    return {k: v for k, v in out.items() if v}


def store_series(store, names) -> dict[str, str]:
    """bhavcopy_series from the bhavcopy cache next to the store (data/nse_eod)."""
    root = getattr(store, "root", None)
    return bhavcopy_series(names, Path(root).parent / "nse_eod") if root else {}


def _load(store, ticker: str) -> pd.DataFrame | None:
    try:
        frame = store.load(ticker)
    except (FileNotFoundError, ValueError, KeyError):
        return None
    return None if frame is None or frame.empty else frame


def _bars(store, ticker: str) -> tuple[int, str | None]:
    try:
        frame = store.load(ticker)
    except (FileNotFoundError, ValueError, KeyError):
        return 0, None
    if frame.empty:
        return 0, None
    return len(frame), frame.index[-1].date().isoformat()


def resolve(entries: list[Entry], store, download: bool = True, series: dict[str, str] | None = None) -> list[Resolved]:
    """One Resolved per entry (see the module docstring). ``series``: extra hints by name
    (bhavcopy_series); ``download``: try Yahoo for tickers without enough stored bars."""
    series = series or {}
    for entry in entries:
        if entry.series is None and entry.exchange == "NSE" and series.get(entry.name):
            entry.series = series[entry.name]
    plans = {e.name: tickers(e) for e in entries}
    downloaded: set[str] = set()
    done: dict[str, Resolved] = {}
    for _round in range(4):                      # at most one download per ticker, in order
        want: list[str] = []
        for entry in entries:
            if entry.name in done:
                continue
            res = Resolved(entry)
            best: tuple[int, str | None, str | None] = (0, None, None)
            waiting = False
            for ticker in plans[entry.name]:
                bars, last = _bars(store, ticker)
                res.tried.append(ticker)
                if bars >= MIN_BARS:
                    res.ticker, res.bars, res.last = ticker, bars, last
                    break
                if download and ticker not in downloaded:
                    want.append(ticker)
                    waiting = True
                    break
                if bars > best[0]:
                    best = (bars, ticker, last)
            if res.ticker is None and waiting:
                continue
            if res.ticker is None and best[1]:
                res.ticker, res.bars, res.last = best[1], best[0], best[2]
            done[entry.name] = res
        if not want:
            break
        want = list(dict.fromkeys(want))
        try:
            store.update(want, nse_fill=False)
        except Exception as exc:                   # no network: use what is stored
            LOGGER.warning("Curated list: download of %d tickers failed: %s", len(want), exc)
        downloaded.update(want)
    out = [done[e.name] for e in entries if e.name in done]
    nse_history(out, store, plans, download=download)
    splice(out, store, download=download, downloaded=downloaded)
    return out


def _pick(res: Resolved, store, plan: list[str]) -> None:
    """Choose again from the stored files (no download): the first ticker with MIN_BARS bars,
    else the longest; ``res`` changes only if that is better."""
    best = (0, None, None)
    for ticker in plan:
        bars, last = _bars(store, ticker)
        if bars >= MIN_BARS:
            best = (bars, ticker, last)
            break
        if bars > best[0]:
            best = (bars, ticker, last)
    bars, ticker, last = best
    if ticker and (bars >= MIN_BARS > res.bars or (res.bars < MIN_BARS and bars > res.bars) or ticker == res.ticker):
        res.ticker, res.bars, res.last = ticker, bars, last


def nse_history(resolved: list[Resolved], store, plans: dict[str, list[str]], download: bool = True) -> None:
    """NSE bhavcopy history (pa_scanner/data/nse_history.py) for stocks whose NSE file has fewer
    than FULL_BARS bars and that are in the latest bhavcopy (SME stocks Yahoo hardly covers),
    in place: bars go into the stored NSE file (NAME-SM.NS for an SM stock without one), then
    the stock is resolved again. No-op for stores without a bhavcopy cache (tests, offline)."""
    from pa_scanner.data import nse_history as hist

    provider = getattr(store, "nse_provider", None) if hasattr(store, "add_bhavcopy_history") else None
    if provider is None or hist.cache_dir(provider) is None:
        return
    listed = hist.latest_symbols(provider)
    todo: list[tuple[Resolved, str]] = []
    for res in resolved:
        entry = res.entry
        if (entry.exchange == "BSE" and entry.name.isdigit()) or entry.name not in listed:
            continue
        nse = [t for t in plans.get(entry.name, []) if t.endswith(".NS")]
        if not nse:
            continue
        stored = {t: _bars(store, t)[0] for t in nse}
        target = max(nse, key=lambda t: (stored[t], -nse.index(t)))
        if stored[target] == 0:
            target = nse[-1] if entry.series else nse[0]          # NAME-SM.NS for an SM stock
        if stored[target] < FULL_BARS:
            todo.append((res, target))
    if todo:
        _backfill(todo, store, provider, plans, download)
    patches = store._load_patches()
    for res in resolved:                       # bhavcopy bars in the file, this run or earlier
        if res.ticker and res.ticker.endswith(".NS"):
            res.nse_rows = len(patches.get(store.ticker(res.ticker), []))


def _backfill(todo: list[tuple[Resolved, str]], store, provider, plans: dict, download: bool) -> None:
    from pa_scanner.data import nse_history as hist

    days = hist.recent_sessions(store)
    found, counts = hist.bars(provider, [res.entry.name for res, _ in todo], days, download=download)
    if counts["downloaded"] or counts["failed"]:
        LOGGER.info("NSE bhavcopies: %d downloaded, %d cached, %d not available",
                    counts["downloaded"], counts["cached"], counts["failed"])
    for res, target in todo:
        rows = found.get(res.entry.name)
        if rows is None:
            res.history = "not in the cached NSE bhavcopies"
            continue
        try:
            added, res.history = store.add_bhavcopy_history(target, rows, tolerance=hist.TOLERANCE)
        except Exception as exc:                   # a bad file must not stop the run
            LOGGER.warning("%s: NSE bhavcopy history not added: %s", target, exc)
            res.history = f"not added: {exc}"
            continue
        _pick(res, store, plans[res.entry.name])


def _nse_ticker(res: Resolved, store) -> str | None:
    """The NSE ticker a stock has stored bars under: the resolved one, or (resolved to .BO, or
    too new) the first NSE ticker of its list with any bars."""
    if res.ticker and res.ticker.endswith(".NS"):
        return res.ticker
    if res.entry.exchange == "BSE" and res.entry.name.isdigit():
        return None
    for ticker in tickers(res.entry):
        if ticker.endswith(".NS") and _bars(store, ticker)[0] > 0:
            return ticker
    return None


def splice(resolved: list[Resolved], store, download: bool = True, downloaded: set | None = None) -> None:
    """BSE history in front of short NSE data (see the module docstring), in place: the stock
    is then scanned on its NSE ticker with ``bars`` = NSE + BSE bars and ``bse_rows`` set."""
    downloaded = set(downloaded or ())
    todo: list[tuple[Resolved, str, str]] = []
    for res in resolved:
        nse = _nse_ticker(res, store)
        if nse is None:
            continue
        bars = _bars(store, nse)[0]
        if 0 < bars < FULL_BARS:
            todo.append((res, nse, f"{res.entry.name}.BO"))
    want = [bse for _, _, bse in todo if bse not in downloaded and _bars(store, bse)[0] == 0]
    if download and want:
        try:
            store.update(list(dict.fromkeys(want)), nse_fill=False)        # bse_fill follows nse_fill
        except Exception as exc:                   # no network: splice what is stored
            LOGGER.warning("Curated list: BSE history download of %d tickers failed: %s", len(want), exc)
    for res, nse, bse in todo:
        frame = _load(store, nse)
        if frame is None:
            continue
        if frame.attrs.get("price_break"):        # BSE bars from before a break are another series
            res.splice = f"not spliced: price break on {frame.attrs['price_break']}"
            continue
        spliced, message = splice_bse(frame, _load(store, bse))
        if spliced is None:
            res.splice = f"not spliced: {message}"
            continue
        if len(spliced) < MIN_BARS:
            res.splice = f"not spliced: {len(spliced)} bars with BSE history (need {MIN_BARS})"
            continue
        res.ticker, res.bars, res.last = nse, len(spliced), frame.index[-1].date().isoformat()
        res.bse_rows, res.splice = int(spliced.attrs.get("bse_rows", 0)), message
        res.own_from = frame.index[0].date().isoformat()


def summary(resolved: list[Resolved]) -> str:
    """'183 listed, 180 resolved (5 SME/BE, 2 via BSE), 3 not found: X, Y, Z'."""
    found = [r for r in resolved if r.ticker]
    missing = [r.entry.name for r in resolved if not r.ticker]
    sme = sum(1 for r in found if r.entry.series)
    bse = sum(1 for r in found if r.via_bse)
    spliced = sum(1 for r in found if r.bse_rows)
    nse = sum(1 for r in found if r.nse_rows >= MIN_BARS // 2 and r.ticker and r.ticker.endswith(".NS"))
    new = [r for r in found if r.status == "too new"]
    text = (f"{len(resolved):,} listed, {len(found):,} resolved ({sme} SME/BE, {bse} via BSE"
            + (f", {spliced} with BSE history" if spliced else "")
            + (f", {nse} with NSE bhavcopy history" if nse else "") + ")")
    if new:
        text += f", {len(new)} too new"
    if missing:
        text += f", {len(missing)} not found: {', '.join(missing)}"
    return text


# ---- today's events -------------------------------------------------------------------------------------

OB_SOURCES = ("swing_bull_ob_", "internal_bull_ob_", "w_bull_ob_")


def _num(a, i) -> float:
    try:
        x = float(a[i])
    except (TypeError, ValueError, IndexError):
        return float("nan")
    return x


def events(prepared: pd.DataFrame, F: dict, band: pd.DataFrame | None = None) -> dict:
    """{"events": [tags of what happened on the last bar], "close", "cloud_top", "details",
    "state"}. ``state``: the last bar's 20 EMA ("ema") and cloud position ("cloud_pos"), for
    the REASON of a watch-list row with no signal (pa_scanner/tables.py state_tag).

    CHoCH up / BOS up today (swing or internal), band turned green (every EMA up today, not
    yesterday), cloud breakout (close above the cloud top today, not yesterday), EQL swept
    (low below yesterday's equal lows, close back above; "low swept" for a new sweep of the
    swing low), tapped bull OB (low into a bullish order block that yesterday's low did not
    reach, close not below it). ``details[tag]``: what pa_scanner/provisional.py needs for
    the tag's levels (the bar, the structure, the order block, the swept level)."""
    i = len(prepared) - 1
    out: list[str] = []
    details: dict[str, dict] = {}
    if i < 1:
        return {"events": out, "close": float("nan"), "cloud_top": float("nan"), "details": details, "state": {}}
    state = {"ema": float(prepared["ema"].iat[i]) if "ema" in prepared else float("nan"),
             "cloud_pos": str(band["cloud_pos"].iat[i] or "") if band is not None and "cloud_pos" in band
             and len(band) == len(prepared) else ""}
    for name in ("swing", "internal"):
        column = F.get(f"{name}_event")
        ev = "" if column is None or len(column) <= i else str(column[i] or "")
        if ev.endswith("_UP"):
            text = ev.replace("CHOCH", "CHoCH").replace("_UP", " up today")
            tag = text if name == "internal" else f"swing {text}"
            out.append(tag)
            details[tag] = {"kind": "structure", "structure": name, "bar": i}
    low, close = prepared["low"].to_numpy(float), prepared["close"].to_numpy(float)
    cloud_top = float("nan")
    if band is not None and len(band) == len(prepared):
        n = len(band.attrs.get("lengths") or [])
        up = band["up_count"].to_numpy(float)
        if n and up[i] >= n and up[i - 1] < n:
            out.append("band green")
            details["band green"] = {"kind": "band", "bar": i}
        top = band["cloud_top"].to_numpy(float)
        cloud_top = float(top[i])
        if not math.isnan(top[i]) and not math.isnan(top[i - 1]) and close[i] > top[i] and close[i - 1] <= top[i - 1]:
            out.append("cloud breakout")
            details["cloud breakout"] = {"kind": "cloud", "bar": i, "cloud_top": float(top[i])}
    eql = _num(F.get("eql", []), i - 1)
    sweep = F.get("liquidity_sweep_low")
    if not math.isnan(eql) and low[i] < eql < close[i]:
        out.append("EQL swept")
        details["EQL swept"] = {"kind": "sweep", "bar": i, "level": eql}
    elif sweep is not None and bool(sweep[i]) and not bool(sweep[i - 1]):
        out.append("low swept")
        first = max(0, i - SWEEP_BARS + 1)
        details["low swept"] = {"kind": "sweep", "bar": first + int(low[first:i + 1].argmin())}
    for p in OB_SOURCES:
        top, bottom = _num(F.get(p + "top", []), i), _num(F.get(p + "bottom", []), i)
        prev_top = _num(F.get(p + "top", []), i - 1)
        if math.isnan(top) or math.isnan(bottom):
            continue
        if low[i] <= top and close[i] >= bottom and (math.isnan(prev_top) or low[i - 1] > prev_top):
            out.append("tapped bull OB")
            details["tapped bull OB"] = {"kind": "ob", "bar": i, "ob_top": top, "ob_bottom": bottom,
                                         "ob_source": p.rstrip("_")}
            break
    return {"events": out, "close": float(close[i]), "cloud_top": cloud_top, "details": details, "state": state}


# ---- pa curated --------------------------------------------------------------------------------------

NO_THEME = "(no theme)"


def with_groups(entries: list[dict], rules) -> list[dict]:
    """Each entry dict (Resolved.as_dict) gets theme_group and theme_short (pa_scanner/themes.py)."""
    from pa_scanner.themes import group_of
    for e in entries:
        e["theme_group"], e["theme_short"] = group_of(e.get("theme", ""), rules)
    return entries


def show(resolved: list[Resolved], path: Path, session, rules=None, title: str = "MY CURATED STOCKS",
         footer: list[str] | None = None) -> str:
    """`pa curated` / `pa list NAME`: the list grouped by theme group (largest group first, "(no
    theme)" last), each stock's data (stored files only), and the summary line (``footer``:
    other closing lines instead of the curated ones)."""
    import datetime as dt
    from pa_scanner.themes import group_of
    rows, groups = [], {}
    for n, r in enumerate(resolved, 1):
        last = dt.date.fromisoformat(r.last) if r.last else None
        status = r.status
        if status == "ok" and last is not None and last < session:
            status = f"no bar for {session:%a} {session.day} {session:%b}"
        elif status == "ok" and r.bars < FULL_BARS:
            status = "ok, new listing"
        if r.entry.series and status.startswith("ok"):
            status += f" ({r.entry.series})"
        if r.bse_rows:
            status += f", +{r.bse_rows:,} BSE bars"
        if r.former_rows:
            status += f", +{r.former_rows:,} {r.former} bars"
        if r.price_break:
            status += f", price break {r.price_break}"
        group = group_of(r.entry.theme, rules or [])[0] or NO_THEME
        groups.setdefault(group, []).append(len(rows))
        rows.append([str(n), r.entry.name, r.entry.company[:26], r.entry.style[:22], r.entry.call[:5],
                     r.entry.when[:24], r.entry.note[:24], r.ticker or "-", f"{r.bars:,}" if r.ticker else "-",
                     f"{last:%a} {last.day} {last:%b}" if last else "-", status])
    header = ["#", "STOCK", "NAME", "STYLE", "CALL", "WHEN", "NOTE", "DATA", "BARS", "LAST BAR", "STATUS"]
    for k in (6, 5, 4, 3, 2):                          # no empty NAME / STYLE / CALL / WHEN / NOTE column
        if not any(x[k] for x in rows):
            header.pop(k)
            rows = [x[:k] + x[k + 1:] for x in rows]
    widths = [max(len(x[k]) for x in [header, *rows]) for k in range(len(header))]
    right = {0, header.index("BARS")}

    def line(cells):
        return "  ".join(c.rjust(w) if k in right else c.ljust(w) for k, (c, w) in enumerate(zip(cells, widths))).rstrip()

    out = [f"{title} | {path} | {len(resolved):,} stocks", line(header)]
    order = sorted(groups, key=lambda g: (g == NO_THEME, -len(groups[g]), g))
    for group in order:
        out += ["", f"{group} ({len(groups[group])})"] + [line(rows[k]) for k in groups[group]]
    lost: dict[str, list[str]] = {}
    for r in resolved:
        if not r.ticker:
            lost.setdefault(r.reason, []).append(r.entry.name)
    out += [""] + [f"Not found, {reason}: {', '.join(names)}." for reason, names in lost.items()]
    out += footer if footer is not None else [
        f"Curated: {summary(resolved)}",
        "Data: stored files only (`pa` downloads what is missing). "
        "Edit: pa curated add SYMBOL [theme] [style] | pa curated remove SYMBOL"]
    return "\n".join(out)
