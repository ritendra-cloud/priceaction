"""Scan output: CSVs and one self-contained HTML report with plotly charts.

Both are optional (scan --csv / --html) and go to output/<YYYY-MM-DD>/:
    candidates.csv      today's setups, ranked                    (write_csvs)
    trades.csv          every historical trade behind the statistics
    setup_stats.csv     per-setup backtest summary across the universe
    report.html         sortable candidate table, one chart per candidate,  (write_html)
                        and the per-setup summary (plotly.js embedded, works offline)
"""

from __future__ import annotations

import html
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

from pa_scanner import PROJECT_ROOT
from pa_scanner.engine.backtest import summarize
from pa_scanner.engine.bars import prepare

OUTPUT_ROOT = PROJECT_ROOT / "output"
CHART_BARS = 120
WEEKENDS = [dict(bounds=["sat", "mon"])]
COLORS = {"entry": "#1f77b4", "stop": "#d62728", "T1": "#66bb6a", "T2": "#2ca02c", "T3": "#1b5e20",
          "ema": "#ff7f0e"}

TABLE_COLUMNS = [
    "symbol", "setup", "side", "signal_date", "close", "entry_stop", "stop_loss", "t1", "t2", "t3",
    "t3_basis", "risk_pct", "trend", "always_in", "stock_trades", "stock_win_rate", "stock_avg_r",
    "universe_trades", "universe_win_rate", "universe_avg_r", "score", "qty",
]


# ---- charts ---------------------------------------------------------------------------

def _candles(df: pd.DataFrame, name: str = "") -> go.Candlestick:
    return go.Candlestick(
        x=df.index, open=df["open"], high=df["high"], low=df["low"], close=df["close"],
        name=name or "price", showlegend=False,
        increasing_line_color="#26a69a", decreasing_line_color="#ef5350",
    )


def _fmt(value, spec: str, fallback: str = "-") -> str:
    return fallback if value is None or pd.isna(value) else format(value, spec)


def candidate_chart(df: pd.DataFrame, row: pd.Series, bars: int = CHART_BARS) -> go.Figure:
    """Last ``bars`` bars, 20 EMA, the signal bar shaded, entry/stop/T1/T2/T3 lines."""
    ema = prepare(df)["ema"]
    view = df.iloc[-bars:]
    fig = go.Figure([_candles(view, row["symbol"])])
    fig.add_trace(go.Scatter(x=view.index, y=ema.iloc[-bars:], name="EMA 20",
                             line=dict(color=COLORS["ema"], width=1.5)))
    signal_day = pd.Timestamp(row["signal_date"])
    fig.add_vrect(x0=signal_day - pd.Timedelta(hours=12), x1=signal_day + pd.Timedelta(hours=12),
                  fillcolor="gold", opacity=0.35, line_width=0, layer="below")
    lines = [("entry", "entry_stop"), ("stop", "stop_loss")]
    lines += [(t.upper(), t) for t in ("t1", "t2", "t3") if t in row.index] or [("T2", "target")]
    for label, column in lines:
        fig.add_hline(y=row[column], line=dict(color=COLORS[label], dash="dash", width=1.2),
                      annotation_text=f"{label} {row[column]:,.2f}", annotation_position="right")
    title = (
        f"<b>{row['symbol']}</b> · {row['setup']} {row['side']} · signal {row['signal_date']}"
        f"<br><sup>stock: {int(row['stock_trades'])} trades, win {_fmt(row['stock_win_rate'], '.0%')}, "
        f"avg {_fmt(row['stock_avg_r'], '+.2f')}R · universe: {int(row['universe_trades'])} trades, "
        f"win {_fmt(row['universe_win_rate'], '.0%')}, avg {_fmt(row['universe_avg_r'], '+.2f')}R · "
        f"score {_fmt(row['score'], '+.2f')} · risk {row['risk_pct']:.1f}%</sup>"
    )
    fig.update_layout(title=title, height=480, margin=dict(l=40, r=110, t=80, b=30),
                      xaxis_rangeslider_visible=False, xaxis_rangebreaks=WEEKENDS,
                      template="plotly_white", legend=dict(orientation="h", y=1.02, x=0))
    return fig


def history_chart(df: pd.DataFrame, signals: pd.DataFrame, trades: pd.DataFrame, symbol: str) -> go.Figure:
    """Whole history with every signal marked by its outcome."""
    ema = prepare(df)["ema"]
    fig = go.Figure([_candles(df, symbol)])
    fig.add_trace(go.Scatter(x=df.index, y=ema, name="EMA 20", line=dict(color=COLORS["ema"], width=1)))

    by_bar = trades.set_index(["signal_bar", "setup"]) if not trades.empty else None
    outcome_style = {
        "win": "#2ca02c", "loss": "#d62728", "open": "#1f77b4", "not filled": "#9e9e9e",
    }
    points: dict[str, list] = {k: [] for k in outcome_style}
    for sig in signals.itertuples(index=False):
        trade = None
        if by_bar is not None and (sig.bar, sig.setup) in by_bar.index:
            trade = by_bar.loc[(sig.bar, sig.setup)]
            if isinstance(trade, pd.DataFrame):
                trade = trade.iloc[0]
        if trade is None:
            outcome, detail = "not filled", "order not filled"
        elif trade["exit_reason"] == "open":
            outcome, detail = "open", "still open"
        else:
            outcome = "win" if trade["r"] > 0 else "loss"
            detail = f"{trade['exit_reason']} {trade['r']:+.2f}R in {int(trade['bars'])} bars"
        long = sig.direction > 0
        y = df["low"].iat[sig.bar] * 0.985 if long else df["high"].iat[sig.bar] * 1.015
        points[outcome].append((sig.date, y, "triangle-up" if long else "triangle-down",
                                f"{sig.setup} {'BUY' if long else 'SELL'}<br>entry {sig.entry:,.2f} "
                                f"stop {sig.stop:,.2f}<br>{detail}"))
    for outcome, rows in points.items():
        if not rows:
            continue
        x, y, symbols, text = zip(*rows)
        fig.add_trace(go.Scatter(
            x=x, y=y, mode="markers", name=f"{outcome} ({len(rows)})", text=text, hoverinfo="text+x",
            marker=dict(symbol=list(symbols), size=9, color=outcome_style[outcome],
                        line=dict(width=0.5, color="black")),
        ))
    closed = trades[trades["exit_reason"] != "open"] if not trades.empty else trades
    stats = summarize(closed).loc["ALL"] if not closed.empty else None
    subtitle = (f"{int(stats['trades'])} trades, win {stats['win_rate']:.0%}, avg {stats['avg_r']:+.2f}R, "
                f"total {stats['total_r']:+.1f}R" if stats is not None else "no closed trades")
    fig.update_layout(title=f"<b>{symbol}</b>: every signal since {df.index[0].date()}<br><sup>{subtitle}</sup>",
                      height=650, template="plotly_white", xaxis_rangebreaks=WEEKENDS,
                      xaxis_rangeslider_visible=True, legend=dict(orientation="h", y=1.04, x=0))
    return fig


# ---- HTML ---------------------------------------------------------------------------------

_STYLE = """
body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;color:#222}
h1{margin-bottom:4px} .muted{color:#666}
table.sortable{border-collapse:collapse;font-size:13px;margin:12px 0 28px}
table.sortable th,table.sortable td{border:1px solid #ddd;padding:4px 8px;text-align:right}
table.sortable td:nth-child(-n+3),table.sortable th:nth-child(-n+3){text-align:left}
table.sortable th{background:#f4f4f4;cursor:pointer;position:sticky;top:0;user-select:none}
table.sortable th:after{content:" \\2195";color:#aaa}
tr.buy td:nth-child(3){color:#1b7f3a;font-weight:600} tr.sell td:nth-child(3){color:#c62828;font-weight:600}
.chart{margin:18px 0 30px;border-top:1px solid #eee;padding-top:8px}
"""

_SORT_JS = """
document.querySelectorAll('table.sortable th').forEach(function(th){
  th.addEventListener('click',function(){
    var table=th.closest('table'),body=table.tBodies[0],idx=[...th.parentNode.children].indexOf(th);
    var asc=th.dataset.asc!=='1'; th.parentNode.querySelectorAll('th').forEach(h=>delete h.dataset.asc);
    th.dataset.asc=asc?'1':'0';
    var rows=[...body.rows];
    rows.sort(function(a,b){
      var x=a.cells[idx].dataset.v??a.cells[idx].textContent, y=b.cells[idx].dataset.v??b.cells[idx].textContent;
      var nx=parseFloat(x), ny=parseFloat(y);
      var c=(!isNaN(nx)&&!isNaN(ny))?nx-ny:String(x).localeCompare(String(y));
      return asc?c:-c;});
    rows.forEach(r=>body.appendChild(r));});});
"""


