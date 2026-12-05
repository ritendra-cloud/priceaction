"""Symbol universes: NIFTY 500, NSE EQUITY_L, top 1000, NIFTY IT and curated.

Copied from universe.py of AI Chart Scanner. CSVs are read from and written
to the top-level universe/ folder instead of data_cache/. The curated list
now comes from universe/curated.csv instead of curated_universe.py.
"""

from __future__ import annotations

import io
import logging
import time
from pathlib import Path
from typing import Final

import pandas as pd
import requests

from pa_scanner import UNIVERSE_DIR
from pa_scanner.data.symbols import canonical_symbol, normalize_market_symbol

LOGGER = logging.getLogger(__name__)

NIFTY_50_URL: Final[str] = "https://archives.nseindia.com/content/indices/ind_nifty50list.csv"
NIFTY_500_URL: Final[str] = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
NSE_EQUITY_LIST_URL: Final[str] = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"


class NiftyUniverseProvider:
    """Load NIFTY 500 metadata with a cached, symbol-only fallback."""

    def __init__(
        self,
        cache_dir: str | Path = UNIVERSE_DIR,
        metadata_filename: str = "nifty500_metadata.csv",
        symbol_filename: str = "nifty500_universe.csv",
        max_age_days: int = 7,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.metadata_path = self.cache_dir / metadata_filename
        self.symbol_path = self.cache_dir / symbol_filename
        self.max_age_days = max_age_days

    def get_metadata(self, refresh: bool = False) -> pd.DataFrame:
        cached = self._load_cached_metadata(self.metadata_path)
        if cached is not None and not refresh and self._is_fresh(self.metadata_path):
            return cached

        try:
            downloaded = self._download_metadata()
            downloaded.to_csv(self.metadata_path, index=False)
            return downloaded
        except Exception as exc:
            if cached is not None:
                LOGGER.warning("Falling back to cached NIFTY 500 metadata after refresh failure: %s", exc)
                return cached
            LOGGER.warning(
                "Falling back to symbol-only NIFTY 500 universe because metadata download failed: %s", exc
            )
            return self._load_symbol_fallback()

    def get_symbols(self, refresh: bool = False) -> list[str]:
        metadata = self.get_metadata(refresh=refresh)
        return metadata["Symbol"].tolist()

    def _download_metadata(self) -> pd.DataFrame:
        response = requests.get(NIFTY_500_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        response.raise_for_status()
        frame = pd.read_csv(io.StringIO(response.text))
        return self._normalize_metadata(frame)

    def _load_cached_metadata(self, path: Path) -> pd.DataFrame | None:
        if not path.exists():
            return None
        try:
            frame = pd.read_csv(path)
        except Exception as exc:
            LOGGER.warning("Unable to read cached universe metadata %s: %s", path, exc)
            return None
        try:
            return self._normalize_metadata(frame)
        except Exception as exc:
            LOGGER.warning("Cached universe metadata is invalid in %s: %s", path, exc)
            return None

    def _load_symbol_fallback(self) -> pd.DataFrame:
        if not self.symbol_path.exists():
            raise FileNotFoundError(f"NIFTY symbol cache not found at {self.symbol_path}.")
        frame = pd.read_csv(self.symbol_path)
        if "Symbol" not in frame.columns:
            raise ValueError(f"Symbol cache {self.symbol_path} is missing a Symbol column.")
        fallback = pd.DataFrame(
            {
                "Symbol": self._normalize_symbols(frame["Symbol"]),
                "CompanyName": "",
                "Sector": "Unknown",
                "Series": "",
                "ISIN": "",
            }
        )
        return fallback.drop_duplicates("Symbol").sort_values("Symbol").reset_index(drop=True)

    def _normalize_metadata(self, frame: pd.DataFrame) -> pd.DataFrame:
        normalized = frame.copy()
        normalized.columns = normalized.columns.astype(str).str.strip()

        if "Symbol" not in normalized.columns:
            raise ValueError("Universe metadata is missing Symbol.")

        sector_col = "Sector" if "Sector" in normalized.columns else None
        if sector_col is None and "Industry" in normalized.columns:
            sector_col = "Industry"

        company_col = "CompanyName" if "CompanyName" in normalized.columns else None
        if company_col is None and "Company Name" in normalized.columns:
            company_col = "Company Name"

        if "ISIN" in normalized.columns:
            isin = self._clean_text(normalized["ISIN"]).replace("", pd.NA)
        elif "ISIN Code" in normalized.columns:
            isin = self._clean_text(normalized["ISIN Code"]).replace("", pd.NA)
        else:
            isin = ""

        output = pd.DataFrame(
            {
                "Symbol": self._normalize_symbols(normalized["Symbol"]),
                "CompanyName": self._clean_text(normalized[company_col]) if company_col else "",
                "Sector": self._clean_text(normalized[sector_col]).replace("", "Unknown")
                if sector_col
                else "Unknown",
                "Series": self._clean_text(normalized["Series"]) if "Series" in normalized.columns else "",
                "ISIN": isin,
            }
        )

        output = output.dropna(subset=["Symbol"])
        output["Sector"] = output["Sector"].replace("", "Unknown").fillna("Unknown")
        output = output.drop_duplicates("Symbol").sort_values("Symbol").reset_index(drop=True)

        if output.empty:
            raise ValueError("Universe metadata is empty after normalization.")
        return output

    def _normalize_symbols(self, values: pd.Series) -> pd.Series:
        symbols = values.astype(str).str.strip().replace("", pd.NA)
        symbols = symbols.where(symbols.isna() | symbols.str.startswith("^"), symbols.str.upper())
        symbols = symbols.where(
            symbols.isna() | symbols.str.startswith("^") | symbols.str.endswith(".NS"),
            symbols + ".NS",
        )
        return symbols

    def _clean_text(self, values: pd.Series) -> pd.Series:
        return values.fillna("").astype(str).str.strip()

    def _is_fresh(self, path: Path) -> bool:
        return time.time() - path.stat().st_mtime < self.max_age_days * 86400


def get_nifty500_metadata(refresh: bool = False, max_age_days: int = 7) -> pd.DataFrame:
    return NiftyUniverseProvider(max_age_days=max_age_days).get_metadata(refresh=refresh)


def get_nifty500_symbols(refresh: bool = False, max_age_days: int = 7) -> list[str]:
    return NiftyUniverseProvider(max_age_days=max_age_days).get_symbols(refresh=refresh)


def _load_symbol_csv(path: Path) -> list[str]:
    """Read a one-column Symbol CSV and return unique normalised Yahoo tickers."""
    if not path.exists():
        raise FileNotFoundError(f"Universe file not found at {path}.")
    df = pd.read_csv(path)
    if "Symbol" not in df.columns:
        raise ValueError(f"Universe CSV {path} is missing a Symbol column.")
    symbols = df["Symbol"].astype(str).str.strip().replace("", pd.NA).dropna()
    normalized = [normalize_market_symbol(symbol) for symbol in symbols]
    return list(dict.fromkeys(symbol for symbol in normalized if symbol))


def get_top1000_symbols(cache_dir: str | Path = UNIVERSE_DIR, filename: str = "top1000_universe.csv") -> list[str]:
    return _load_symbol_csv(Path(cache_dir) / filename)


def get_nifty_it_symbols(cache_dir: str | Path = UNIVERSE_DIR, filename: str = "nifty_it_symbols.csv") -> list[str]:
    return _load_symbol_csv(Path(cache_dir) / filename)


def get_curated_symbols(cache_dir: str | Path = UNIVERSE_DIR, filename: str = "curated.csv") -> list[str]:
    """Hand-picked names (Yahoo tickers; a few are BSE .BO)."""
    return _load_symbol_csv(Path(cache_dir) / filename)


def get_main_nse_equity_symbols(
    cache_dir: str | Path = UNIVERSE_DIR,
    max_age_days: int = 7,
) -> tuple[list[str], dict[str, int | str]]:
    """Load NSE mainboard EQ-series symbols, with the top 1000 list as fallback."""
    cache_path = Path(cache_dir) / "nse_equity_universe.csv"
    frame = None
    source = "official NSE equity list"
    if cache_path.exists() and time.time() - cache_path.stat().st_mtime < max_age_days * 86400:
        try:
            frame = pd.read_csv(cache_path)
            source = "cached NSE equity list"
        except Exception:
            frame = None
    if frame is None:
        try:
            response = requests.get(NSE_EQUITY_LIST_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            response.raise_for_status()
            frame = pd.read_csv(io.StringIO(response.text))
            frame.columns = frame.columns.astype(str).str.strip()
            frame.to_csv(cache_path, index=False)
        except Exception as exc:
            LOGGER.warning("NSE equity list unavailable; using Top 1000 fallback: %s", exc)
            symbols = get_top1000_symbols(cache_dir=cache_dir)
            return symbols, {"raw_count": len(symbols), "clean_count": len(symbols), "source": "Top 1000 fallback"}

    frame.columns = frame.columns.astype(str).str.strip()
    symbol_col = "SYMBOL" if "SYMBOL" in frame.columns else "Symbol"
    series_col = "SERIES" if "SERIES" in frame.columns else "Series"
    raw_count = len(frame)
    if series_col in frame.columns:
        frame = frame[frame[series_col].astype(str).str.strip().str.upper().eq("EQ")]
    symbols = [
        normalize_market_symbol(symbol)
        for symbol in frame[symbol_col].astype(str).str.strip()
        if symbol and str(symbol).lower() != "nan"
    ]
    symbols = list(dict.fromkeys(symbol for symbol in symbols if symbol.endswith(".NS")))
    return symbols, {"raw_count": raw_count, "clean_count": len(symbols), "source": source}


def build_nse_universe(cache_dir: str | Path = UNIVERSE_DIR) -> tuple[list[str], dict[str, int | str]]:
    """Return the official NSE EQ-series Yahoo symbol universe."""
    return get_main_nse_equity_symbols(cache_dir=cache_dir)


# ---- load_universe -------------------------------------------------------------

def listing_dates(cache_dir: str | Path = UNIVERSE_DIR, filename: str = "nse_equity_universe.csv") -> dict:
    """{"ABC.NS": date} from the DATE OF LISTING column of NSE's EQUITY_L list ({} if missing)."""
    path = Path(cache_dir) / filename
    if not path.exists():
        return {}
    frame = pd.read_csv(path)
    frame.columns = [str(c).strip().upper() for c in frame.columns]
    if not {"SYMBOL", "DATE OF LISTING"} <= set(frame.columns):
        return {}
    dates = pd.to_datetime(frame["DATE OF LISTING"].astype(str).str.strip(), format="%d-%b-%Y", errors="coerce")
    return {f"{str(sym).strip().upper()}.NS": d.date()
            for sym, d in zip(frame["SYMBOL"], dates) if not pd.isna(d)}


UNIVERSES: Final[tuple[str, ...]] = ("nifty50", "nifty500", "top1000", "nifty_it", "all_nse", "curated")


def _bare(tickers: list[str]) -> list[str]:
    """RELIANCE.NS -> RELIANCE. BSE tickers keep .BO so the data layer can't mistake them for NSE."""
    out = []
    for ticker in tickers:
        ticker = normalize_market_symbol(ticker)
        out.append(ticker if ticker.endswith(".BO") else canonical_symbol(ticker))
    return list(dict.fromkeys(out))


def _nifty50_tickers(cache_dir: Path, refresh: bool) -> list[str]:
    path = cache_dir / "nifty50_universe.csv"
    if refresh or not path.exists():
        response = requests.get(NIFTY_50_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        response.raise_for_status()
        frame = pd.read_csv(io.StringIO(response.text))
        frame.columns = frame.columns.astype(str).str.strip()
        symbols = frame["Symbol"].astype(str).str.strip().str.upper() + ".NS"
        pd.DataFrame({"Symbol": symbols}).to_csv(path, index=False)
    return _load_symbol_csv(path)


def load_universe(name: str, cache_dir: str | Path = UNIVERSE_DIR, refresh: bool = False) -> list[str]:
    """Symbols of a universe WITHOUT the .NS suffix (RELIANCE, TCS, ...).

    nifty50   universe/nifty50_universe.csv (downloaded from NSE the first time)
    nifty500  universe/nifty500_universe.csv
    top1000   universe/top1000_universe.csv
    nifty_it  universe/nifty_it_symbols.csv
    all_nse   universe/nse_equity_universe.csv (EQUITY_L), series EQ only
    curated   universe/curated.csv (BSE names keep their .BO suffix)

    Offline by default; ``refresh=True`` re-downloads nifty50 / nifty500 / all_nse from NSE.
    """
    cache_dir = Path(cache_dir)
    if name == "nifty50":
        tickers = _nifty50_tickers(cache_dir, refresh)
    elif name == "nifty500":
        if refresh:
            NiftyUniverseProvider(cache_dir=cache_dir).get_metadata(refresh=True)
            meta = pd.read_csv(cache_dir / "nifty500_metadata.csv")
            meta[["Symbol"]].to_csv(cache_dir / "nifty500_universe.csv", index=False)
        tickers = _load_symbol_csv(cache_dir / "nifty500_universe.csv")
    elif name == "top1000":
        tickers = get_top1000_symbols(cache_dir)
    elif name == "nifty_it":
        tickers = get_nifty_it_symbols(cache_dir)
    elif name == "all_nse":
        tickers, _info = get_main_nse_equity_symbols(cache_dir, max_age_days=0 if refresh else 10**6)
    elif name == "curated":
        tickers = get_curated_symbols(cache_dir)
    else:
        raise ValueError(f"Unknown universe {name!r}; choose from {', '.join(UNIVERSES)}")
    return _bare(tickers)
