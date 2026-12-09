"""Progress feedback on stderr (no dependencies).

    with Progress(2612, "Downloading") as bar:
        for ...:
            bar.advance(status="ok")        # or "cached", "backfilled", "nse", "missing", "skipped", "failed"

On a terminal one line is redrawn in place with "\\r", at most 10 times a
second:

    Downloading  [##########----------]  1,240/2,612  47%  ok 1,180  cached 52  skipped 4  failed 4  2.3/s  ETA 9m 56s

When stderr is not a terminal (or quiet=True) nothing is drawn until the end,
which prints one summary line. Ctrl+C inside the block prints
"Stopped by user after 1,240/2,612" and lets the KeyboardInterrupt through.
``names`` relabels statuses in the line; the data update uses DOWNLOAD_NAMES:
"updated 2,380  cached 0  filled from NSE 41  still missing 8".

Reporter groups the numbered phases of a scan ("[2/4] Downloading ...") and
the failed-symbol report. Reporter.silent() prints nothing (library use, tests).
Reporter(compact=True), the scan default, shows ONE live line while a step runs
("Updating data 500/505 ...", "Scanning 478/504 ..."); only that bar is temporary.
When a step ends, done() / failed() write its permanent line over the bar and the
next bar starts on a new line, so every finished step stays on screen:

    ✓ Universe loaded: 2,429 stocks (0.4s)
    ✓ Yahoo update: 741 up to date, 0 updated (38s)
    ✗ NSE bhavcopy fill: NSE bhavcopy for Tue 8 Dec is not published yet (6s)

step() times a block and prints its line (✗ with the error if it raises). Nothing
ever clears the screen. Phase lines, notes and the failed-symbol listing appear
only in the full (verbose) mode; the failed_<date>.txt file is written either way.
"""

from __future__ import annotations

import contextlib
import io
import sys
import time
from pathlib import Path
from typing import Callable, TextIO

STATUSES = ("ok", "cached", "backfilled", "nse", "missing", "skipped", "failed")
# the data update: ok = has the session bar from Yahoo, nse = filled from the bhavcopy,
# missing = Yahoo has not published the bar and NSE could not fill it
DOWNLOAD_NAMES = {"ok": "updated", "nse": "filled from NSE", "missing": "still missing"}
REDRAW_SECONDS = 0.1          # at most 10 redraws a second
ETA_AFTER_SECONDS = 3.0       # "--" before this, the rate is still noise
BAR_WIDTH = 20
SHOW_FAILED = 20
MARKS = ("✓", "✗")            # step done / step failed
PLAIN_MARKS = ("OK", "X")      # for a terminal that cannot print the ticks


def fmt_duration(seconds: float) -> str:
    seconds = int(round(max(seconds, 0)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def fmt_seconds(seconds: float) -> str:
    """'0.4s' under 10 seconds, else as fmt_duration ('38s', '1m 05s')."""
    seconds = max(float(seconds), 0.0)
    return f"{seconds:.1f}s" if seconds < 10 else fmt_duration(seconds)


def _marks(stream) -> tuple[str, str]:
    try:
        "".join(MARKS).encode(getattr(stream, "encoding", None) or "utf-8")
        return MARKS
    except (LookupError, UnicodeError):
        return PLAIN_MARKS


def _isatty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


class Progress:
    def __init__(
        self,
        total: int,
        label: str,
        stream: TextIO | None = None,
        quiet: bool = False,
        clock: Callable[[], float] = time.monotonic,
        live: bool | None = None,
        names: dict[str, str] | None = None,
    ) -> None:
        self.names = names or {}
        self.total = int(total)
        self.label = label
        self.stream = stream if stream is not None else sys.stderr
        self.clock = clock
        self.live = (not quiet and _isatty(self.stream)) if live is None else live
        self.counts = dict.fromkeys(STATUSES, 0)
        self.done = 0
        self.started = None
        self.interrupted = False
        self._last_draw = float("-inf")
        self._drawn_width = 0

    # ---- counting ------------------------------------------------------------

    def advance(self, n: int = 1, status: str = "ok") -> None:
        if status not in self.counts:
            raise ValueError(f"status must be one of {STATUSES}, got {status!r}")
        if n <= 0:
            return
        self.counts[status] += n
        self.done += n
        if self.live:
            self._draw()

    @property
    def elapsed(self) -> float:
        return 0.0 if self.started is None else self.clock() - self.started

    @property
    def rate(self) -> float:
        """Symbols per second, cached ones excluded (they cost nothing)."""
        work = self.done - self.counts["cached"]
        return work / self.elapsed if self.elapsed > 0 else 0.0

    def eta(self) -> str:
        remaining = self.total - self.done
        if remaining <= 0:
            return "0s"
        if self.elapsed < ETA_AFTER_SECONDS or self.rate <= 0:
            return "--"
        return fmt_duration(remaining / self.rate)

    # ---- drawing -------------------------------------------------------------

    def line(self, final: bool = False) -> str:
        total = max(self.total, 0)
        share = self.done / total if total else 1.0
        filled = min(BAR_WIDTH, int(BAR_WIDTH * share))
        counts = "  ".join(f"{self.names.get(name, name)} {self.counts[name]:,}" for name in STATUSES
                           if name == "ok" or self.counts[name])
        timing = f"done in {fmt_duration(self.elapsed)}" if final else f"ETA {self.eta()}"
        return (f"{self.label}  [{'#' * filled}{'-' * (BAR_WIDTH - filled)}]  {self.done:,}/{total:,}  "
                f"{share:4.0%}  {counts}  {self.rate:.1f}/s  {timing}")

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            pass

    def _draw(self, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._last_draw < REDRAW_SECONDS:
            return
        self._last_draw = now
        text = self.line()
        self._write("\r" + text.ljust(self._drawn_width))   # pad over a longer previous line
        self._drawn_width = len(text)

    # ---- context manager -----------------------------------------------------

    def __enter__(self) -> "Progress":
        self.started = self.clock()
        if self.live:
            self._draw(force=True)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        text = self.line(final=True)
        if self.live:
            self._write("\r" + text.ljust(self._drawn_width) + "\n")
        else:
            self._write(text + "\n")
        if exc_type is KeyboardInterrupt:
            self.interrupted = True
            self._write(f"Stopped by user after {self.done:,}/{self.total:,}\n")
        return False


COMPACT_LABELS = {"Downloading": "Updating data", "Scanning": "Scanning", "Backtest": "Rating",
                  "BSE .BO": "BSE data"}


class CompactProgress(Progress):
    """One shared status line: 'Scanning 478/504 ...'. Leaves the line open at the end
    (the next phase or Reporter.finish overwrites it)."""

    def __init__(self, total, label, stream, live, state: dict, clock=time.monotonic,
                 names: dict[str, str] | None = None):
        super().__init__(total, COMPACT_LABELS.get(label, label), stream=stream, live=live, clock=clock,
                         names=names)
        self.state = state

    def line(self, final: bool = False) -> str:
        text = f"{self.label} {self.done:,}/{max(self.total, 0):,} ..."
        if self.names:              # the data update: the true counts as they come in
            shown = [f"{self.names.get(k, k)} {self.counts[k]:,}" for k in ("ok", "nse", "missing", "failed")
                     if k == "ok" or self.counts[k]]
            text += " " + ", ".join(shown)
        return text

    def _draw(self, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._last_draw < REDRAW_SECONDS:
            return
        self._last_draw = now
        text = self.line()
        self._write("\r" + text.ljust(self.state.get("width", 0)))
        self.state["width"] = len(text)

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self.live:
            self._draw(force=True)
        if exc_type is KeyboardInterrupt:
            self.interrupted = True
            self._write(("\n" if self.live else "") + f"Stopped by user after {self.done:,}/{self.total:,}\n")
            self.state["width"] = 0
        return False


class Step:
    """What a step() block reports: ok(text) for the ✓ line, fail(reason) for ✗."""

    def __init__(self, label: str) -> None:
        self.label = label
        self.text: str | None = None
        self.error: str | None = None

    def ok(self, text: str) -> None:
        self.text = text

    def fail(self, reason: str) -> None:
        self.error = reason


class Reporter:
    """Step lines, numbered phase lines, progress bars and the failed-symbol report, on stderr."""

    def __init__(self, phases: int = 4, stream: TextIO | None = None, quiet: bool = False,
                 out_dir: str | Path | None = None, compact: bool = False,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.phases = phases
        self.stream = stream if stream is not None else sys.stderr
        self.quiet = quiet
        self.compact = compact
        self.clock = clock
        self.out_dir = Path(out_dir) if out_dir is not None else None
        self.bars: list[Progress] = []
        self._open_phase = False
        self._state: dict = {"width": 0}
        self._marks = _marks(self.stream)
        self._stopped = False
        self.failures_shown = 0         # ✗ lines written so far

    @classmethod
    def silent(cls) -> "Reporter":
        return cls(stream=io.StringIO(), quiet=True)

    @property
    def stopped(self) -> bool:
        """True once a bar or a step has reported a Ctrl+C."""
        return self._stopped or any(bar.interrupted for bar in self.bars)

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            pass

    def start(self, number: int, text: str) -> None:
        """'[n/N] text ...' left open for end() to finish on the same line."""
        if self.compact:
            return
        self._write(f"[{number}/{self.phases}] {text} ...")
        self._open_phase = True

    def end(self, result: str) -> None:
        if self.compact:
            return
        self._write(f" {result}\n")
        self._open_phase = False

    def phase(self, number: int, text: str) -> None:
        """A phase line on its own (a progress bar follows)."""
        if self.compact:
            return
        self._write(f"[{number}/{self.phases}] {text}\n")

    def note(self, text: str) -> None:
        if self.compact:
            return
        if self._open_phase:            # never write into an unfinished phase line
            self._write("\n")
            self._open_phase = False
        self._write(text + "\n")

    def bar(self, total: int, label: str, names: dict[str, str] | None = None) -> Progress:
        if self.compact:
            live = not self.quiet and _isatty(self.stream)
            bar = CompactProgress(total, label, self.stream, live, self._state, names=names)
            self.bars.append(bar)
            return bar
        bar = Progress(total, label, stream=self.stream, quiet=self.quiet, names=names)
        self.bars.append(bar)
        return bar

    # ---- permanent step lines ------------------------------------------------

    def _permanent(self, text: str) -> None:
        """Write ``text`` as a line that stays: over the live bar if one is drawn."""
        width = self._state.get("width", 0)
        if self._open_phase:            # verbose: never write into an unfinished phase line
            self._write("\n")
            self._open_phase = False
        self._write(("\r" + text.ljust(width) if width else text) + "\n")
        self._state["width"] = 0

    def blank(self) -> None:
        """An empty line (between the step lines and what follows them)."""
        self._permanent("")

    def done(self, label: str, text: str | None = None, seconds: float | None = None) -> None:
        """'✓ label: text (0.4s)': one permanent line for a finished step."""
        timing = f" ({fmt_seconds(seconds)})" if seconds is not None else ""
        self._permanent(f"{self._marks[0]} {label}{': ' + text if text else ''}{timing}")

    def failed(self, label: str, reason: str, seconds: float | None = None) -> None:
        """'✗ label: reason (6s)': one permanent line for a step that failed."""
        timing = f" ({fmt_seconds(seconds)})" if seconds is not None else ""
        self._permanent(f"{self._marks[1]} {label}: {_short(reason, 160)}{timing}")
        self.failures_shown += 1

    @contextlib.contextmanager
    def step(self, label: str):
        """Time the block and print its line: ✓ with what it set via ok(), ✗ with what it
        set via fail(), or ✗ with the error if it raised (the error is raised again)."""
        handle, started = Step(label), self.clock()
        try:
            yield handle
        except KeyboardInterrupt:
            if not self.stopped:        # a bar that already said "Stopped by user" is enough
                self.failed(label, "stopped by user", self.clock() - started)
                self._stopped = True
            raise
        except Exception as exc:
            self.failed(label, f"{type(exc).__name__}: {exc}", self.clock() - started)
            raise
        if handle.error is not None:
            self.failed(label, handle.error, self.clock() - started)
        else:
            self.done(label, handle.text, self.clock() - started)

    def finish(self, summary: str) -> None:
        """Replace the compact status line with ``summary`` (full mode: just print it)."""
        width = self._state.get("width", 0)
        prefix = "\r" if self.compact and width else ""
        self._write(prefix + summary.ljust(width) + "\n")
        self._state["width"] = 0

    def failures(self, failed: dict[str, str], skipped: dict[str, str], session: str,
                 limit: int = SHOW_FAILED, missing: dict[str, str] | None = None) -> Path | None:
        """List failed downloads (first ``limit``) and write all of them, plus the
        skipped ones and those still MISSING the session bar (``missing``, any
        reason), to <out_dir>/failed_<session>.txt. Returns that path."""
        missing = missing or {}
        if not failed and not skipped and not missing:
            return None
        path = None
        if self.out_dir is not None:
            path = self.out_dir / f"failed_{session}.txt"
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                lines = [f"# Data update for {session}: {len(failed)} failed, {len(skipped)} skipped, "
                         f"{len(missing)} still missing the session bar", ""]
                lines += [f"FAILED   {_bare(t):<20} {r}" for t, r in sorted(failed.items())]
                lines += [f"SKIPPED  {_bare(t):<20} {r}" for t, r in sorted(skipped.items())]
                lines += [f"MISSING  {_bare(t):<20} {r}" for t, r in sorted(missing.items())]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            except OSError:
                path = None
        where = f" (full list: {path})" if path else ""
        if failed:
            self.note(f"Failed: {len(failed):,} symbols{where}")
            items = sorted(failed.items())
            width = max(len(_bare(t)) for t, _ in items[:limit])
            for ticker, reason in items[:limit]:
                self.note(f"  {_bare(ticker):<{width}}  {_short(reason)}")
            if len(items) > limit:
                self.note(f"  +{len(items) - limit:,} more")
        if skipped:
            self.note(f"Skipped: {len(skipped):,} symbols Yahoo had no data for in the last 24h, not asked again"
                      + ("" if failed else where))
        return path


def _bare(ticker: str) -> str:
    return ticker[:-3] if ticker.endswith(".NS") else ticker


def _short(reason: str, width: int = 100) -> str:
    reason = " ".join(str(reason).split())
    return reason if len(reason) <= width else reason[: width - 3] + "..."
