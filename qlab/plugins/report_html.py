"""report.html - one HTML report per hypothesis.

Charts use TradingView Lightweight Charts (Apache-2.0), vendored in
qlab/vendor and inlined, so the report opens offline as a single file.
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path

import pandas as pd

from qlab.core import summary

VENDOR = Path(__file__).resolve().parent.parent / "vendor" / "lightweight-charts.standalone.production.js"
COLORS = {"PASS": "#1a7f37", "FAIL": "#cf222e", "ERROR": "#8250df", "PENDING": "#6e7781"}


def _fmt(v, kind=""):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return '<span class="null">null</span>'
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if kind == "pct":
            return f"{v * 100:.2f}%"
        return f"{v:.4g}"
    return html.escape(str(v))


PCT = {"total_return", "cagr", "max_drawdown", "volatility", "exposure"}


def _ts(idx):
    return [int(pd.Timestamp(t).timestamp()) for t in idx]


def _num(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


def _monthly_table(ret: pd.Series) -> str:
    r = ret.copy()
    r.index = pd.to_datetime(r.index, utc=True)
    g = r.groupby([r.index.year, r.index.month])
    monthly = g.apply(lambda s: (1 + s.dropna()).prod() - 1 if s.notna().any() else float("nan"))
    years = sorted({y for y, _ in monthly.index})
    head = "".join(f"<th>{m}</th>" for m in ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug",
                                              "Sep", "Oct", "Nov", "Dec"])
    rows = []
    for y in years:
        cells = []
        for m in range(1, 13):
            v = monthly.get((y, m))
            if v is None or (isinstance(v, float) and math.isnan(v)):
                cells.append('<td class="hm empty"></td>')
                continue
            a = min(abs(v) / 0.2, 1.0)
            col = f"rgba(26,127,55,{a:.2f})" if v >= 0 else f"rgba(207,34,46,{a:.2f})"
            cells.append(f'<td class="hm" style="background:{col}">{v * 100:.1f}</td>')
        rows.append(f"<tr><th>{y}</th>{''.join(cells)}</tr>")
    return f'<table class="heat"><tr><th></th>{head}</tr>{"".join(rows)}</table>'


def _table(rows, headers):
    th = "".join(f"<th>{h}</th>" for h in headers)
    return f"<table><tr>{th}</tr>{''.join(rows)}</table>"


def _badge(v):
    return f'<span class="badge" style="background:{COLORS.get(v, "#6e7781")}">{html.escape(str(v))}</span>'


class HtmlReporter:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lab = ctx.lab

    def _phase_section(self, hid, phase, res, series, idx):
        m = res["metrics"]
        metric_rows = [f"<tr><td>{html.escape(k)}</td><td>{_fmt(v, 'pct' if k in PCT else '')}</td></tr>"
                       for k, v in m.items()]
        crit_rows = [f"<tr><td>{html.escape(c['metric'])} {html.escape(c['op'])} {c['value']}</td>"
                     f"<td>{_fmt(c['actual'])}</td><td>{_badge(c['status'])}</td></tr>" for c in res["criteria"]]
        gate_rows = [f"<tr><td>{html.escape(g['gate'])}</td><td>{_badge(g['status'])}</td>"
                     f"<td>{html.escape(g['detail'])}</td></tr>" for g in res["gates"]]
        data = {
            "candles": [{"time": t, "open": _num(o), "high": _num(h), "low": _num(l), "close": _num(c)}
                        for t, o, h, l, c in zip(_ts(series.index), series["open"], series["high"],
                                                 series["low"], series["close"])
                        if None not in (_num(o), _num(h), _num(l), _num(c))],
            "equity": [{"time": t, "value": _num(v)} for t, v in zip(_ts(series.index), series["equity"]) if _num(v) is not None],
            "bench": [{"time": t, "value": _num(v)} for t, v in zip(_ts(series.index), series["benchmark_equity"]) if _num(v) is not None],
            "dd": [{"time": t, "value": _num(v) * 100} for t, v in zip(_ts(series.index), series["drawdown"]) if _num(v) is not None],
            "markers": sorted([
                {"time": int(pd.Timestamp(t["time"]).timestamp()),
                 "position": "belowBar" if t["side"] == "buy" else "aboveBar",
                 "color": "#1a7f37" if t["side"] == "buy" else "#cf222e",
                 "shape": "arrowUp" if t["side"] == "buy" else "arrowDown",
                 "text": ("BUY" if t["side"] == "buy" else "SELL")} for t in res["trades"]],
                key=lambda x: x["time"]),
        }
        dr = res.get("data_range", {})
        return f"""
<section>
  <h2>{phase} {_badge(res['verdict'])} <small>{html.escape(str(dr.get('eval_start', ''))[:10])} → {html.escape(str(dr.get('eval_end', ''))[:10])}</small></h2>
  <div class="chart" id="c{idx}"></div>
  <h3>Equity (strategy vs buy &amp; hold, no costs on benchmark)</h3>
  <div class="chart small" id="e{idx}"></div>
  <h3>Drawdown (%)</h3>
  <div class="chart small" id="d{idx}"></div>
  <h3>Monthly returns (%)</h3>
  {_monthly_table(series['return'])}
  <div class="grid">
    <div><h3>Pass criteria (sealed)</h3>{_table(crit_rows, ['criterion', 'actual', 'status'])}</div>
    <div><h3>Gates</h3>{_table(gate_rows, ['gate', 'status', 'detail'])}</div>
  </div>
  <h3>Metrics</h3>{_table(metric_rows, ['metric', 'value'])}
  <script>window.QLAB_DATA = window.QLAB_DATA || {{}}; window.QLAB_DATA[{idx}] = {json.dumps(data)};</script>
