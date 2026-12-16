"""Tool 4: logging / status.

Every agent step writes a JSON line to data/logs/<session>.jsonl:
    {"ts": ..., "session": ..., "step": ..., "status": "ok|error|start", "seconds": ..., "detail": {...}}
`trace_viewer.py` renders these logs as an HTML dashboard (bonus).
"""
from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from config import settings

log = logging.getLogger("agent")


@dataclass
class TraceLogger:
    session_id: str
    events: list[dict] = field(default_factory=list)

    @property
    def path(self) -> Path:
        return settings.logs_dir / f"{self.session_id}.jsonl"

    def event(self, step: str, status: str = "ok", seconds: float | None = None, **detail) -> dict:
        ev = {"ts": round(time.time(), 3), "session": self.session_id, "step": step, "status": status}
        if seconds is not None:
            ev["seconds"] = round(seconds, 2)
        if detail:
            ev["detail"] = detail
        self.events.append(ev)
        try:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass
        (log.error if status == "error" else log.info)("[%s] %s %s %s", self.session_id, step, status,
                                                         json.dumps(detail, ensure_ascii=False, default=str)[:300])
        return ev

    @contextmanager
    def step(self, name: str, **detail):
        """with trace.step("summarize"): ...  -> logs start/ok/error + duration."""
        self.event(name, "start", **detail)
        t0 = time.perf_counter()
        try:
            yield
        except Exception as e:
            self.event(name, "error", time.perf_counter() - t0, error=f"{type(e).__name__}: {e}")
            raise
        else:
            self.event(name, "ok", time.perf_counter() - t0)

    def errors(self) -> list[dict]:
        return [e for e in self.events if e["status"] == "error"]

    def timings(self) -> dict[str, float]:
        return {e["step"]: e["seconds"] for e in self.events if e["status"] == "ok" and "seconds" in e}

    def summary(self, last: int = 8) -> str:
        lines = []
        # hide 'start' markers except for a step that is still running (the very last event)
        shown = [e for i, e in enumerate(self.events) if e["status"] != "start" or i == len(self.events) - 1]
        for e in shown[-last:]:
            icon = {"ok": "✅", "error": "❌", "start": "⏳"}.get(e["status"], "•")
            secs = f" ({e['seconds']}s)" if "seconds" in e else ""
            extra = ""
            if e["status"] == "error":
                extra = f" — {e.get('detail', {}).get('error', '')}"
            elif e["status"] == "ok" and e.get("detail", {}).get("note"):
                extra = f" — {e['detail']['note']}"
            lines.append(f"{icon} {e['step']}{secs}{extra}")
        return "\n".join(lines) or "(no steps yet)"
