"""Watch lists: hand-picked stock lists, each its own section of `pa`.

config.toml [[lists]] (pa_scanner.config.load_lists; [curated] is read as the first list
unless an entry names its file):

    [[lists]]
    name = "Video picks"
    file = "universe/video_picks.csv"
    show = "all"                  # every stock every day ("firing": only stocks with a signal)
    about = "host's calls, not checked"

Every list goes through the curated list's code (pa_scanner/curated.py): the same loader
(Symbol / Name / Series / Note / Theme / Style columns, plus Call and When here), the same
ticker resolution (NSE, SME / BE series, BSE, NSE bhavcopy history, BSE history in front of
short NSE data), scanned without the price / turnover filters from 60 bars. On top
(``resolve_list``):

  name lookup   a row with a Name whose symbol has no data is looked up by company name
                (pa_scanner/names.py: NSE main board, NSE SME, then BSE). Found: that
                symbol is used and written back to the list file. A Name in brackets
                after "formerly" is tried too. Not found or ambiguous: "not found",
                never a guess.
  name check    the resolved ticker's listed name is compared with the row's Name:
                "confirmed", or a mismatch (shown, nothing changed). A row resolved on
                another exchange than written (YASHHV -> YASHHV.BO) whose name is
                confirmed is written back too.
  former        history from a former listing of the same company, in front of the
  listing       current one (pa_scanner/data/bse.splice_former), when the history starts
                later than the NSE listing date (+5 sessions; listing dates: NSE EQUITY_L)
                or later than history_start for a row naming an old symbol ("old symbol
                AMIORG" in the Note, or a Former column). Tried in order: the old symbol
                (.NS, .BO), the NSE SME series (NAME-SM.NS), then BSE (NAME.BO, the BSE
                rule). An old symbol is also tried when the row's own symbol has no data.
  price break   a stock whose data has a price break (pa_scanner/data/store.py: -35% /
                +50% open gap, e.g. a demerger) within the last 250 bars: only the bars
                after it are used (store.load does that for every engine) and the row
                gets FLAGS "demerger break 12 Jan" ("price break 12 Jan" when the row's
                note does not mention a demerger).

``summary``: the step line, "10 listed, 10 resolved (...), not found: none".
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

from pa_scanner import PROJECT_ROOT, curated, names
from pa_scanner.config import load_lists

LABELS = "0bcdefghij"                       # section labels: 0 (the first list), 0b, 0c, ...
BREAK_RECENT = curated.FULL_BARS            # a price break within this many bars is flagged
GRACE_SESSIONS = 5                          # history may start this many sessions after listing


@dataclass
class WatchList:
    name: str
    file: str
    show: str = "firing"
    max_rows: int = 0
    show_watch: bool = True
    about: str = ""
    tag: str = ""
    points: int = 1
    curated: bool = False
    theme_groups: str = ""
    position: int = 0

    @property
    def path(self) -> Path:
        p = Path(self.file).expanduser()
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def label(self) -> str:
        """Section label: 0 for the first list, then 0b, 0c, ..."""
        return "0" if self.position == 0 else f"0{LABELS[min(self.position, len(LABELS) - 1)]}"

    @property
    def key(self) -> str:
        """File-name form: curated, video_picks."""
        return "curated" if self.curated else re.sub(r"[^a-z0-9]+", "_", self.name.lower()).strip("_") or "list"

    @property
    def why(self) -> str:
        """The WHY tag in TODAY'S FOCUS: "curated", "video pick"."""
        if self.tag:
            return self.tag
        if self.curated:
            return "curated"
        text = self.name.lower()
        return text[:-1] if text.endswith("s") and not text.endswith("ss") else text


def load(path: str | Path | None = None, curated_cfg: dict | None = None) -> list[WatchList]:
    """The watch lists of config.toml, in display order."""
    out = []
    for n, cfg in enumerate(load_lists(path, curated_cfg)):
        out.append(WatchList(name=cfg["name"], file=cfg["file"], show=cfg["show"], max_rows=int(cfg["max_rows"]),
                             show_watch=bool(cfg["show_watch"]), about=cfg["about"], tag=cfg["tag"],
                             points=int(cfg["points"]), curated=bool(cfg["curated"]),
                             theme_groups=cfg["theme_groups"], position=n))
    return out


def find(lists: list[WatchList], name: str) -> WatchList:
    """The list named ``name`` (case does not matter; its key or "curated" too)."""
    want = name.strip().lower()
    for wl in lists:
        if want in (wl.name.lower(), wl.key) or (want == "curated" and wl.curated):
            return wl
    raise ValueError(f"No watch list named {name!r}: " + ", ".join(f'"{w.name}"' for w in lists))


def make_directory(download: bool = False) -> names.Directory:
    """The company-name directory (tests replace this)."""
    return names.Directory(download=download)


def listing_dates() -> dict:
    """{"ABC.NS": NSE listing date} (NSE EQUITY_L; {} if unavailable; tests replace this)."""
    try:
        from pa_scanner.data.universe import listing_dates as dates
        return dates()
    except Exception:                                  # listing dates only find history gaps
        return {}


# ---- the list file: Call / When / Former columns -------------------------------------------------------

def former_symbols(entry: curated.Entry) -> list[str]:
    """Old symbols of a row: its Former column, or "old symbol X" in its note (curated.parse)."""
    return (entry.former or "").split()


# ---- resolution -----------------------------------------------------------------------------------------

def _listed(listing: dict, ticker: str) -> dt.date | None:
    base = ticker[:-3] if ticker.endswith(".NS") else ticker
    for suffix in ("-SM", "-ST", "-BE", "-BZ"):
        base = base.removesuffix(suffix)
    return listing.get(f"{base}.NS")


def _plus_sessions(day: dt.date, sessions: int = GRACE_SESSIONS) -> dt.date:
    from pa_scanner.data.calendar import is_nse_session
    counted = 0
    while counted < sessions:
        day += dt.timedelta(days=1)
        counted += is_nse_session(day)
    return day


def late_start(first: dt.date, listed: dt.date | None, history_start: dt.date) -> bool:
    """The history starts after max(listing date, history_start) + GRACE_SESSIONS sessions."""
    return first > _plus_sessions(max(history_start, listed) if listed else history_start)


def name_lookup(resolved: list[curated.Resolved], store, directory: names.Directory, download: bool,
                series: dict | None = None) -> None:
    """In place: rows not found get their company looked up by name; every row with a Name
    gets name_check (see the module docstring)."""
    for k, res in enumerate(resolved):
        e = res.entry
        if not e.company:
            continue
        if not res.ticker:
            also = tuple(x for x in (names.formerly(e.company),) if x)
            hit, why = directory.find(e.company, also)
            if hit is None:
                res.name_check = f"name {why}"
                continue
            given = e.given or e.name
            new = curated.parse_symbol(f"{hit.symbol}.BO" if hit.exchange == "BSE" else hit.symbol,
                                       None if hit.exchange == "BSE" else hit.series)
            if new is None:
                res.name_check = f"name found ({hit.symbol}, {hit.where()}) but not a usable symbol"
                continue
            for attr in ("note", "company", "theme", "style", "call", "when", "former"):
                setattr(new, attr, getattr(e, attr))
            new.given = given
            again = curated.resolve([new], store, download=download, series=series)[0]
            if not again.ticker:
                res.name_check = f"name found: {hit.symbol} ({hit.where()}), but no data under it"
                continue
            again.found_by, again.renamed_from, again.listed = "name", given, f"{hit.name} ({hit.where()})"
            again.name_check = "confirmed"
            resolved[k] = again
            continue
        hit = directory.of_ticker(res.ticker)
        if hit is None:
            res.name_check = "unchecked"
            continue
        res.listed = f"{hit.name} ({hit.where()})"
        cut = names.BSE_CUT if hit.exchange == "BSE" else None
        wanted = (e.company, names.formerly(e.company))
        if any(names.matches(w, hit.name, cut) for w in wanted if w):
            res.name_check = "confirmed"
            if (e.exchange == "NSE") != (hit.exchange == "NSE"):         # written NSE, found on BSE (or back)
                res.renamed_from = e.given or e.name
        else:
            res.name_check = f"mismatch: listed as {hit.name}"


