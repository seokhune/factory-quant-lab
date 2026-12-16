"""dashboard - reports/index.html with every hypothesis and its corrected verdict."""
from __future__ import annotations

import html
import json
from pathlib import Path

from qlab.core import summary
from qlab.plugins.report_html import _badge, _fmt


def _coverage(lab, hid):
    """Asset classes and asset count of a sealed hypothesis (from its sealed spec)."""
    try:
        doc = json.loads(lab.sealed_path(hid, "insample").read_text(encoding="utf-8"))
        u = doc["spec"]["universe"]
    except Exception:
        return "-", 0, []
    if "assets" in u:
        classes = sorted({a.get("asset_class", "?") for a in u["assets"]})
        return ", ".join(classes), len(u["assets"]), classes
    return "single-source", len(u.get("symbols") or []), ["single"]


class Dashboard:
    def __init__(self, ctx):
        self.lab = ctx.lab
        self.ctx = ctx

    def _paper_section(self):
        if not self.ctx.has("paper_reporter"):
            return ""
        try:
            items = self.ctx.get("paper_reporter").summaries()
        except Exception as exc:  # paper view must never break the research dashboard
            return f"<h2>Paper trading</h2><p>paper summary unavailable: {html.escape(str(exc))}</p>"
        if not items:
            return "<h2>Paper trading (simulation)</h2><p>no paper sessions yet</p>"
        head = ("<tr><th>hypothesis</th><th>label</th><th>status</th><th>last bar</th><th>bars</th><th>return</th>"
                "<th>Sharpe so far</th><th>in-sample Sharpe</th><th>max DD</th><th>tracking error</th><th></th></tr>")
        val = [p for p in items if p["label"] == "validated" and p["mode"] == "live"]
        other = [p for p in items if not (p["label"] == "validated" and p["mode"] == "live")]
        out = "<h2>Paper trading (simulation, no real orders)</h2><h3>Validated, live forward</h3>"
        out += f"<table>{head}{''.join(_paper_rows(val)) or '<tr><td colspan=11>none</td></tr>'}</table>"
        out += "<h3>Exploratory or replay (shown separately, not validated forward evidence)</h3>"
        out += f"<table>{head}{''.join(_paper_rows(other)) or '<tr><td colspan=11>none</td></tr>'}</table>"
        return out

    def write(self) -> Path:
        s = summary.lab_summary(self.lab)
        rows = []
        class_count = {}
        for h in s["hypotheses"]:
            ins = h.get("insample") or {}
            ho = h.get("holdout") or {}
            holm = ins.get("holm") or {}
            link = f'<a href="{html.escape(h["id"])}/report.html">report</a>' \
                if (self.lab.report_path(h["id"])).exists() else "-"
            cov, n_assets, classes = _coverage(self.lab, h["id"])
            for c in classes:
                class_count[c] = class_count.get(c, 0) + 1
            rows.append(
                f"<tr><td><b>{html.escape(h['id'])}</b><br><small>{html.escape(h.get('title') or '')}</small></td>"
                f"<td>{html.escape(cov)}<br><small>{n_assets} asset(s)</small></td>"
                f"<td>#{h['attempt_no']}</td><td>{_badge(ins.get('raw', 'PENDING'))}</td>"
                f"<td>{_fmt(ins.get('dsr_now'))}</td><td>{_fmt(holm.get('p_adj'))}</td>"
                f"<td>{_badge(h.get('corrected', 'PENDING'))}</td><td>{_badge(ho.get('raw', 'PENDING'))}</td>"
                f"<td><code>{h['seal_hash'][:12]}…</code></td><td>{link}</td></tr>")
        coverage_line = " · ".join(f"<b>{html.escape(k)}</b> {v}" for k, v in sorted(class_count.items())) or "none yet"
        paper_html = self._paper_section()
        chk = s["check"]
        status = _badge("PASS" if chk["ok"] else "ERROR")
        problems = "".join(f"<li>{html.escape(p)}</li>" for p in chk["problems"]) or "<li>none</li>"
        page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>qlab dashboard</title>
<style>body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:28px;color:#1f2328}}
table{{border-collapse:collapse}}td,th{{border:1px solid #d0d7de;padding:6px 10px;text-align:left;vertical-align:top}}
.badge{{color:#fff;border-radius:6px;padding:2px 9px;font-size:.8em;font-weight:600}}small{{color:#57606a}}
.null{{color:#8c959f;font-style:italic}}.warn{{background:#fff8c5;border:1px solid #d4a72c;border-radius:8px;padding:10px 14px;margin:14px 0}}</style>
</head><body>
<h1>Research lab dashboard</h1>
<p>Integrity check {status} · attempts (sealed hypotheses): <b>{s['attempts']}</b> · seals {chk['seals']} · runs {chk['runs']} ·
Holm α = {s['alpha']} · DSR threshold {s['dsr_threshold']} (trials: {s.get('dsr_trials')}) · ledger head <code>{chk['ledger_head'][:16]}…</code></p>
<p>Asset-class coverage: {coverage_line}</p>
<table><tr><th>hypothesis</th><th>asset classes</th><th>attempt</th><th>raw in-sample</th><th>DSR (current N)</th><th>Holm p<sub>adj</sub></th>
<th>corrected</th><th>holdout</th><th>seal</th><th></th></tr>{''.join(rows) or '<tr><td colspan=10>no hypotheses sealed yet</td></tr>'}</table>
{paper_html}
<h3>Integrity problems</h3><ul>{problems}</ul>
<div class="warn">⚠️ Backtest results are hypothetical, are not proof of future performance, and are not investment advice.
Corrected verdicts deflate every result by the number of attempts and apply Holm across hypotheses.</div>
</body></html>"""
        out = self.lab.reports_dir / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        return out


def _paper_rows(items):
    from qlab.plugins.report_paper import label_badge
    rows = []
    for p in items:
        st = p["stats"]
        link = f'<a href="paper/{html.escape(p["hypothesis_id"])}.html">paper report</a>'
        rows.append(f"<tr><td><b>{html.escape(p['hypothesis_id'])}</b><br><small>{html.escape(p['session'])}</small></td>"
                    f"<td>{label_badge(p['label'], p['mode'])}</td><td>{p['status']}</td>"
                    f"<td>{html.escape(str(p['last_bar'] or '-')[:10])}</td><td>{st.get('n_bars', 0)}</td>"
                    f"<td>{_fmt(st.get('total_return'), 'pct')}</td><td>{_fmt(st.get('sharpe_so_far'))}</td>"
                    f"<td>{_fmt(st.get('insample_sharpe'))}</td><td>{_fmt(st.get('max_drawdown'), 'pct')}</td>"
                    f"<td>{_fmt(st.get('tracking_error'), 'pct')}</td><td>{link}</td></tr>")
    return rows


def apply(ctx, config):
    ctx.provide("dashboard", Dashboard(ctx))
