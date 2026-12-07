"""Self-Learning Encrypted Procedural Playbooks stored inside `~/.dot/vault.enc`.

Learns clean multi-step workflows automatically and replays them in ~1.5s while
strictly preserving deterministic Tier 0/1/2 safety checks (`CONFIRM` on Tier 2).
"""
from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
import secrets
from typing import Any, Optional

from ..runtime import DotRuntime
from ..safety.tiers import ActionSpec
from ..trace import log_trace
from .vault import AdminVault

log = logging.getLogger(__name__)

# Primitives safe to replay deterministically without ephemeral pixel coordinates
REPLAYABLE_KINDS = frozenset({
    "app.open",
    "url.open",
    "web.search",
    "web.deep_research",
    "web.extract_page",
    "media.play",
    "content.research_draft",
    "social.compose",
    "presentation.create",
    "document.create_docx",
    "spreadsheet.create_xlsx",
    "pdf.extract_text",
    "calendar.create_event",
    "reminder.create",
    "notes.create",
    "contacts.search",
    "shortcuts.run",
    "browser.play_first",
    "browser.switch_tab",
    "photos.select_first",
    "photos.share",
    "key.press",
    "type.text",
    "wait",
    "system.control",
    "file.search",
    "file.open",
    "file.reveal",
    "clipboard.write",
})


def normalize_goal_key(goal: str) -> str:
    cleaned = re.sub(r"[^\w\s\u0900-\u097F]", " ", goal.lower())
    cleaned = re.sub(r"\b(please|hey\s+dot|right\s+now|for\s+me|can\s+you|could\s+you)\b", " ", cleaned)
    return " ".join(cleaned.split())[:160]


def is_step_replayable(spec: ActionSpec) -> bool:
    if spec.kind not in REPLAYABLE_KINDS:
        return False
    # Avoid replaying coordinate-dependent type.text that relies on ephemeral screen position
    if spec.kind == "type.text" and ("x" in spec.args or "y" in spec.args):
        return False
    return True


_GENERIC_VERBS = frozenset({
    "open", "launch", "start", "run", "go", "to", "in", "on", "the", "a", "an",
    "and", "then", "with", "using", "app", "website", "page", "tab", "browser",
})


def _significant_tokens(key: str) -> tuple[set[str], set[str]]:
    all_toks = {w for w in key.split() if len(w) >= 2}
    entities = {w for w in all_toks if w not in _GENERIC_VERBS}
    return all_toks, entities


class PlaybookStore:
    MAX_PLAYBOOKS = 40

    def __init__(self, vault: AdminVault) -> None:
        self.vault = vault

    def list_public(self) -> list[dict[str, Any]]:
        d = self.vault.load()
        return [
            {
                "id": str(pb.get("id", "")),
                "goal": str(pb.get("goal", "")),
                "step_count": len(pb.get("steps") or []),
                "steps_summary": [f"{s.get('kind')} ({s.get('target_label') or ''})".strip() for s in (pb.get("steps") or [])],
                "runs": int(pb.get("runs", 1)),
                "updated_at": pb.get("updated_at"),
            }
            for pb in d.playbooks
        ]

    def delete(self, playbook_id: str) -> bool:
        d = self.vault.load()
        before = len(d.playbooks)
        d.playbooks = [p for p in d.playbooks if p.get("id") != playbook_id]
        if len(d.playbooks) == before:
            return False
        self.vault.save(d)
        return True

    def match(self, goal: str) -> Optional[dict[str, Any]]:
        key = normalize_goal_key(goal)
        if len(key) < 4:
            return None
        playbooks = self.vault.load().playbooks
        for pb in playbooks:
            if pb.get("trigger_key") == key and pb.get("steps"):
                return pb

        # Tentacle 4: Entity-preserving fuzzy token match (never confuses "open Opera" with "open Safari")
        g_all, g_ent = _significant_tokens(key)
        if not g_ent:
            return None
        best_pb: Optional[dict[str, Any]] = None
        best_score = 0.0
        for pb in playbooks:
            t_key = str(pb.get("trigger_key") or "")
            if not t_key or not pb.get("steps"):
                continue
            p_all, p_ent = _significant_tokens(t_key)
            if not p_ent or g_ent != p_ent:
                continue
            jacc = len(g_all & p_all) / max(1, len(g_all | p_all))
            min_jacc = 0.35 if len(g_ent) >= 2 else 0.55
            if jacc >= min_jacc and jacc > best_score:
                best_score = jacc
                best_pb = pb
        return best_pb

    def record_verified_run(self, goal: str, specs: list[ActionSpec]) -> Optional[dict[str, Any]]:
        """Save a multi-step (>=2) clean run when every step is deterministically replayable."""
        if len(specs) < 2 or not all(is_step_replayable(s) for s in specs):
            return None
        key = normalize_goal_key(goal)
        if len(key) < 4:
            return None

        serialized = [
            {
                "kind": s.kind,
                "target_label": s.target_label,
                "target_role": s.target_role,
                "text": s.text,
                "args": dict(s.args),
            }
            for s in specs
        ]
        d = self.vault.load()
        now = datetime.now(timezone.utc).isoformat()
        for existing in d.playbooks:
            if existing.get("trigger_key") == key:
                existing["steps"] = serialized
                existing["runs"] = int(existing.get("runs", 1)) + 1
                existing["updated_at"] = now
                self.vault.save(d)
                return existing

        entry = {
            "id": f"pb-{secrets.token_hex(4)}",
            "trigger_key": key,
            "goal": goal.strip()[:140],
            "steps": serialized,
            "runs": 1,
            "updated_at": now,
        }
        d.playbooks.insert(0, entry)
        d.playbooks = d.playbooks[: self.MAX_PLAYBOOKS]
        self.vault.save(d)
        log.info("learned new procedural playbook %s (%d steps) for %r", entry["id"], len(serialized), goal)
        return entry

    async def replay(self, pb: dict[str, Any], rt: DotRuntime) -> str:
        """Replay a learned playbook through PermissionRouter (Tier 2 still gates CONFIRM!)."""
        steps = pb.get("steps") or []
        for idx, raw in enumerate(steps, start=1):
            spec = ActionSpec(
                kind=str(raw["kind"]),
                target_label=raw.get("target_label"),
                target_role=raw.get("target_role"),
                text=raw.get("text"),
                args=dict(raw.get("args") or {}),
            )
            await rt.set_state("ACTING", label=f"Playbook {idx}/{len(steps)}: {(spec.target_label or spec.kind)[:28]}")
            res = await rt.router.execute(spec, keep_acting=True)
            log_trace("playbook_step", playbook_id=pb.get("id"), step=idx, kind=spec.kind, tier=res.tier, status=res.status)
            if res.status in {"denied", "aborted"}:
                return res.status
            if res.status == "error":
                log.warning("playbook %s step %d errored (%s); falling back to live planner", pb.get("id"), idx, res.detail)
                return "fallback"

        # Increment run counter
        d = self.vault.load()
        for item in d.playbooks:
            if item.get("id") == pb.get("id"):
                item["runs"] = int(item.get("runs", 1)) + 1
                item["updated_at"] = datetime.now(timezone.utc).isoformat()
                break
        self.vault.save(d)
        return "done"
