"""Bonus: tiny dashboard for inspecting agent traces.

    python trace_viewer.py            -> writes data/trace_dashboard.html and prints its path
Open the HTML file in a browser. Each session shows every step, status, duration and details.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from config import settings


def load_sessions() -> dict[str, list[dict]]:
    out = {}
    for f in sorted(settings.logs_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
        events = []
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        out[f.stem] = events
    return out


def render(sessions: dict[str, list[dict]]) -> str:
    parts = ["<!DOCTYPE html><html><head><meta charset='utf-8'><title>Agent traces</title><style>",
             "body{font-family:system-ui,sans-serif;margin:24px;color:#222}h2{margin-top:32px}",
             "table{border-collapse:collapse;width:100%;font-size:14px}td,th{border:1px solid #ddd;padding:6px;"
             "vertical-align:top;text-align:left}th{background:#f4f4f4}.ok{color:#18794e}.error{color:#c62828;"
             "font-weight:600}.start{color:#888}pre{margin:0;white-space:pre-wrap;max-width:700px}",
             ".bar{background:#4f7cff;height:10px;border-radius:3px}</style></head><body>",
             f"<h1>Agent traces</h1><p>{len(sessions)} session(s) from {html.escape(str(settings.logs_dir))}</p>"]
    for name, events in sessions.items():
        maxs = max([e.get("seconds", 0) for e in events] + [1])
        errs = sum(e["status"] == "error" for e in events)
        parts.append(f"<h2>{html.escape(name)} <small>({len(events)} events, {errs} errors)</small></h2>")
        parts.append("<table><tr><th>Step</th><th>Status</th><th>Seconds</th><th></th><th>Detail</th></tr>")
        for e in events:
            if e["status"] == "start" and not e.get("detail"):
                continue
            secs = e.get("seconds", "")
            bar = f"<div class='bar' style='width:{int(200 * secs / maxs)}px'></div>" if secs != "" else ""
            det = html.escape(json.dumps(e.get("detail", {}), ensure_ascii=False, indent=1)) if e.get("detail") else ""
            parts.append(f"<tr><td>{html.escape(e['step'])}</td><td class='{e['status']}'>{e['status']}</td>"
                         f"<td>{secs}</td><td>{bar}</td><td><pre>{det}</pre></td></tr>")
        parts.append("</table>")
    parts.append("</body></html>")
    return "\n".join(parts)


if __name__ == "__main__":
    out = settings.data_dir / "trace_dashboard.html"
    out.write_text(render(load_sessions()), encoding="utf-8")
    print(f"Wrote {out}")
