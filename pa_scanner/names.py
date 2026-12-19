"""Company names: find a listed stock by its company name, or check the name of a ticker.

Sources, searched in this order (``Directory.find``):

    NSE main board   universe/nse_equity_universe.csv (NSE's EQUITY_L: series EQ, BE, BZ)
    NSE SME          data/nse_sme_list.csv (NSE's SME_EQUITY_L: series SM, ST), downloaded
                     when older than 7 days (``download=True``), else the stored copy
    BSE              the latest stored BSE bhavcopy, data/bse_eod/*.parquet (every scrip
                     traded that day: symbol, scrip code, group, name cut to 30 characters)

Names are compared after ``normalize``: lower case, "&" -> "and", "(I)" -> "india", dots
dropped (S.J.S. = SJS), other punctuation a space, single letters joined (G N A = GNA),
"corp" -> "corporation", "co" -> "company",
"(formerly ...)" dropped, and a trailing "limited" / "ltd" (or the start of one, as BSE
cuts names at 30 characters) dropped. A listed name matches when it is equal, or when it
was cut (BSE, 30 characters) and the wanted name starts with it. A source with more than
one match is ambiguous: no answer from it (never a guess).
"""

from __future__ import annotations

import io
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from pa_scanner import DATA_DIR, UNIVERSE_DIR

LOGGER = logging.getLogger(__name__)

NSE_FILE = UNIVERSE_DIR / "nse_equity_universe.csv"
SME_FILE = DATA_DIR / "nse_sme_list.csv"
SME_URL = "https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
BSE_DIR = DATA_DIR / "bse_eod"
MAX_AGE_DAYS = 7
BSE_CUT = 30                     # BSE bhavcopy names are cut at 30 characters
BSE_SME_GROUPS = ("M", "MT")     # BSE SME platform groups
SUFFIXES = ("limited", "ltd", "limite", "limit", "limi", "lim", "li", "l")


@dataclass(frozen=True)
class Listing:
    exchange: str          # NSE / BSE
    symbol: str            # NSE symbol, or BSE symbol (the scrip code when it has none)
    series: str            # NSE: EQ / BE / BZ / SM / ST; BSE: its group (A, B, M, ...)
    name: str              # the company name as listed
    source: str            # "NSE", "NSE SME", "BSE"
    code: str = ""         # BSE scrip code

    @property
    def ticker(self) -> str:
        """Yahoo ticker: NAME.NS (NAME-SM.NS for an SM / ST stock), NAME.BO."""
        if self.exchange == "BSE":
            return f"{self.symbol}.BO"
        return f"{self.symbol}-{self.series}.NS" if self.series in ("SM", "ST", "BE", "BZ") else f"{self.symbol}.NS"

    @property
    def sme(self) -> bool:
        return self.series in ("SM", "ST") or (self.exchange == "BSE" and self.series in BSE_SME_GROUPS)

    def where(self) -> str:
        """'NSE', 'NSE SME', 'BSE SME', 'BSE'."""
        return f"{self.exchange} SME" if self.sme else self.exchange


def normalize(name: str) -> str:
    text = str(name or "").lower()
    text = re.sub(r"\((?:formerly|earlier|previously|old name)[^)]*\)?", " ", text)
    text = text.replace("&", " and ").replace("(i)", " india ")
    text = re.sub(r"[.'’]", "", text)                    # S.J.S. -> sjs
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    words = [{"corp": "corporation", "co": "company"}.get(w, w) for w in text.split()]
    joined: list[str] = []
    run = False                                           # G N A Axles -> gna axles
    for w in words:
        single = len(w) == 1 and w.isalpha()
        if single and run:
            joined[-1] += w
        else:
            joined.append(w)
        run = single
    words = joined
    while words and words[-1] in SUFFIXES and len(words) > 1:
        words.pop()
    return " ".join(words)


def formerly(name: str) -> str:
    """'Acutaas Chemicals (formerly Ami Organics)' -> 'Ami Organics' ("" without one)."""
    m = re.search(r"\((?:formerly|earlier|previously)\s+([^)]*)\)", str(name or ""), re.I)
    return m.group(1).strip() if m else ""


def matches(wanted: str, listed: str, cut: int | None = None) -> bool:
    """``listed`` is the company ``wanted`` (see the module docstring); ``cut``: the length
    at which the source cuts names (BSE: 30)."""
    w, x = normalize(wanted), normalize(listed)
    if not w or not x:
        return False
    if w == x:
        return True
    if cut and len(str(listed).strip()) >= cut - 1 and len(x) >= 10:
        return w.startswith(x) or (w + " ").startswith(x + " ")
    return False


class Directory:
    """The listings of every source, loaded on first use."""

    def __init__(self, nse: pd.DataFrame | None = None, sme: pd.DataFrame | None = None,
                 bse: pd.DataFrame | None = None, download: bool = False):
        self._frames = {"NSE": nse, "NSE SME": sme, "BSE": bse}
        self.download = download
        self.notes: list[str] = []          # a source that could not be read, and why

    # ---- sources ------------------------------------------------------------------------------

    def _nse(self) -> pd.DataFrame:
        if self._frames["NSE"] is None:
            self._frames["NSE"] = _read_equity_list(NSE_FILE, "NAME OF COMPANY", "SERIES", self.notes)
        return self._frames["NSE"]

    def _sme(self) -> pd.DataFrame:
        if self._frames["NSE SME"] is None:
            fresh = SME_FILE.exists() and time.time() - SME_FILE.stat().st_mtime < MAX_AGE_DAYS * 86400
            if self.download and not fresh:
                try:
                    import requests
                    response = requests.get(SME_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
                    response.raise_for_status()
                    pd.read_csv(io.StringIO(response.text))                 # parses: keep it
                    SME_FILE.parent.mkdir(parents=True, exist_ok=True)
                    SME_FILE.write_text(response.text, encoding="utf-8")
                except Exception as exc:                   # the stored copy (if any) still serves
                    self.notes.append(f"NSE SME list not downloaded: {exc}")
            self._frames["NSE SME"] = _read_equity_list(SME_FILE, "NAME_OF_COMPANY", "SERIES", self.notes)
        return self._frames["NSE SME"]

    def _bse(self) -> pd.DataFrame:
        if self._frames["BSE"] is None:
            files = sorted(BSE_DIR.glob("*.parquet")) if BSE_DIR.exists() else []
            frame = pd.DataFrame(columns=["symbol", "series", "name", "code"])
            for path in reversed(files):                   # the latest readable one
                try:
                    got = pd.read_parquet(path, columns=["code", "symbol", "series", "name"])
                except Exception as exc:
                    LOGGER.debug("BSE bhavcopy %s unreadable: %s", path, exc)
                    continue
                frame = got.astype(str)
                break
            if not files:
                self.notes.append("no stored BSE bhavcopy (data/bse_eod)")
            self._frames["BSE"] = frame
        return self._frames["BSE"]

    def listings(self, source: str) -> list[Listing]:
        if source == "BSE":
            f = self._bse()
            return [Listing("BSE", (s.strip() or c.strip()).upper(), g.strip().upper(), n.strip(), "BSE", c.strip())
                    for c, s, g, n in zip(f["code"], f["symbol"], f["series"], f["name"])]
        f = self._nse() if source == "NSE" else self._sme()
        return [Listing("NSE", s, g, n, source) for s, g, n in zip(f["symbol"], f["series"], f["name"])]

    # ---- questions ------------------------------------------------------------------------------

    def find(self, name: str, also: tuple[str, ...] = ()) -> tuple[Listing | None, str]:
        """(the one listing of the company ``name`` or one of ``also`` (other names it had),
        why): NSE main board, NSE SME, then BSE; (None, "not found" / "several matches: ...")."""
        wanted = [x for x in (name, *also) if normalize(x)]
        for source in ("NSE", "NSE SME", "BSE"):
            cut = BSE_CUT if source == "BSE" else None
            hits = {(x.symbol, x.series): x for x in self.listings(source)
                    if any(matches(w, x.name, cut) for w in wanted)}
            if len(hits) == 1:
                return next(iter(hits.values())), ""
            if len(hits) > 1:
                exact = [x for x in hits.values() if any(normalize(w) == normalize(x.name) for w in wanted)]
                if len(exact) == 1:
                    return exact[0], ""
                return None, f"several {source} matches: " + ", ".join(sorted(f"{x.symbol} ({x.name})"
                                                                              for x in hits.values()))
        return None, "not found"

    def of_ticker(self, ticker: str) -> Listing | None:
        """The listing behind a Yahoo ticker (RELIANCE.NS, EFFWA-SM.NS, YASHHV.BO, 544310.BO)."""
        t = str(ticker or "").upper()
        if t.endswith(".BO"):
            base = t[:-3]
            for x in self.listings("BSE"):
                if base in (x.symbol, x.code):
                    return x
            return None
        base = t[:-3] if t.endswith(".NS") else t
        for suffix in ("-SM", "-ST", "-BE", "-BZ"):
            base = base.removesuffix(suffix)
        for source in ("NSE", "NSE SME"):
            for x in self.listings(source):
                if x.symbol == base:
                    return x
        return None


def _read_equity_list(path: Path, name_col: str, series_col: str, notes: list[str]) -> pd.DataFrame:
    empty = pd.DataFrame(columns=["symbol", "series", "name"])
    if not path.exists():
        notes.append(f"no {path.name}")
        return empty
    try:
        frame = pd.read_csv(path, dtype=str)
    except Exception as exc:
        notes.append(f"{path.name} unreadable: {exc}")
        return empty
    frame.columns = [str(c).strip().upper() for c in frame.columns]
    if not {"SYMBOL", name_col, series_col} <= set(frame.columns):
        notes.append(f"{path.name}: no SYMBOL / {name_col} / {series_col} columns")
        return empty
    return pd.DataFrame({"symbol": frame["SYMBOL"].astype(str).str.strip().str.upper(),
                         "series": frame[series_col].astype(str).str.strip().str.upper(),
                         "name": frame[name_col].astype(str).str.strip()})