</section>"""

    def write(self, hid: str) -> Path:
        lab = self.lab
        sections = []
        first = None
        for i, phase in enumerate(("insample", "holdout")):
            d = lab.result_dir(hid, phase)
            if not (d / "result.json").exists():
                continue
            res = json.loads((d / "result.json").read_text(encoding="utf-8"))
            series = pd.read_csv(d / "series.csv", index_col=0, parse_dates=True)
            first = first or res
            sections.append(self._phase_section(hid, phase, res, series, i))
        if first is None:
            raise FileNotFoundError(f"no results for '{hid}' yet - run the backtest first")
        summ = summary.lab_summary(lab)
        row = next((h for h in summ["hypotheses"] if h["id"] == hid), {})
        corrected = row.get("corrected", "PENDING")
        ins = row.get("insample") or {}
        holm = ins.get("holm") or {}
        spec = first["spec"]
        js = VENDOR.read_text(encoding="utf-8")
        page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(hid)} - qlab report</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f6f8fa;color:#1f2328}}
header{{background:#fff;border-bottom:1px solid #d0d7de;padding:20px 28px}}
main{{padding:8px 28px 40px;max-width:1200px}}
section{{background:#fff;border:1px solid #d0d7de;border-radius:10px;padding:18px;margin:18px 0}}
.badge{{color:#fff;border-radius:6px;padding:2px 9px;font-size:.8em;font-weight:600;vertical-align:middle}}
.big{{font-size:1.15em;padding:4px 12px}}
.chart{{height:380px}} .chart.small{{height:200px}}
table{{border-collapse:collapse;font-size:.9em;margin:6px 0}} td,th{{border:1px solid #d0d7de;padding:4px 8px;text-align:left}}
.heat td{{text-align:right;min-width:42px}} .null{{color:#8c959f;font-style:italic}}
.grid{{display:grid;grid-template-columns:1fr 1.4fr;gap:18px}} code{{font-size:.85em;word-break:break-all}}
.warn{{background:#fff8c5;border:1px solid #d4a72c;border-radius:8px;padding:10px 14px;margin-top:12px}}
small{{color:#57606a;font-weight:normal}}
</style></head><body>
<header>
  <div>{_badge(corrected).replace('class="badge"', 'class="badge big"')} <b>corrected verdict</b>
   &nbsp; raw in-sample: {_badge(ins.get('raw', 'PENDING'))}
   &nbsp; DSR (N={summ['attempts']} attempts): {_fmt(ins.get('dsr_now'))}
   &nbsp; Holm p<sub>adj</sub>: {_fmt(holm.get('p_adj'))}</div>
  <h1 style="margin:10px 0 4px">{html.escape(spec.get('title') or hid)}</h1>
  <div><b>Hypothesis:</b> {html.escape(spec.get('statement') or '')}</div>
  <div><b>Seal (SHA-256):</b> <code>{first['seal_hash']}</code> · attempt #{first.get('attempt_no')} ·
   strategy <code>{html.escape(spec['strategy']['name'])}</code> params <code>{html.escape(json.dumps(spec['strategy'].get('params', {})))}</code> ·
   costs <code>{spec['costs'].get('fee_bps')}+{spec['costs'].get('slippage_bps')} bps</code> · next-bar-open execution</div>
  <div class="warn">⚠️ {html.escape(first['disclaimer'])} Verdicts are computed by Python code from sealed criteria, not by a language model.</div>
</header>
<main>{''.join(sections)}
<p><small>Charts: TradingView Lightweight Charts™ (Apache-2.0), https://www.tradingview.com/. Generated by factory-quant-lab.</small></p>
</main>
<script>{js}</script>
<script>
(function(){{
  const L = window.LightweightCharts; if(!L) return;
  const base = {{layout:{{background:{{color:'#ffffff'}},textColor:'#1f2328'}},grid:{{vertLines:{{color:'#eef1f4'}},horzLines:{{color:'#eef1f4'}}}},timeScale:{{borderColor:'#d0d7de'}},rightPriceScale:{{borderColor:'#d0d7de'}}}};
  for (const [k, d] of Object.entries(window.QLAB_DATA || {{}})) {{
    const c = L.createChart(document.getElementById('c'+k), Object.assign({{}}, base, {{rightPriceScale:{{borderColor:'#d0d7de', mode: 1}}}}));
    const s = c.addSeries(L.CandlestickSeries, {{upColor:'#1a7f37',downColor:'#cf222e',borderVisible:false,wickUpColor:'#1a7f37',wickDownColor:'#cf222e'}});
    s.setData(d.candles); if (d.markers.length) L.createSeriesMarkers(s, d.markers); c.timeScale().fitContent();
    const e = L.createChart(document.getElementById('e'+k), Object.assign({{}}, base, {{rightPriceScale:{{borderColor:'#d0d7de', mode: 1}}}}));
    e.addSeries(L.LineSeries, {{color:'#0969da',lineWidth:2,title:'strategy'}}).setData(d.equity);
    e.addSeries(L.LineSeries, {{color:'#8c959f',lineWidth:1,title:'buy & hold'}}).setData(d.bench); e.timeScale().fitContent();
    const dd = L.createChart(document.getElementById('d'+k), base);
    dd.addSeries(L.AreaSeries, {{lineColor:'#cf222e',topColor:'rgba(207,34,46,0.05)',bottomColor:'rgba(207,34,46,0.35)',invertFilledArea:true}}).setData(d.dd); dd.timeScale().fitContent();
  }}
}})();
</script></body></html>"""
        out = lab.report_path(hid)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        return out


def apply(ctx, config):
    ctx.provide("reporter", HtmlReporter(ctx))
