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


PALETTE = ["#0969da", "#1a7f37", "#bf8700", "#cf222e", "#8250df", "#1b7c83", "#bc4c00", "#57606a",
           "#e85aad", "#2da44e", "#0550ae", "#953800"]


def _series(idx, values, scale=1.0):
    return [{"time": t, "value": _num(v) * scale} for t, v in zip(_ts(idx), values) if _num(v) is not None]


def _corr_table(rets: pd.DataFrame) -> str:
    c = rets.corr(min_periods=20)
    cols = list(c.columns)
    head = "".join(f"<th>{html.escape(x)}</th>" for x in cols)
    rows = []
    for a in cols:
        cells = []
        for b in cols:
            v = c.loc[a, b]
            if v is None or (isinstance(v, float) and math.isnan(v)):
                cells.append('<td class="hm empty"><span class="null">null</span></td>')
                continue
            al = min(abs(v), 1.0)
            col = f"rgba(9,105,218,{al:.2f})" if v >= 0 else f"rgba(207,34,46,{al:.2f})"
            fg = "#fff" if al > 0.55 else "#1f2328"
            cells.append(f'<td class="hm" style="background:{col};color:{fg}">{v:.2f}</td>')
        rows.append(f"<tr><th>{html.escape(a)}</th>{''.join(cells)}</tr>")
    return f'<table class="heat"><tr><th></th>{head}</tr>{"".join(rows)}</table>'


def _read_extra(d: Path, name: str):
    p = d / f"{name}.csv"
    return pd.read_csv(p, index_col=0, parse_dates=True) if p.exists() else None


class HtmlReporter:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lab = ctx.lab

    def _tables(self, res):
        m = res["metrics"]
        metric_rows = [f"<tr><td>{html.escape(k)}</td><td>{_fmt(v, 'pct' if k in PCT else '')}</td></tr>"
                       for k, v in m.items() if not isinstance(v, (list, dict))]
        crit_rows = [f"<tr><td>{html.escape(c['metric'])} {html.escape(c['op'])} {c['value']}</td>"
                     f"<td>{_fmt(c['actual'])}</td><td>{_badge(c['status'])}</td></tr>" for c in res["criteria"]]
        gate_rows = [f"<tr><td>{html.escape(g['gate'])}</td><td>{_badge(g['status'])}</td>"
                     f"<td>{html.escape(g['detail'])}</td></tr>" for g in res["gates"]]
        return metric_rows, crit_rows, gate_rows

    def _validation_html(self, res):
        parts = []
        for g in res["gates"]:
            data = g.get("data") or {}
            if g["gate"] == "walk_forward" and data.get("folds"):
                rows = [f"<tr><td>{f['train'][0]} → {f['train'][1]}</td><td>{f['test'][0]} → {f['test'][1]}</td>"
                        f"<td><code>{html.escape(str(f['chosen']))}</code></td><td>{_fmt(f['oos_sharpe'])}</td></tr>"
                        for f in data["folds"]]
                parts.append("<h4>Walk-forward folds</h4>" + _table(rows, ["train", "test", "chosen config", "OOS Sharpe"]))
            if g["gate"] == "purged_cv" and data.get("folds"):
                rows = [f"<tr><td>{f['test'][0]} → {f['test'][1]}</td><td>{f['n_train']}</td>"
                        f"<td><code>{html.escape(str(f['chosen']))}</code></td><td>{_fmt(f['test_sharpe'])}</td></tr>"
                        for f in data["folds"]]
                parts.append("<h4>Purged + embargoed K-fold</h4>" + _table(rows, ["test fold", "train rows (purged)", "chosen config", "test Sharpe"]))
            if g["gate"] == "pbo" and data:
                parts.append(f"<h4>PBO (CSCV)</h4><p>PBO = {_fmt(data.get('pbo'))} over {data.get('n_splits')} splits of "
                             f"{data.get('n_configs')} configurations · median logit {_fmt(data.get('logit_median'))}</p>")
            if g["gate"] == "universe_pit" and (data.get("coverage")):
                rows = [f"<tr><td><b>{html.escape(c['symbol'])}</b></td><td>{html.escape(c['asset_class'])}</td>"
                        f"<td>{html.escape(c['currency'])}</td><td>{html.escape(c['calendar'])}</td><td>{c['first']}</td>"
                        f"<td>{c['last']}</td><td>{c['missing']}</td><td>{c['stale']}</td><td>{c['member_days']}</td></tr>"
                        for c in data["coverage"]]
                parts.append("<h4>Universe coverage (point in time, holdout clipped)</h4>" + _table(
                    rows, ["asset", "class", "ccy", "calendar", "first", "last", "missing (NaN)", "stale (closed, carried)", "member days"]))
        return "".join(parts)

    @staticmethod
    def _evaporation_html(ins):
        curve = ins.get("evaporation") or []
        if not curve:
            return ""
        n_now = ins.get("n_trials_now")
        bold = ' style="font-weight:700"'
        cells = "".join(f"<td{bold if p['n_trials'] == n_now else ''}>{p['n_trials']}</td>" for p in curve)
        vals = "".join(f"<td>{_fmt(p['dsr'])}</td>" for p in curve)
        return ("<section><h3>DSR evaporation <small>(Deflated Sharpe of this result vs number of trials N; "
                f"current lab N = {n_now})</small></h3><table><tr><th>N</th>{cells}</tr>"
                f"<tr><th>DSR</th>{vals}</tr></table></section>")

    def _multi_section(self, hid, phase, res, series, d, idx):
        metric_rows, crit_rows, gate_rows = self._tables(res)
        weights = _read_extra(d, "weights")
        prices = _read_extra(d, "prices")
        rets = _read_extra(d, "asset_returns")
        costs = _read_extra(d, "costs")
        syms = list(weights.columns) if weights is not None else []
        ti = series.index
        r = series["return"]
        win = 126 if len(r) > 300 else max(20, len(r) // 5)
        ppy = float((res.get("data_range") or {}).get("periods_per_year") or 252)
        roll_mu = r.rolling(win, min_periods=win // 2).mean()
        roll_sd = r.rolling(win, min_periods=win // 2).std()
        roll_sharpe = roll_mu / roll_sd * math.sqrt(ppy)
        roll_vol = roll_sd * math.sqrt(ppy)
        stack = []
        if weights is not None:
            cum = weights.clip(lower=0).cumsum(axis=1)
            for i, sym in enumerate(syms):
                stack.append({"name": sym, "color": PALETTE[i % len(PALETTE)], "data": _series(ti, cum[sym].reindex(ti), 100)})
        candles = {}
        markers = {}
        for sym in syms:
            if prices is None or f"{sym}|close" not in prices:
                continue
            o, h, l, c = (prices[f"{sym}|{f}"] for f in ("open", "high", "low", "close"))
            candles[sym] = [{"time": t, "open": _num(a), "high": _num(b), "low": _num(e), "close": _num(f)}
                            for t, a, b, e, f in zip(_ts(prices.index), o, h, l, c)
                            if None not in (_num(a), _num(b), _num(e), _num(f))]
            markers[sym] = sorted([
                {"time": int(pd.Timestamp(t["time"]).timestamp()),
                 "position": "belowBar" if t["side"] == "buy" else "aboveBar",
                 "color": "#1a7f37" if t["side"] == "buy" else "#cf222e",
                 "shape": "arrowUp" if t["side"] == "buy" else "arrowDown", "text": ""}
                for t in res["trades"] if t.get("symbol") == sym], key=lambda x: x["time"])
        data = {
            "equity": _series(ti, series["equity"]), "bench": _series(ti, series["benchmark_equity"]),
            "dd": _series(ti, series["drawdown"], 100), "stack": stack[::-1],
            "rsharpe": _series(ti, roll_sharpe), "rvol": _series(ti, roll_vol, 100),
            "cumcost": _series(ti, (series["cost"].fillna(0) + series["financing"].fillna(0)).cumsum(), 1e4),
            "candles": candles, "markers": markers, "multi": True,
        }
        att = res.get("attribution") or {}
        per = att.get("per_asset") or {}
        cls = att.get("per_class") or {}
        pct = lambda v: _fmt(v, "pct")
        a_rows = [f"<tr><td><b>{html.escape(s)}</b></td><td>{html.escape(v['asset_class'])}</td><td>{pct(v['avg_weight'])}</td>"
                  f"<td>{pct(v['gross_contrib'])}</td><td>{pct(v['costs'])}</td><td>{pct(v['financing'])}</td>"
                  f"<td>{pct(v['net_contrib'])}</td><td>{_fmt(v['turnover_annual'])}</td></tr>" for s, v in per.items()]
        c_rows = [f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(', '.join(v['assets']))}</td><td>{pct(v['avg_weight'])}</td>"
                  f"<td>{pct(v['gross_contrib'])}</td><td>{pct(v['costs'])}</td><td>{pct(v['financing'])}</td>"
                  f"<td>{pct(v['net_contrib'])}</td><td>{_fmt(v['turnover_annual'])}</td></tr>" for k, v in cls.items()]
        hdr = ["avg weight", "gross contrib", "trading costs", "financing", "net contrib", "turnover / yr"]
        options = "".join(f'<option value="{html.escape(s)}">{html.escape(s)}</option>' for s in candles)
        dr = res.get("data_range", {})
        corr = _corr_table(rets) if rets is not None and rets.shape[1] > 1 else "<p>n/a</p>"
        legend = " ".join(f'<span class="sw" style="background:{x["color"]}"></span>{html.escape(x["name"])}' for x in stack)
        return f"""
<section>
  <h2>{phase} {_badge(res['verdict'])} <small>{html.escape(str(dr.get('eval_start', ''))[:10])} → {html.escape(str(dr.get('eval_end', ''))[:10])} · grid {html.escape(str(dr.get('grid')))} · {len(syms)} assets</small></h2>
  <h3>Equity (portfolio after costs vs equal-weight universe, no costs)</h3>
  <div class="chart small" id="e{idx}"></div>
  <h3>Drawdown (%)</h3>
  <div class="chart small" id="d{idx}"></div>
  <h3>Weights over time (%, stacked, long legs)</h3>
  <div class="legend">{legend}</div>
  <div class="chart" id="w{idx}"></div>
  <div class="grid2">
    <div><h3>Rolling Sharpe ({win} bars)</h3><div class="chart small" id="rs{idx}"></div></div>
    <div><h3>Rolling volatility (%, {win} bars)</h3><div class="chart small" id="rv{idx}"></div></div>
  </div>
  <h3>Candles <select id="sel{idx}" data-k="{idx}">{options}</select> <small>prices in base currency, trade markers from the portfolio</small></h3>
  <div class="chart" id="c{idx}"></div>
  <h3>Monthly returns (%)</h3>
  {_monthly_table(series['return'])}
  <div class="grid2">
    <div><h3>Correlation of daily asset returns</h3>{corr}</div>
    <div><h3>Cumulative costs + financing (bps of equity)</h3><div class="chart small" id="cc{idx}"></div></div>
  </div>
  <h3>Attribution per asset</h3>{_table(a_rows, ['asset', 'class'] + hdr)}
  <h3>Attribution per asset class</h3>{_table(c_rows, ['class', 'assets'] + hdr)}
  <p><small>{html.escape(att.get('note', ''))}</small></p>
  <div class="grid">
    <div><h3>Pass criteria (sealed)</h3>{_table(crit_rows, ['criterion', 'actual', 'status'])}</div>
    <div><h3>Gates</h3>{_table(gate_rows, ['gate', 'status', 'detail'])}</div>
  </div>
  {self._validation_html(res)}
  <h3>Metrics</h3>{_table(metric_rows, ['metric', 'value'])}
  <script>window.QLAB_DATA = window.QLAB_DATA || {{}}; window.QLAB_DATA[{idx}] = {json.dumps(data)};</script>
</section>"""

    def _phase_section(self, hid, phase, res, series, idx, d=None):
        if res.get("assets") and d is not None:
            return self._multi_section(hid, phase, res, series, d, idx)
        metric_rows, crit_rows, gate_rows = self._tables(res)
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
  {self._validation_html(res)}
  <h3>Metrics</h3>{_table(metric_rows, ['metric', 'value'])}
  <script>window.QLAB_DATA = window.QLAB_DATA || {{}}; window.QLAB_DATA[{idx}] = {json.dumps(data)};</script>
</section>"""

    @staticmethod
    def _universe_line(spec):
        u = spec.get("universe") or {}
        if "assets" not in u:
            return (f"costs <code>{spec['costs'].get('fee_bps')}+{spec['costs'].get('slippage_bps')} bps</code> · "
                    f"next-bar-open execution")
        classes = sorted({a.get("asset_class", "?") for a in u["assets"]})
        p = spec.get("portfolio") or {}
        cm = spec.get("cost_models") or {}
        costs = ", ".join(f"{k} {v.get('fee_bps')}+{v.get('slippage_bps')}bps" for k, v in cm.items())
        return (f"universe <code>{html.escape(', '.join(a['symbol'] for a in u['assets']))}</code> "
                f"({html.escape(', '.join(classes))}; base {html.escape(str(u.get('base_currency')))}) · "
                f"rebalance <code>{html.escape(str(p.get('rebalance')))}</code> · execution <code>{html.escape(str(p.get('execution')))}</code> · "
                f"costs <code>{html.escape(costs)}</code>")

    def _data_warnings(self, spec) -> str:
        """Point-in-time caveats declared by the data sources this hypothesis used (e.g. FRED)."""
        u = spec.get("universe") or {}
        used = []
        if u.get("source"):
            used.append((u["source"], ", ".join(map(str, u.get("symbols") or [])), u.get("options") or {}))
        for a in u.get("assets") or []:
            used.append((a.get("source"), str(a.get("symbol")), a.get("options") or {}))
        for ccy, f in (u.get("fx") or {}).items():
            used.append((f.get("source"), str(f.get("symbol")), f.get("options") or {}))
        reg = self.ctx.registry("data")
        out = []
        for src, sym, opts in used:
            w = getattr(reg.get(src), "pit_warning", None)
            if w:
                lag = opts.get("publication_lag_days", 0)
                out.append(f'<div class="warn">⚠️ <b>{html.escape(str(src))}</b> ({html.escape(sym)}; '
                           f'publication_lag_days={html.escape(str(lag))}): {html.escape(w)}</div>')
        return "".join(out)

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
            sections.append(self._phase_section(hid, phase, res, series, i, d))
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
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:18px}} .legend{{font-size:.85em;margin:4px 0}}
.sw{{display:inline-block;width:11px;height:11px;border-radius:2px;margin:0 4px 0 10px;vertical-align:middle}}
select{{font-size:.9em;padding:2px 6px}}
</style></head><body>
<header>
  <div>{_badge(corrected).replace('class="badge"', 'class="badge big"')} <b>corrected verdict</b>
   &nbsp; raw in-sample: {_badge(ins.get('raw', 'PENDING'))}
   &nbsp; DSR (N={ins.get('n_trials_now', summ['attempts'])} trials, {summ['attempts']} attempts): {_fmt(ins.get('dsr_now'))}
   &nbsp; Holm p<sub>adj</sub>: {_fmt(holm.get('p_adj'))}</div>
  <h1 style="margin:10px 0 4px">{html.escape(spec.get('title') or hid)}</h1>
  <div><b>Hypothesis:</b> {html.escape(spec.get('statement') or '')}</div>
  <div><b>Seal (SHA-256):</b> <code>{first['seal_hash']}</code> · attempt #{first.get('attempt_no')} ·
   strategy <code>{html.escape(spec['strategy']['name'])}</code> params <code>{html.escape(json.dumps(spec['strategy'].get('params', {})))}</code> ·
   {self._universe_line(spec)}</div>
  <div class="warn">⚠️ {html.escape(first['disclaimer'])} Verdicts are computed by Python code from sealed criteria, not by a language model.</div>
  {self._data_warnings(spec)}
</header>
<main>{self._evaporation_html(ins)}{''.join(sections)}
<p><small>Charts: TradingView Lightweight Charts™ (Apache-2.0), https://www.tradingview.com/. Generated by factory-quant-lab.</small></p>
</main>
<script>{js}</script>
<script>
(function(){{
  const L = window.LightweightCharts; if(!L) return;
  const base = {{layout:{{background:{{color:'#ffffff'}},textColor:'#1f2328'}},grid:{{vertLines:{{color:'#eef1f4'}},horzLines:{{color:'#eef1f4'}}}},timeScale:{{borderColor:'#d0d7de',minBarSpacing:0.01}},rightPriceScale:{{borderColor:'#d0d7de'}}}};
  const mk = (id, opts) => L.createChart(document.getElementById(id), Object.assign({{}}, base, opts || {{}}));
  for (const [k, d] of Object.entries(window.QLAB_DATA || {{}})) {{
    if (d.multi) {{
      const e = mk('e'+k, {{rightPriceScale:{{borderColor:'#d0d7de', mode: 1}}}});
      e.addSeries(L.LineSeries, {{color:'#0969da',lineWidth:2,title:'portfolio'}}).setData(d.equity);
      e.addSeries(L.LineSeries, {{color:'#8c959f',lineWidth:1,title:'equal weight'}}).setData(d.bench); e.timeScale().fitContent();
      const dd = mk('d'+k);
      dd.addSeries(L.AreaSeries, {{lineColor:'#cf222e',topColor:'rgba(207,34,46,0.05)',bottomColor:'rgba(207,34,46,0.35)',invertFilledArea:true}}).setData(d.dd); dd.timeScale().fitContent();
      const w = mk('w'+k);
      for (const s of d.stack) w.addSeries(L.AreaSeries, {{lineColor:s.color,topColor:s.color,bottomColor:s.color,lineWidth:1,title:s.name,priceLineVisible:false,lastValueVisible:false}}).setData(s.data);
      w.timeScale().fitContent();
      const rs = mk('rs'+k); rs.addSeries(L.LineSeries, {{color:'#8250df',lineWidth:1}}).setData(d.rsharpe); rs.timeScale().fitContent();
      const rv = mk('rv'+k); rv.addSeries(L.LineSeries, {{color:'#bf8700',lineWidth:1}}).setData(d.rvol); rv.timeScale().fitContent();
      const cc = mk('cc'+k); cc.addSeries(L.AreaSeries, {{lineColor:'#57606a',topColor:'rgba(87,96,106,0.35)',bottomColor:'rgba(87,96,106,0.02)'}}).setData(d.cumcost); cc.timeScale().fitContent();
      const c = mk('c'+k, {{rightPriceScale:{{borderColor:'#d0d7de', mode: 1}}}});
      const cs = c.addSeries(L.CandlestickSeries, {{upColor:'#1a7f37',downColor:'#cf222e',borderVisible:false,wickUpColor:'#1a7f37',wickDownColor:'#cf222e'}});
      let mks = null;
      const show = (sym) => {{ cs.setData(d.candles[sym] || []); if (mks) mks.setMarkers(d.markers[sym] || []); else mks = L.createSeriesMarkers(cs, d.markers[sym] || []); c.timeScale().fitContent(); }};
      const sel = document.getElementById('sel'+k); const first = Object.keys(d.candles)[0];
      if (first) show(first); sel.addEventListener('change', () => show(sel.value));
      continue;
    }}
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
