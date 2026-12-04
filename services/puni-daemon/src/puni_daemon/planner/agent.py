"""Autonomous Observe -> Think -> Act -> Verify loop.

Every planned action is resolved against the real OS Accessibility Tree (so the
LLM cannot spoof element roles/labels) and routed through PermissionRouter +
Tier2Gate. Barge-in or kill-switch cancels the running task immediately.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from ..os_control.base import ScreenState, UIElement
from ..runtime import PuniRuntime
from ..safety.tiers import ActionSpec
from .providers import PlannerConfigError, PlannerProvider
from .schema import PlannedAction, StepPlan

log = logging.getLogger(__name__)

MAX_STEPS = 8


def resolve_planned_action(planned: PlannedAction, screen: ScreenState, hud_verb: str) -> ActionSpec:
    """Convert a VLM PlannedAction into a deterministic ActionSpec.

    CRITICAL SECURITY INVARIANT: Whenever `element_id` or `(x_norm, y_norm)` lands
    on/near an OS Accessibility element, we attach the OS-reported `role` and
    `label` onto `ActionSpec` so `safety.tiers.classify` evaluates ground truth
    rather than trusting the model's label alone.
    """
    matched_el: Optional[UIElement] = None
    x: Optional[int] = None
    y: Optional[int] = None

    if planned.element_id is not None:
        matched_el = screen.element_by_id(planned.element_id)
        if matched_el is not None:
            x, y = matched_el.x, matched_el.y

    if x is None and planned.x_norm is not None and planned.y_norm is not None:
        x = int(round((planned.x_norm / 1000.0) * screen.screen_width))
        y = int(round((planned.y_norm / 1000.0) * screen.screen_height))
        x = max(0, min(screen.screen_width - 1, x))
        y = max(0, min(screen.screen_height - 1, y))
        if matched_el is None:
            matched_el = screen.nearest_element(x, y, radius_px=44)

    os_role = matched_el.role if matched_el else None
    label_parts = [p for p in [planned.target_label, matched_el.label if matched_el else None] if p]
    combined_label = " / ".join(dict.fromkeys(label_parts)) or hud_verb

    args: dict = {}
    if planned.require_confirmation:
        args["require_confirmation"] = True

    k = planned.kind
    if k == "app.open":
        args["app"] = (planned.app or planned.target_label or "").strip()
    elif k == "url.open":
        args["url"] = (planned.url or "").strip()
    elif k in {"click", "double_click", "right_click"}:
        if x is None or y is None:
            raise ValueError(f"{k} requires element_id or x_norm/y_norm")
        args["x"], args["y"] = x, y
    elif k == "type.text":
        if x is not None and y is not None:
            args["x"], args["y"] = x, y
        args["clear"] = bool(planned.clear_before_typing)
        args["submit"] = bool(planned.submit_after_typing)
    elif k == "key.press":
        args["key"] = (planned.key or "return").strip()
        if planned.modifiers:
            args["modifiers"] = list(planned.modifiers)
    elif k == "scroll":
        args["dy"] = int(planned.scroll_dy if planned.scroll_dy is not None else -6)
        if x is not None and y is not None:
            args["x"], args["y"] = x, y
    elif k == "wait":
        args["seconds"] = float(planned.wait_seconds if planned.wait_seconds is not None else 1.2)

    return ActionSpec(
        kind=k,
        target_label=combined_label[:120],
        target_role=os_role,
        text=planned.text,
        args=args,
    )


class AgentLoop:
    def __init__(self, rt: PuniRuntime, planner: PlannerProvider, max_steps: int = MAX_STEPS,
                 step_settle_s: float = 0.55, done_hold_s: float = 0.7) -> None:
        self.rt = rt
        self.planner = planner
        self.max_steps = max_steps
        self.step_settle_s = step_settle_s
        self.done_hold_s = done_hold_s
        self.conversation_context: list[str] = []

    async def run_goal(self, goal: str) -> str:
        """Execute a user goal across multiple screen observations. Returns final status."""
        history: list[str] = []
        await self.rt.set_state("ACTING", label="Watching screen…")

        for step_idx in range(1, self.max_steps + 1):
            screen = await asyncio.to_thread(self.rt.router.adapter.observe_screen, True)
            try:
                plan: StepPlan = await self.planner.plan_step(
                    goal=goal,
                    screen=screen,
                    history=history,
                    conversation_context=self.conversation_context,
                )
            except PlannerConfigError as e:
                log.warning("planner not configured: %s", e)
                await self.rt.set_state("ACTING", label=e.hud_label)
                await asyncio.sleep(3.0)
                return "config_error"
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("planner step %d failed", step_idx)
                await self.rt.set_state("ACTING", label=f"Agent error: {type(e).__name__}"[:48])
                await asyncio.sleep(2.0)
                return "error"

            log.info(
                "step %d/%d status=%s verb=%r thought=%r action=%s",
                step_idx, self.max_steps, plan.status, plan.hud_verb, plan.thought, plan.action,
            )

            if plan.status == "done":
                self.conversation_context.append(f"User: {goal} -> Done ({plan.spoken_summary or plan.hud_verb})")
                self.conversation_context = self.conversation_context[-8:]
                await self.rt.set_state("ACTING", label=(plan.hud_verb or "Done")[:48])
                if self.rt.tts is not None and plan.spoken_summary:
                    await self.rt.tts.speak(plan.spoken_summary)
                elif self.done_hold_s > 0:
                    await asyncio.sleep(self.done_hold_s)
                return "done"

            if plan.status == "cannot_complete" or plan.action is None:
                msg = (plan.hud_verb or "Cannot complete")[:48]
                self.conversation_context.append(f"User: {goal} -> Blocked ({plan.thought[:80]})")
                await self.rt.set_state("ACTING", label=msg)
                await asyncio.sleep(1.6)
                return "cannot_complete"

            try:
                spec = resolve_planned_action(plan.action, screen, plan.hud_verb)
            except Exception as e:
                log.warning("invalid planned action %s: %s", plan.action, e)
                history.append(f"invalid action ({e}) — retry with valid coordinates/args")
                continue

            # Show the planner's human-readable verb on the HUD pill before executing
            await self.rt.set_state("ACTING", label=(plan.hud_verb or spec.kind)[:48])
            res = await self.rt.router.execute(spec, keep_acting=True)
            history.append(f"{plan.hud_verb} [{spec.kind}] -> {res.status} ({res.detail or ''})")

            if res.status in {"denied", "aborted"}:
                log.info("goal stopped because step %d returned %s", step_idx, res.status)
                return res.status

            await self.rt.set_state("ACTING", label="Watching screen…")
            if self.step_settle_s > 0:
                await asyncio.sleep(self.step_settle_s)

        self.conversation_context.append(f"User: {goal} -> Reached max steps ({self.max_steps})")
        return "max_steps"
