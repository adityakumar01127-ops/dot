"""Concurrent Task Scheduler with Parallel Headless Workers + FIFO GUI Lock Arbitration.

Policy (approved in v0.4.0 design):
- Headless tasks (deep web research, .pptx/.docx/.xlsx creation, PDF reading,
  Calendar/Reminders/Notes/Contacts bridges, YouTube direct playback) run
  IMMEDIATELY IN PARALLEL (up to `max_parallel_headless=4`) without touching
  the OS mouse/keyboard or cancelling running tasks!
- Pointer/screen-dependent GUI tasks serialize cleanly in FIFO order on `gui_lock`
  so two foreground tasks never fight over cursor focus.
- Global Kill-Switch (`Cmd/Ctrl+Shift+Esc` or voice `"stop"`) cancels all active
  and queued tasks immediately; individual tasks can also be cancelled by ID.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import re
import secrets
from typing import Any, Awaitable, Callable, Literal, Optional

from .trace import log_trace

log = logging.getLogger(__name__)

ExecutionMode = Literal["headless", "gui"]
TaskStatus = Literal["queued", "running", "done", "failed", "cancelled"]

_GUI_REQUIRED_RE = re.compile(
    r"\b(click|double\s*click|right\s*click|tap|scroll|type\s+in|paste\s+into|whatsapp|linkedin|irctc|"
    r"confirmtkt|ixigo|makemytrip|bookmyshow|swiggy|zomato|amazon|flipkart|myntra|uber|ola|rapido|"
    r"book\s+.*(?:ticket|flight|movie|cab)|order\s+.*(?:food|clothes)|checkout|buy\s+|login|sign\s+in|"
    r"switch\s+.*tab|go\s+to\s+.*tab|airdrop|select\s+.*photo|iphone\s+mirroring|close\s+.*(?:app|window|safari|chrome|opera)|quit\s+)\b",
    re.IGNORECASE,
)

_HEADLESS_CAPABLE_RE = re.compile(
    r"\b(research|deep\s+research|investigate|analyze\s+.*pdf|extract\s+.*pdf|read\s+.*pdf|summarize\s+.*pdf|"
    r"make\s+.*(?:ppt|powerpoint|presentation|slides|word|docx|doc|report|excel|xlsx|spreadsheet|sheet)|"
    r"create\s+.*(?:ppt|powerpoint|presentation|slides|word|docx|doc|report|excel|xlsx|spreadsheet|sheet|"
    r"event|calendar|meeting|reminder|note)|"
    r"generate\s+.*(?:ppt|presentation|docx|report|xlsx|spreadsheet)|"
    r"(?:read|check|summarize|triage|scan)\s+.*(?:inbox|unread|emails?|mails?|gmail)|"
    r"(?:every\s+\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours))|"
    r"(?:watchdog|alert\s+me\s+(?:if|when)|list\s+watchdogs|stop\s+watchdog|save\s+my\s+.{1,30}\s+(?:to|in)\s+vault)|"
    r"schedule\s+.*(?:meeting|call|event)|remind\s+me|add\s+reminder|save\s+.*note|"
    r"find\s+.*(?:contact|email|phone\s+number)|search\s+contacts|watch\s+.*video|play\s+.*(?:video|song|music))\b",
    re.IGNORECASE,
)


_WATCHDOG_SCHEDULE_RE = re.compile(
    r"\b(?:every\s+\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)|"
    r"watchdog|alert\s+me\s+(?:if|when)|list\s+watchdogs|stop\s+watchdog|delete\s+watchdog|remove\s+watchdog)\b",
    re.IGNORECASE,
)


def classify_goal_execution_mode(goal: str) -> ExecutionMode:
    """Classify whether `goal` can run headless in parallel or requires foreground GUI pointer lock."""
    g = (goal or "").strip()
    if not g:
        return "gui"
    if _WATCHDOG_SCHEDULE_RE.search(g):
        return "headless"
    if _GUI_REQUIRED_RE.search(g):
        return "gui"
    if _HEADLESS_CAPABLE_RE.search(g):
        return "headless"
    return "gui"


@dataclass
class TaskRecord:
    id: str
    goal: str
    mode: ExecutionMode
    input_source: str = "voice"
    status: TaskStatus = "queued"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    outcome: Optional[str] = None
    detail: Optional[str] = None
    _task: Optional[asyncio.Task[Any]] = field(default=None, repr=False)

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "goal": self.goal,
            "mode": self.mode,
            "input_source": self.input_source,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "outcome": self.outcome,
            "detail": self.detail,
        }


GoalRunner = Callable[[str, str, TaskRecord], Awaitable[str]]


class TaskScheduler:
    MAX_HISTORY = 40

    def __init__(
        self,
        runner: GoalRunner,
        *,
        max_parallel_headless: int = 4,
        on_all_idle: Optional[Callable[[str, str], Awaitable[None]]] = None,
    ) -> None:
        self._runner = runner
        self._headless_sem = asyncio.Semaphore(max(1, max_parallel_headless))
        self._gui_lock = asyncio.Lock()
        self._on_all_idle = on_all_idle
        self._records: list[TaskRecord] = []

    @property
    def active_count(self) -> int:
        return sum(1 for r in self._records if r.status in {"queued", "running"})

    @property
    def gui_busy(self) -> bool:
        return self._gui_lock.locked()

    def list_public(self, limit: int = 25) -> list[dict[str, Any]]:
        return [r.to_public() for r in self._records[:limit]]

    def get(self, task_id: str) -> Optional[TaskRecord]:
        for r in self._records:
            if r.id == task_id:
                return r
        return None

    def submit(
        self,
        goal: str,
        *,
        input_source: str = "voice",
        mode_override: Optional[ExecutionMode] = None,
    ) -> TaskRecord:
        mode = mode_override or classify_goal_execution_mode(goal)
        rec = TaskRecord(
            id=f"tsk-{secrets.token_hex(4)}",
            goal=goal.strip()[:280],
            mode=mode,
            input_source=input_source,
            status="queued",
        )
        self._records.insert(0, rec)
        self._records = self._records[: self.MAX_HISTORY]
        log_trace("task_submitted", task_id=rec.id, mode=rec.mode, goal=rec.goal, active=self.active_count)

        t = asyncio.create_task(self._execute_record(rec), name=f"dot-task-{rec.id}")
        rec._task = t
        return rec

    async def _execute_record(self, rec: TaskRecord) -> str:
        try:
            if rec.mode == "headless":
                async with self._headless_sem:
                    return await self._run_body(rec)
            else:
                async with self._gui_lock:
                    return await self._run_body(rec)
        except asyncio.CancelledError:
            rec.status = "cancelled"
            rec.outcome = "cancelled"
            rec.finished_at = datetime.now(timezone.utc).isoformat()
            log_trace("task_cancelled", task_id=rec.id, mode=rec.mode)
            raise
        except Exception as e:
            log.exception("scheduled task %s failed", rec.id)
            rec.status = "failed"
            rec.outcome = "error"
            rec.detail = f"{type(e).__name__}: {e}"[:220]
            rec.finished_at = datetime.now(timezone.utc).isoformat()
            return "error"
        finally:
            if self.active_count == 0 and self._on_all_idle is not None and rec.status != "cancelled":
                try:
                    await self._on_all_idle(rec.outcome or "done", rec.input_source)
                except Exception:
                    pass

    async def _run_body(self, rec: TaskRecord) -> str:
        rec.status = "running"
        rec.started_at = datetime.now(timezone.utc).isoformat()
        log_trace("task_started", task_id=rec.id, mode=rec.mode, goal=rec.goal)
        outcome = await self._runner(rec.goal, rec.input_source, rec)
        rec.outcome = outcome
        rec.status = "failed" if outcome == "error" else ("cancelled" if outcome == "aborted" else "done")
        rec.finished_at = datetime.now(timezone.utc).isoformat()
        log_trace("task_finished", task_id=rec.id, mode=rec.mode, status=rec.status, outcome=outcome)
        return outcome

    def cancel(self, task_id: str) -> bool:
        rec = self.get(task_id)
        if rec is None or rec.status not in {"queued", "running"}:
            return False
        rec.status = "cancelled"
        rec.outcome = "cancelled"
        rec.finished_at = datetime.now(timezone.utc).isoformat()
        if rec._task is not None and not rec._task.done():
            rec._task.cancel()
        return True

    def cancel_all(self, reason: str = "interrupt") -> int:
        cancelled = 0
        for rec in list(self._records):
            if rec.status in {"queued", "running"}:
                rec.status = "cancelled"
                rec.outcome = f"cancelled:{reason}"
                rec.finished_at = datetime.now(timezone.utc).isoformat()
                if rec._task is not None and not rec._task.done():
                    rec._task.cancel()
                cancelled += 1
        return cancelled
