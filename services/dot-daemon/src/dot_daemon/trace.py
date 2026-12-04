"""Structured telemetry recorder for live testing & evidence-based debugging.

Writes secret-scrubbed JSONL events to `live_trace.jsonl` at repo root
(gitignored) so every voice turn, speaker score, VLM step, and OS action has
millisecond proof. Never logs raw audio, screenshots, or API keys.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

from .security.vault import scrub_secrets

TRACE_PATH = Path(__file__).resolve().parents[4] / "live_trace.jsonl"
MAX_TRACE_BYTES = 2 * 1024 * 1024  # 2 MB cap; trims to last ~512 KB on overflow
TRIM_KEEP_BYTES = 512 * 1024


def _resolve_trace_path() -> Path | None:
    custom = os.environ.get("DOT_TRACE_PATH")
    if custom:
        return Path(custom)
    # Prevent pytest runs from polluting the production live_trace.jsonl
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    return TRACE_PATH


def _rotate_if_needed(path: Path) -> None:
    try:
        size = path.stat().st_size
        if size <= MAX_TRACE_BYTES:
            return
        raw = path.read_bytes()
        tail = raw[-TRIM_KEEP_BYTES:]
        nl = tail.find(b"\n")
        if nl != -1:
            tail = tail[nl + 1 :]
        path.write_bytes(tail)
    except OSError:
        pass


def log_trace(event: str, **fields: Any) -> None:
    path = _resolve_trace_path()
    if path is None:
        return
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
        _rotate_if_needed(path)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass
