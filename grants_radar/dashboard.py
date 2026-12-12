"""Self-contained static HTML dashboard (no JavaScript, no external assets)."""
from __future__ import annotations

from html import escape

CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f6f7f9;color:#1d2330}
header{background:#1d2330;color:#fff;padding:20px 28px}
header h1{margin:0;font-size:22px}header p{margin:4px 0 0;opacity:.8;font-size:14px}
main{padding:24px 28px;max-width:1200px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:24px}
.kpi{background:#fff;border-radius:10px;padding:14px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.kpi b{display:block;font-size:26px}.kpi span{font-size:13px;color:#5b6475}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;margin-bottom:24px}
th,td{padding:9px 10px;text-align:left;font-size:14px;border-bottom:1px solid #eceef2;vertical-align:top}
th{background:#eef1f5;font-weight:600}
.bar{background:#e4e7ec;border-radius:4px;height:8px;width:90px;display:inline-block;margin-right:6px}
.bar i{display:block;height:8px;border-radius:4px;background:#2f6fde}
.tag{border-radius:10px;padding:2px 8px;font-size:12px;font-weight:600}
.pursue{background:#dff5e3;color:#14692a}.watch{background:#fff3cd;color:#7a5600}.discard{background:#eceef2;color:#5b6475}
.critical{background:#fde2e1;color:#a11d17}.warning{background:#fff3cd;color:#7a5600}.info{background:#e3edfd;color:#1f4fa3}
small{color:#5b6475}footer{padding:0 28px 28px;font-size:12px;color:#5b6475;max-width:1200px}
"""


def _e(value) -> str:
    return escape("" if value is None else str(value))


def _deadline(row: dict) -> str:
    if row.get("close_date"):
        left = row.get("days_left")
        suffix = "closed" if left is not None and left < 0 else f"{left} d"
        return f"{_e(row['close_date'])} <small>({suffix})</small>"
    return f"<small>{_e(row.get('deadline_text') or 'unknown')}</small>"


def render_html(dashboard: dict) -> str:
    kpis = dashboard["kpis"]
    labels = [("grants", "Grants tracked"), ("pursue", "Pursue"), ("watch", "Watch"),
              ("pursuing", "In progress"), ("critical_alerts", "Critical alerts"), ("alerts", "All alerts")]
    cards = "".join(f'<div class="kpi"><b>{_e(kpis.get(k, 0))}</b><span>{_e(t)}</span></div>' for k, t in labels)
    alert_rows = "".join(
        f'<tr><td><span class="tag {_e(a["severity"])}">{_e(a["severity"])}</span></td><td>{_e(a["type"])}</td>'
        f'<td>{_e(a["grant_id"])}</td><td>{_e(a["title"])}</td><td>{_e(a["message"])}</td></tr>'
        for a in dashboard["alerts"]
    ) or '<tr><td colspan="5"><small>No alerts.</small></td></tr>'
    grant_rows = []
    for row in dashboard["grants"]:
        title = _e(row["title"])
        if row.get("url") and str(row["url"]).startswith(("https://", "http://")):
            title = f'<a href="{_e(row["url"])}" rel="noopener noreferrer">{title}</a>'
        reasons = "; ".join(row.get("reasons") or [])
        grant_rows.append(
            f'<tr><td><span class="bar"><i style="width:{int(row["score"])}%"></i></span>{_e(row["score"])}</td>'
            f'<td><span class="tag {_e(row["decision"])}">{_e(row["decision"])}</span><br><small>{_e(row["reviewer"])}</small></td>'
            f'<td>{title}<br><small>{_e(row["id"])} · {_e(row["organization"])}</small></td>'
            f'<td>{_deadline(row)}</td><td>{_e(row["status"])}</td><td><small>{_e(reasons)}</small></td></tr>'
        )
    body = "".join(grant_rows) or '<tr><td colspan="6"><small>No grants yet.</small></td></tr>'
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>grants-radar · {_e(dashboard['today'])}</title><style>{CSS}</style></head><body>"
        f"<header><h1>grants-radar</h1><p>Profile: {_e(dashboard['profile'])} · data as of {_e(dashboard['today'])}"
        f" · v{_e(dashboard['version'])}</p></header><main>"
        f'<section class="kpis">{cards}</section>'
        "<h2>Alerts</h2><table><thead><tr><th>Severity</th><th>Type</th><th>Grant</th><th>Title</th><th>Message</th>"
        f"</tr></thead><tbody>{alert_rows}</tbody></table>"
        "<h2>Grants</h2><table><thead><tr><th>Score</th><th>Decision</th><th>Grant</th><th>Deadline</th>"
        f"<th>Status</th><th>Reasons</th></tr></thead><tbody>{body}</tbody></table></main>"
        f"<footer>{_e(dashboard.get('notice', ''))}</footer></body></html>\n"
    )
