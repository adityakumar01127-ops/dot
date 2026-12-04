"""Structured telemetry recorder for live testing & evidence-based debugging.

Writes secret-scrubbed JSONL events to `/Users/adityakumar/puni/live_trace.jsonl`
(gitignored) so every voice turn, speaker score, VLM step, and OS action has
millisecond proof. Never logs raw audio, screenshots, or API keys.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from .security.vault import scrub_secrets

TRACE_PATH = Path(__file__).resolve().parents[4] / "live_trace.jsonl"


def log_trace(event: str, **fields: Any) -> None:
    try:
        row: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
        }
        for k, v in fields.items():
            if isinstance(v, str):
                row[k] = scrub_secrets(v)[:400]
            else:
                row[k] = v
        with TRACE_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass
