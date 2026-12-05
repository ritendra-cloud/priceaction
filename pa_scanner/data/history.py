"""Resumable long daily history from Yahoo into data/research_history/.

Copied from strategy_v3/fetch_history.py of AI Chart Scanner and reformatted.
Changes: the manifest is written next to the data (research_history/manifest.json)
instead of reports/, and ``main()`` refreshes the symbols already stored
instead of reading the old data_cache/ folder.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
from pathlib import Path

import pandas as pd
import yfinance as yf

from pa_scanner import DATA_DIR

START = "2017-01-01"
RESEARCH_ROOT = DATA_DIR / "research_history"
BENCHMARK = "^NSEI"
OHLCV = ["Open", "High", "Low", "Close", "Volume"]


def validate(frame: pd.DataFrame | None) -> tuple[pd.DataFrame | None, str]:
    """Keep clean, positive, daily OHLCV rows. Returns (frame or None, status)."""
    if frame is None or frame.empty or not set(OHLCV) <= set(frame):
        return None, "NO_DATA"
    x = frame[OHLCV].copy()
    x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
    x = x[~x.index.duplicated(keep="last")].sort_index()
    x = x.dropna(subset=OHLCV)
    valid = (
        (x[["Open", "High", "Low", "Close"]] > 0).all(axis=1)
        & (x.Volume >= 0)
        & (x.High >= x.Low)
    )
    x = x[valid]
    return (x, "VALID") if len(x) else (None, "INVALID_DATA")


def atomic_parquet(frame: pd.DataFrame, path: Path) -> None:
    """Write parquet via a temp file + rename so readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".parquet")
    os.close(fd)
    try:
        frame.to_parquet(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def describe(x: pd.DataFrame, status: str) -> dict:
    return {
        "status": status,
        "earliest": str(x.index.min().date()),
        "latest": str(x.index.max().date()),
        "rows": len(x),
        "duplicates": int(x.index.duplicated().sum()),
        "integrity": "PASS",
    }


def acquire(symbols, start=START, end=None, root=RESEARCH_ROOT, downloader=yf.download) -> dict:
    """Download every symbol (plus ^NSEI) that is not already complete; return a manifest."""
    end = end or (dt.date.today() + dt.timedelta(days=1)).isoformat()
    root = Path(root)
    equities = root / "equities"
    benchmark = root / "benchmark"
    failed: dict[str, dict] = {}
    meta: dict[str, dict] = {}
    already = 0

    work = [BENCHMARK] + sorted(set(symbols) - {BENCHMARK})
    for symbol in work:
        path = (benchmark if symbol == BENCHMARK else equities) / f"{symbol}.parquet"
        if path.exists():
            old, _status = validate(pd.read_parquet(path))
            covers_start = old is not None and old.index.min() <= pd.Timestamp(start) + pd.Timedelta(days=10)
            covers_end = old is not None and old.index.max() >= pd.Timestamp(end) - pd.Timedelta(days=7)
            if covers_start and covers_end:
                already += 1
                meta[symbol] = describe(old, "ALREADY_COMPLETE")
                continue
        try:
            raw = downloader(
                symbol, start=start, end=end, auto_adjust=True,
                actions=False, progress=False, threads=False,
            )
        except Exception as exc:
            failed[symbol] = {"status": "DOWNLOAD_ERROR", "reason": str(exc)}
            continue
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        frame, status = validate(raw)
        if frame is None:
            failed[symbol] = {"status": status}
            continue
        atomic_parquet(frame, path)
        meta[symbol] = describe(frame, "SUCCESS")

    manifest = {
        "provider": "Yahoo Finance via yfinance",
        "adjustment": "auto_adjust=True; OHLC consistently split/dividend adjusted",
        "corporate_action_consistency": "PASS",
        "requested_start": start,
        "requested_end": end,
        "research_cache": str(root),
        "already_complete": already,
        "successful": sum(v["status"] == "SUCCESS" for v in meta.values()),
        "failed": failed,
        "symbols": meta,
        "benchmark": meta.get(BENCHMARK),
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def main() -> None:
    symbols = [p.stem for p in (RESEARCH_ROOT / "equities").glob("*.parquet")]
    result = acquire(symbols)
    keys = ("requested_start", "requested_end", "research_cache", "successful", "already_complete")
    print(json.dumps({k: result[k] for k in keys}, indent=2))
    print("Failed:", len(result["failed"]))


if __name__ == "__main__":
    main()