def former_history(resolved: list[curated.Resolved], store, download: bool = True,
                   listing: dict | None = None, history_start: str | dt.date = "2017-01-01") -> None:
    """In place: a former listing's bars in front of the history (see the module docstring);
    sets ``bse_rows`` (BSE) or ``former`` / ``former_rows``, ``bars`` and ``splice``."""
    from pa_scanner.data.bse import splice_bse, splice_former
    start = dt.date.fromisoformat(str(history_start))
    listing = {} if listing is None else listing
    todo: list[tuple[curated.Resolved, list[str]]] = []
    for res in resolved:
        if not res.ticker or not res.ticker.endswith(".NS") or res.bse_rows or res.former_rows:
            continue
        frame = curated._load(store, res.ticker)
        if frame is None or frame.attrs.get("price_break"):   # bars before a break are another series
            continue
        old = former_symbols(res.entry)
        listed = _listed(listing, res.ticker)
        first = frame.index[0].date()
        gap = late_start(first, listed, start) if listed else (bool(old) and late_start(first, None, start))
        if not gap:
            continue
        base = res.entry.name
        plan = [f"{x}.NS" for x in old] + [f"{x}.BO" for x in old]
        if not res.ticker.endswith("-SM.NS"):
            plan.append(f"{base}-SM.NS")
        plan.append(f"{base}.BO")
        todo.append((res, [t for t in dict.fromkeys(plan) if t != res.ticker]))
    want = [t for _, plan in todo for t in plan if curated._bars(store, t)[0] == 0]
    if download and want:
        try:
            store.update(list(dict.fromkeys(want)), nse_fill=False)
        except Exception as exc:                       # no network: use what is stored
            curated.LOGGER.warning("Watch lists: former-listing download of %d tickers failed: %s", len(want), exc)
    for res, plan in todo:
        new = curated._load(store, res.ticker)
        reasons = []
        for ticker in plan:
            old = curated._load(store, ticker)
            if old is None:
                continue
            bse = ticker.endswith(".BO")
            out, message = splice_bse(new, old) if bse else splice_former(new, old, label=ticker)
            if out is None:
                reasons.append(f"{ticker}: {message}")
                continue
            res.bars, res.splice = len(out), message
            res.own_from = new.index[0].date().isoformat()
            if bse and ticker == f"{res.entry.name}.BO":
                res.bse_rows = int(out.attrs.get("bse_rows", 0))
            else:
                res.former, res.former_rows = ticker, int(out.attrs.get("former_rows", out.attrs.get("bse_rows", 0)))
            break
        else:
            if reasons:
                res.splice = "not spliced: " + "; ".join(reasons)


def price_breaks(resolved: list[curated.Resolved], store) -> None:
    """In place: ``price_break`` (ISO date) for a stock whose data has one within BREAK_RECENT bars."""
    for res in resolved:
        if not res.ticker:
            continue
        frame = curated._load(store, res.ticker)
        day = (frame.attrs.get("price_break") if frame is not None else None) or ""
        if day and len(frame) < BREAK_RECENT:
            res.price_break = str(day)


def break_flag(entry: dict) -> str:
    """'demerger break 12 Jan' (or 'price break 12 Jan'), '' without a recent break."""
    day = entry.get("price_break") or ""
    if not day:
        return ""
    d = dt.date.fromisoformat(day)
    text = " ".join(str(entry.get(k) or "") for k in ("note", "when")).lower()
    return f"{'demerger' if 'demerger' in text else 'price'} break {d.day} {d:%b}"


WAS = re.compile(r"\b[Ss]ymbol was:?\s+([A-Z0-9][A-Z0-9&\-.]*)")


def write_back(path: Path, resolved: list[curated.Resolved]) -> list[str]:
    """Write each confirmed symbol correction (``renamed_from``) into the list file, with
    "symbol was PRICOL" added to its Note so later runs still name the correction (summary):
    ["PRICOL -> PRICOLLTD", ...]."""
    done = []
    for res in resolved:
        if not res.renamed_from or not res.ticker:
            continue
        written = written_symbol(res)
        if written and curated.rewrite_symbol(path, res.renamed_from, written,
                                              remember=f"symbol was {res.renamed_from}"):
            done.append(f"{res.renamed_from} -> {written}")
    return done


def corrections(found: list[curated.Resolved]) -> list[str]:
    """'PRICOL -> PRICOLLTD = Pricol Limited (NSE), confirmed': each symbol corrected this run
    (renamed_from) or before ("symbol was X" in the Note), with the company listed under it."""
    out = []
    for r in found:
        old = r.renamed_from or next(iter(WAS.findall(r.entry.note or "")), "")
        if not old or old.upper() == written_symbol(r).upper():
            continue
        how = "found by name, " if r.found_by else ""
        check = ("confirmed" if r.name_check == "confirmed" else r.name_check or "name not checked")
        listed = f" = {r.listed}" if r.listed else ""
        out.append(f"{old} -> {written_symbol(r)}{listed}, {how}{check}")
    return out


