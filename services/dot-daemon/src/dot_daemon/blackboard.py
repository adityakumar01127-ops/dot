"""Thread-safe Shared Working-Memory Blackboard across concurrent & sequential tasks.

Allows Task A (e.g. parallel web research, PDF extraction, contact lookup) to store
structured findings, tables, and output file paths in memory so Task B (e.g. create
PPT / Word doc / Excel sheet / email draft) consumes exact structured data without
relying on or clobbering the OS clipboard.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
import threading
from typing import Any, Optional


def _slug_key(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return s[:56] or "item"


@dataclass
class BlackboardEntry:
    key: str
    kind: str  # "research" | "table" | "file" | "pdf_extract" | "contact" | "note"
    title: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_public(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "title": self.title,
            "preview": self.content[:280],
            "metadata": dict(self.metadata),
            "updated_at": self.updated_at,
        }


class BlackboardStore:
    MAX_ENTRIES = 50

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[BlackboardEntry] = []

    def put(
        self,
        *,
        kind: str,
        title: str,
        content: str,
        key: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> BlackboardEntry:
        clean_key = _slug_key(key or f"{kind}-{title}")
        entry = BlackboardEntry(
            key=clean_key,
            kind=kind,
            title=(title or clean_key)[:120],
            content=(content or "")[:12_000],
            metadata=dict(metadata or {}),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        with self._lock:
            self._items = [it for it in self._items if it.key != clean_key]
            self._items.insert(0, entry)
            self._items = self._items[: self.MAX_ENTRIES]
        return entry

    def get(self, key: str) -> Optional[BlackboardEntry]:
        target = _slug_key(key)
        with self._lock:
            for it in self._items:
                if it.key == target or target in it.key:
                    return it
        return None

    def latest(self, kind: Optional[str] = None) -> Optional[BlackboardEntry]:
        with self._lock:
            for it in self._items:
                if kind is None or it.kind == kind:
                    return it
        return None

    def find_relevant(self, query: str, kinds: Optional[set[str]] = None) -> Optional[BlackboardEntry]:
        words = {w for w in re.findall(r"[a-z0-9]{3,}", (query or "").lower()) if w not in {"make", "create", "from", "that", "this", "the", "with", "into", "document", "report", "excel", "spreadsheet", "ppt", "presentation"}}
        with self._lock:
            candidates = [it for it in self._items if kinds is None or it.kind in kinds]
            if not candidates:
                return None
            if not words:
                return candidates[0]
            best: Optional[BlackboardEntry] = None
            best_score = 0
            for it in candidates:
                hay = f"{it.title} {it.key} {it.content[:400]}".lower()
                score = sum(1 for w in words if w in hay)
                if score > best_score:
                    best_score = score
                    best = it
            return best or (candidates[0] if any(k in (query or "").lower() for k in ("that", "previous", "recent", "research", "pdf")) else None)

    def list_public(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            return [it.to_public() for it in self._items[:limit]]

    def delete(self, key: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if it.key != key]
            return len(self._items) < before

    def clear(self) -> int:
        with self._lock:
            n = len(self._items)
            self._items.clear()
            return n

    def prompt_digest(self, max_entries: int = 5) -> str:
        with self._lock:
            snap = list(self._items[:max_entries])
        if not snap:
            return ""
        lines: list[str] = []
        for it in snap:
            path_hint = f" (path={it.metadata['path']})" if it.metadata.get("path") else ""
            snippet = " ".join(it.content.split())[:260]
            lines.append(f"- [{it.kind}] {it.title!r}{path_hint}: {snippet}")
        return "\n".join(lines)


GLOBAL_BLACKBOARD = BlackboardStore()
