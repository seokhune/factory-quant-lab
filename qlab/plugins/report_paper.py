"""report.paper - per-strategy paper-trading report (service ``paper_reporter``).

``reports/paper/<id>.html``: simulated NAV vs the shadow backtest over the same bars, drawdown,
drift table (tracking error, Sharpe so far vs in-sample, drawdown), current weights and the
simulated fills. Every page states that no real order was placed.
"""
from __future__ import annotations

import html
import json
import math

import pandas as pd

from qlab.core import paper as pcore
from qlab.plugins.report_html import VENDOR, _badge, _fmt, _num, _table, _ts

PAPER_NOTE = ("Paper trading is a simulation on public data: no broker, no keys, no real orders. "
              "Simulated fills are not proof of achievable execution and not investment advice.")


def label_badge(label, mode):
    col = {"validated": "#1a7f37", "exploratory": "#bf8700"}.get(label, "#6e7781")
    m = "" if mode == "live" else ' <span class="badge" style="background:#57606a">replay</span>'
    return f'<span class="badge" style="background:{col}">{html.escape(label)}</span>{m}'


class PaperReporter:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lab = ctx.lab

    def summaries(self):
        out = []
        eng = self.ctx.get("paper_engine")
        for s in pcore.sessions(self.lab).values():
            d = eng.drift(s) if s["steps"] else {"stats": {}}
            sp = s["start"]["payload"]
            out.append({"session": s["id"], "hypothesis_id": s["hypothesis_id"], "label": sp["label"],
                        "mode": sp["mode"], "status": "stopped" if s["stop"] else "active",
                        "last_bar": s["steps"][-1]["payload"]["bar"] if s["steps"] else None,
                        "nav": s["steps"][-1]["payload"]["nav"] if s["steps"] else None,
                        "stats": d.get("stats") or {}, "seal_hash": sp["seal_hash"]})
        return out

    def write(self, hid: str):
        sess = [s for s in pcore.sessions(self.lab).values() if s["hypothesis_id"] == hid]
        if not sess:
            raise FileNotFoundError(f"no paper session for '{hid}'")
        s = sess[-1]
        d = self.ctx.get("paper_engine").drift(s)
        st = d["stats"]
        sp = s["start"]["payload"]
        pr = d["paper_returns"]
        nav = (1 + pr.fillna(0)).cumprod()
        sh = d["shadow_returns"]
        shnav = (1 + sh.fillna(0)).cumprod() if sh is not None else None
        dd = nav / nav.cummax() - 1 if len(nav) else nav
        data = {"nav": [{"time": t, "value": _num(v)} for t, v in zip(_ts(nav.index), nav)],
                "shadow": [] if shnav is None else [{"time": t, "value": _num(v)} for t, v in zip(_ts(shnav.index), shnav)],
                "dd": [{"time": t, "value": _num(v) * 100} for t, v in zip(_ts(dd.index), dd)]}
        rows = [f"<tr><td>{k}</td><td>{_fmt(st.get(k), 'pct' if k in ('total_return', 'max_drawdown', 'tracking_error', 'shadow_total_return', 'insample_max_drawdown') else '')}</td></tr>"
                for k in ("n_bars", "total_return", "shadow_total_return", "tracking_error", "sharpe_so_far",
                          "insample_sharpe", "sharpe_gap", "max_drawdown", "insample_max_drawdown")]
        last = s["steps"][-1]["payload"] if s["steps"] else {}
        wrows = [f"<tr><td>{html.escape(k)}</td><td>{_fmt(v, 'pct')}</td></tr>" for k, v in (last.get("weights") or {}).items()]
        frows = []
        for e in s["steps"]:
            for f in e["payload"]["fills"]:
                frows.append(f"<tr><td>{html.escape(e['payload']['bar'][:10])}</td><td>{html.escape(f['symbol'])}</td>"
                             f"<td>{f['side']}</td><td>{_fmt(f['from_weight'], 'pct')} → {_fmt(f['to_weight'], 'pct')}</td>"
                             f"<td>{_fmt(f['price'])}</td><td>{_fmt(f['cost'], 'pct')}</td></tr>")
        js = VENDOR.read_text(encoding="utf-8")
        page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(hid)} - paper</title>
<style>body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;color:#1f2328;max-width:1150px}}
table{{border-collapse:collapse;font-size:.9em;margin:6px 0}}td,th{{border:1px solid #d0d7de;padding:4px 8px;text-align:left}}
.badge{{color:#fff;border-radius:6px;padding:2px 9px;font-size:.8em;font-weight:600}}.null{{color:#8c959f;font-style:italic}}
.chart{{height:260px}}.warn{{background:#fff8c5;border:1px solid #d4a72c;border-radius:8px;padding:10px 14px;margin:12px 0}}
.grid{{display:grid;grid-template-columns:1fr 1fr 1.4fr;gap:18px}}</style></head><body>
<h1>Paper trading: {html.escape(hid)} {label_badge(sp['label'], sp['mode'])}</h1>
<p>Session <code>{html.escape(s['id'])}</code> · {'stopped' if s['stop'] else 'active'} · locked to seal <code>{sp['seal_hash'][:16]}…</code>
 · corrected verdict at start: {_badge(sp.get('corrected_at_start'))} · bars stepped {len(s['steps'])}</p>
<div class="warn">⚠️ {html.escape(PAPER_NOTE)}</div>
<h3>Simulated NAV (blue) vs shadow backtest on the same bars (grey)</h3><div class="chart" id="nav"></div>
<h3>Paper drawdown (%)</h3><div class="chart" id="dd" style="height:160px"></div>
<div class="grid"><div><h3>Drift</h3>{_table(rows, ['measure', 'value'])}</div>
<div><h3>Current weights</h3>{_table(wrows, ['asset', 'weight'])}</div>
<div><h3>Simulated fills</h3>{_table(frows, ['bar', 'asset', 'side', 'weight', 'fill price', 'cost'])}</div></div>
<p><small>Tracking error = annualised std of (paper − shadow) returns; non-zero values come from data revisions,
closed markets or missed bars. Charts: TradingView Lightweight Charts™ (Apache-2.0).</small></p>
<script>{js}</script>
<script>const D={json.dumps(data)};const L=window.LightweightCharts;
const base={{layout:{{background:{{color:'#fff'}},textColor:'#1f2328'}},timeScale:{{minBarSpacing:0.01}}}};
const a=L.createChart(document.getElementById('nav'),base);a.addSeries(L.LineSeries,{{color:'#0969da',lineWidth:2,title:'paper'}}).setData(D.nav);
a.addSeries(L.LineSeries,{{color:'#8c959f',lineWidth:1,title:'shadow'}}).setData(D.shadow);a.timeScale().fitContent();
const b=L.createChart(document.getElementById('dd'),base);b.addSeries(L.AreaSeries,{{lineColor:'#cf222e',topColor:'rgba(207,34,46,0.05)',bottomColor:'rgba(207,34,46,0.35)',invertFilledArea:true}}).setData(D.dd);b.timeScale().fitContent();
</script></body></html>"""
        out = self.lab.reports_dir / "paper" / f"{hid}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        return out


def apply(ctx, config):
    ctx.provide("paper_reporter", PaperReporter(ctx))