def _day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def written_symbol(res: curated.Resolved) -> str:
    """How a resolved stock is written in a list: PRICOLLTD, YASHHV.BO."""
    t = res.ticker or ""
    if t.endswith(".BO"):
        return t
    base = t[:-3] if t.endswith(".NS") else t
    for suffix in ("-SM", "-ST", "-BE", "-BZ"):
        base = base.removesuffix(suffix)
    return base


def resolve_list(wl: WatchList, store, download: bool = True, directory: names.Directory | None = None,
                 listing: dict | None = None, write: bool = True) -> tuple[list[curated.Resolved], list[str]]:
    """(one Resolved per row, the symbol corrections written back). See the module docstring."""
    entries = curated.read_list(wl.path)
    hints = curated.store_series(store, [e.name for e in entries])
    resolved = curated.resolve(entries, store, download=download, series=hints)
    if any(e.company for e in entries):
        name_lookup(resolved, store, directory or make_directory(download), download, hints)
    former_history(resolved, store, download=download, listing=listing_dates() if listing is None else listing,
                   history_start=getattr(store, "history_start", "2017-01-01"))
    price_breaks(resolved, store)
    written = write_back(wl.path, resolved) if write else []
    return resolved, written


def summary(resolved: list[curated.Resolved], curated_style: bool = False, written: list[str] | None = None) -> str:
    """The step line. ``curated_style``: the curated list's own line (curated.summary), with the
    symbol corrections added; else "10 listed, 9 resolved (...), not found: X"."""
    found = [r for r in resolved if r.ticker]
    missing = [r.entry.given or r.entry.name for r in resolved if not r.ticker]
    fixes = corrections(found)
    if curated_style:
        text = curated.summary(resolved)
        return text + (f"; symbols corrected: {'; '.join(fixes)}" if fixes else "")
    parts = list(fixes)
    checked = [r for r in found if r.name_check == "confirmed"]
    if checked:
        parts.append(f"{len(checked)} name{'s' if len(checked) != 1 else ''} confirmed")
    odd = [f"{r.entry.name} {r.name_check}" for r in found if r.name_check.startswith("mismatch")]
    if odd:
        parts.append("; ".join(odd))
    spliced = [f"{r.entry.name} +{r.bse_rows or r.former_rows:,} {'BSE' if r.bse_rows else r.former} bars"
               + (f" before {_day(r.own_from)}, {'BSE' if r.via_bse else 'NSE'} bars from then on"
                  if r.own_from else "")
               for r in found if r.bse_rows or r.former_rows]
    if spliced:
        parts.append(", ".join(spliced))
    breaks = [f"{r.entry.name} {break_flag(dict(price_break=r.price_break, note=r.entry.note, when=r.entry.when))}"
              for r in found if r.price_break]
    if breaks:
        parts.append(", ".join(breaks))
    new = [f"{r.entry.name} {r.bars} bars" for r in found if r.status == "too new"]
    if new:
        parts.append("too new: " + ", ".join(new))
    text = f"{len(resolved):,} listed, {len(found):,} resolved" + (f" ({'; '.join(parts)})" if parts else "")
    lost = [f"{m} ({r.name_check})" if r.name_check.startswith("name") and "not found" not in r.name_check else m
            for m, r in zip(missing, [r for r in resolved if not r.ticker])]
    return text + f", not found: {', '.join(lost) or 'none'}"


def stock_lines(symbol: str, lists: list[WatchList] | None = None) -> list[str]:
    """`pa stock`: the lists a stock is in, with Call / When / Note / Theme."""
    want = curated.parse_symbol(symbol)
    if want is None:
        return []
    try:
        lists = load() if lists is None else lists
    except ValueError:
        return []
    out = []
    for wl in lists:
        for e in curated.read_list(wl.path):
            if e.name != want.name:
                continue
            bits = [x for x in (e.call, f"when: {e.when}" if e.when else "", f"note: {e.note}" if e.note else "",
                                f"theme: {e.theme}" if e.theme else "") if x]
            out.append(f"{wl.name}" + (f": {'; '.join(bits)}" if bits else ""))
    if not out:
        return []
    return [f"  {'Lists'.ljust(12)}{out[0]}"] + [" " * 14 + x for x in out[1:]]


def list_title_text(wl: WatchList) -> str:
    """`pa list NAME` title: "VIDEO PICKS (host's calls, not checked)"."""
    return ("MY CURATED STOCKS" if wl.curated else wl.name.upper()) + (f" ({wl.about})" if wl.about else "")
