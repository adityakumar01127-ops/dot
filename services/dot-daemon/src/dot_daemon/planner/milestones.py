"""Milestone Checkpointing (`Plan -> Execute -> Verify`) for multi-step goals."""
from __future__ import annotations

from dataclasses import dataclass, field
import re

_CLAUSE_SPLIT_RE = re.compile(
    r"\s+(?:and\s+then|then|after\s+that|aur\s+phir|uske\s+baad|phir|aur\s+usme|aur\s+usmein|and\s+also)\s+|,\s*then\s+",
    re.IGNORECASE,
)
_CONJUNCTION_VERB_RE = re.compile(
    r"\s+(?:and|aur)\s+(?=(?:open|close|quit|click|tap|type|write|send|post|paste|copy|search|play|watch|scroll|select|share|bhej|kholo|likho|chalao)\b)",
    re.IGNORECASE,
)


def decompose_milestones(goal: str) -> list[str]:
    """Split a compound natural-language goal into ordered, verifiable sub-goal checkpoints."""
    cleaned = goal.strip().strip(".!?।")
    if not cleaned:
        return []
    parts = _CLAUSE_SPLIT_RE.split(cleaned)
    refined: list[str] = []
    for p in parts:
        sub = [s.strip(" ,.-") for s in _CONJUNCTION_VERB_RE.split(p) if s.strip(" ,.-")]
        refined.extend(sub)
    # Keep between 1 and 6 meaningful milestones
    out = [m for m in refined if len(m) >= 3][:6]
    return out or [cleaned]


@dataclass
class MilestoneTracker:
    milestones: list[str]
    completed: set[int] = field(default_factory=set)  # 1-based indices

    @classmethod
    def from_goal(cls, goal: str) -> "MilestoneTracker":
        return cls(milestones=decompose_milestones(goal))

    @property
    def is_multi_milestone(self) -> bool:
        return len(self.milestones) >= 2

    def mark_done(self, idx_1based: int) -> None:
        if 1 <= idx_1based <= len(self.milestones):
            # Marking milestone K done implies 1..K are done in sequential workflows
            for i in range(1, idx_1based + 1):
                self.completed.add(i)

    def advance_one(self) -> None:
        for i in range(1, len(self.milestones) + 1):
            if i not in self.completed:
                self.completed.add(i)
                return

    @property
    def unverified_tail(self) -> list[str]:
        """Milestones not yet completed (excluding the final milestone if currently completing it)."""
        return [m for idx, m in enumerate(self.milestones, start=1) if idx not in self.completed]

    def can_finish_now(self, has_accompanying_action: bool = False) -> bool:
        if not self.is_multi_milestone:
            return True
        remaining = len(self.milestones) - len(self.completed)
        # Allow finishing when all milestones are done, or only the final milestone was just executed
        return remaining == 0 or (remaining == 1 and has_accompanying_action)

    def format_checklist(self) -> str:
        if not self.milestones:
            return "(none)"
        lines: list[str] = []
        current_marked = False
        for idx, m in enumerate(self.milestones, start=1):
            if idx in self.completed:
                mark = "[x]"
            elif not current_marked:
                mark = "[->]"
                current_marked = True
            else:
                mark = "[ ]"
            lines.append(f"  {idx}. {mark} {m}")
        return "\n".join(lines)