def _cell(value) -> str:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return '<td data-v="-1e18">-</td>'
    if isinstance(value, float):
        text = f"{value:,.2f}" if abs(value) >= 1 or value == 0 else f"{value:.3f}"
        return f'<td data-v="{value}">{text}</td>'
    return f"<td>{html.escape(str(value))}</td>"


def html_table(frame: pd.DataFrame, columns: list[str], index: bool = False, link_column: str | None = None) -> str:
    frame = frame.reset_index() if index else frame
    columns = [c for c in columns if c in frame.columns]
    head = "".join(f"<th>{html.escape(c)}</th>" for c in columns)
    body = []
    for i, row in enumerate(frame[columns].itertuples(index=False)):
        side = getattr(row, "side", "")
        cls = f' class="{str(side).lower()}"' if side else ""
        cells = []
        for column, value in zip(columns, row):
            if column == link_column:
                cells.append(f'<td><a href="#chart-{i}">{html.escape(str(value))}</a></td>')
            else:
                cells.append(_cell(value))
        body.append(f"<tr{cls}>{''.join(cells)}</tr>")
    return f'<table class="sortable"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def _stats(trades: pd.DataFrame) -> pd.DataFrame:
    closed = trades[trades["exit_reason"] != "open"] if not trades.empty else trades
    return summarize(closed) if not closed.empty else pd.DataFrame()


def write_csvs(candidates: pd.DataFrame, trades: pd.DataFrame, session: str,
               out_root: str | Path = OUTPUT_ROOT) -> Path:
    """Write output/<session>/{candidates,trades,setup_stats}.csv; returns the folder."""
    folder = Path(out_root) / session
    folder.mkdir(parents=True, exist_ok=True)
    candidates.to_csv(folder / "candidates.csv", index=False)
    trades.to_csv(folder / "trades.csv", index=False)
    _stats(trades).to_csv(folder / "setup_stats.csv")
    return folder


def write_html(
    candidates: pd.DataFrame,
    trades: pd.DataFrame,
    load_frame,
    session: str,
    title: str = "Price Action Scanner",
    out_root: str | Path = OUTPUT_ROOT,
    max_charts: int = 100,
) -> Path:
    """Write output/<session>/report.html; returns its path.

    ``load_frame(symbol)`` returns the symbol's OHLC contract frame.
    """
    folder = Path(out_root) / session
    folder.mkdir(parents=True, exist_ok=True)
    stats = _stats(trades)
    charts = []
    for i, row in candidates.head(max_charts).iterrows():
        try:
            fig = candidate_chart(load_frame(row["symbol"]), row)
            charts.append(f'<div class="chart" id="chart-{i}">'
                          f'{fig.to_html(full_html=False, include_plotlyjs=False)}</div>')
        except Exception as exc:  # a chart failure must not lose the report
            charts.append(f'<div class="chart" id="chart-{i}"><p>{html.escape(row["symbol"])}: chart failed ({html.escape(str(exc))})</p></div>')

    skipped = candidates.attrs.get("skipped", {})
    stats_html = (html_table(stats.round(3), ["setup", *stats.columns], index=True)
                  if not stats.empty else "<p>No closed trades.</p>")
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)} {session}</title>
<style>{_STYLE}</style><script>{get_plotlyjs()}</script></head><body>
<h1>{html.escape(title)}: {session}</h1>
<p class="muted">{len(candidates)} candidates · skipped {html.escape(str(skipped or "none"))} ·
click a column to sort, a symbol to jump to its chart.
Statistics come from a conservative daily-bar backtest of each setup's past signals.</p>
<h2>Candidates</h2>
{html_table(candidates, TABLE_COLUMNS, link_column="symbol") if not candidates.empty else "<p>No candidates today.</p>"}
<h2>Per-setup backtest, whole universe</h2>
{stats_html}
<h2>Charts</h2>
{''.join(charts) or '<p>No charts.</p>'}
<script>{_SORT_JS}</script>
</body></html>"""
    path = folder / "report.html"
    path.write_text(page, encoding="utf-8")
    return path


def write_report(candidates, trades, load_frame, session, title="Price Action Scanner",
                 out_root=OUTPUT_ROOT, max_charts=100) -> Path:
    """Both the CSVs and report.html; returns the path of report.html."""
    write_csvs(candidates, trades, session, out_root)
    return write_html(candidates, trades, load_frame, session, title, out_root, max_charts)
