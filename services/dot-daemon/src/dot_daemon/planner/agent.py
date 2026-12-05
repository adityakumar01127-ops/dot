"""Autonomous Observe -> Think -> Act -> Verify loop with Smart Modality & Memory."""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
from typing import Optional

from ..audio.earcons import play_earcon
from ..modality import choose_modality
from ..os_control.base import ScreenState, UIElement
from ..os_control.som import compute_screen_diff, crop_zoom_jpeg, did_screen_change
from ..runtime import DotRuntime
from ..safety.tiers import ActionSpec
from ..security.memory import AdminBehaviorStore
from ..security.playbooks import PlaybookStore
from ..trace import log_trace
from .free_providers import free_setup_instructions
from .milestones import MilestoneTracker
from .providers import AllProvidersExhaustedError, PlannerConfigError, PlannerProvider
from .schema import PlannedAction, StepPlan

log = logging.getLogger(__name__)

MAX_STEPS = 8
MAX_COMPOUND_STEPS = 20

_COMPOUND_CUE_RE = re.compile(
    r"\b(and\s+then|after\s+that|copy\s*(?:and\s*)?paste|research.*(?:post|linkedin|email|x\b|ppt|presentation)|"
    r"chatgpt.*linkedin|linkedin.*post|book\s+.*ticket|train\s+ticket|flight\s+ticket|irctc|makemytrip|"
    r"fill\s+.*form|checkout|make\s+.*ppt|create\s+.*ppt|presentation|slides|powerpoint|keynote)\b",
    re.IGNORECASE,
)
_KNOWN_APPS_RE = re.compile(
    r"\b(chatgpt|claude|gemini|linkedin|youtube|safari|chrome|opera|slack|whatsapp|gmail|mail|notes|notion|figma|vscode|terminal|keynote)\b",
    re.IGNORECASE,
)
_ONE_SHOT_COMPLETE_KINDS = frozenset({"media.play", "presentation.create"})
_PIXEL_AT_RE = re.compile(r"@\(\s*(\d+)\s*,\s*(\d+)\s*\)")


def estimate_step_budget(goal: str, base_max: int = MAX_STEPS) -> int:
    """Expand step budget to 18 for compound/multi-app workflows while keeping simple goals tight.

    Respects explicit small test budgets (base_max < MAX_STEPS).
    """
    if base_max < MAX_STEPS:
        return base_max
    g = goal.strip()
    if _COMPOUND_CUE_RE.search(g):
        return max(base_max, MAX_COMPOUND_STEPS)
    mentioned_apps = {m.group(1).lower() for m in _KNOWN_APPS_RE.finditer(g)}
    if len(mentioned_apps) >= 2:
        return max(base_max, MAX_COMPOUND_STEPS)
    return base_max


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

    os_role = ("password" if matched_el.is_password else matched_el.role) if matched_el else None
    label_parts = [p for p in [planned.target_label, matched_el.label if matched_el else None] if p]
    combined_label = " / ".join(dict.fromkeys(label_parts)) or hud_verb

    args: dict = {}
    if planned.require_confirmation:
        args["require_confirmation"] = True
    if matched_el is not None and matched_el.source == "dom" and matched_el.dom_id is not None:
        args["dom_id"] = int(matched_el.dom_id)

    k = planned.kind
    if k == "app.open":
        args["app"] = (planned.app or planned.target_label or "").strip()
    elif k == "url.open":
        args["url"] = (planned.url or "").strip()
    elif k == "web.search":
        args["site"] = (planned.search_site or "youtube").strip()
        args["query"] = (planned.search_query or planned.text or "").strip()
    elif k == "media.play":
        args["site"] = (planned.search_site or "youtube").strip()
        args["query"] = (planned.search_query or planned.text or "").strip()
        args["sort_recent"] = bool(planned.sort_recent)
    elif k == "content.research_draft":
        args["query"] = (planned.search_query or planned.text or "").strip()
        args["platform"] = (planned.target_platform or planned.search_site or "linkedin").strip().lower()
    elif k == "presentation.create":
        args["query"] = (planned.search_query or planned.text or planned.target_label or "").strip()
        if planned.slide_count is not None:
            args["slide_count"] = max(2, min(int(planned.slide_count), 10))
    elif k == "browser.switch_tab":
        args["tab_query"] = (planned.tab_query or planned.search_query or planned.text or planned.target_label or "").strip()
    elif k == "social.compose":
        args["platform"] = (planned.target_platform or planned.search_site or "linkedin").strip().lower()
        if planned.text:
            args["text"] = planned.text
    elif k == "photos.share":
        args["method"] = (planned.share_method or "airdrop").strip()
    elif k == "system.open_settings":
        args["pane"] = (planned.settings_pane or "screen_recording").strip()
    elif k == "browser.dom_click":
        dom_id = matched_el.dom_id if (matched_el and matched_el.dom_id is not None) else planned.element_id
        if dom_id is None:
            if x is None or y is None:
                raise ValueError("browser.dom_click requires element_id or x_norm/y_norm")
            k = "click"
            args["x"], args["y"] = x, y
        else:
            args["dom_id"] = int(dom_id)
            if x is not None and y is not None:
                args["x"], args["y"] = x, y
    elif k == "browser.dom_type":
        dom_id = matched_el.dom_id if (matched_el and matched_el.dom_id is not None) else planned.element_id
        if dom_id is None:
            if x is None or y is None:
                raise ValueError("browser.dom_type requires element_id or x_norm/y_norm")
            k = "type.text"
            args["x"], args["y"] = x, y
        else:
            args["dom_id"] = int(dom_id)
            if x is not None and y is not None:
                args["x"], args["y"] = x, y
        args["clear"] = bool(planned.clear_before_typing)
        args["submit"] = bool(planned.submit_after_typing)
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
    elif k == "file.search":
        args["query"] = (planned.file_query or planned.text or "").strip()
    elif k in {"file.open", "file.reveal"}:
        args["path"] = (planned.file_path or "").strip()
    elif k == "clipboard.write":
        args["text"] = planned.text or ""
    elif k == "system.control":
        args["command"] = (planned.system_command or "").strip()
        if planned.system_value is not None:
            args["value"] = int(planned.system_value)
    elif k == "shell.exec":
        args["command"] = (planned.shell_command or "").strip()

    return ActionSpec(
        kind=k,
        target_label=combined_label[:120],
        target_role=os_role,
        text=planned.text,
        args=args,
    )


def _format_history_detail(detail: str, screen: ScreenState) -> str:
    """Rewrite raw logical pixel `@(x,y)` into normalized `0..1000` coords so VLMs never copy pixel coords into x_norm."""
    sw = max(1, screen.screen_width)
    sh = max(1, screen.screen_height)

    def _repl(m: re.Match[str]) -> str:
        px, py = int(m.group(1)), int(m.group(2))
        nx = max(0, min(1000, int(round(px * 1000.0 / sw))))
        ny = max(0, min(1000, int(round(py * 1000.0 / sh))))
        return f"norm=({nx},{ny})"

    return _PIXEL_AT_RE.sub(_repl, detail or "")[:220]


async def _call_planner(
    planner: PlannerProvider,
    goal: str,
    screen: ScreenState,
    history: list[str],
    conversation_context: list[str],
    admin_profile: str,
    milestones_text: str = "",
) -> StepPlan:
    sig = inspect.signature(planner.plan_step)
    kwargs: dict[str, str] = {}
    if "admin_profile" in sig.parameters:
        kwargs["admin_profile"] = admin_profile
    if "milestones_text" in sig.parameters:
        kwargs["milestones_text"] = milestones_text
    return await planner.plan_step(goal, screen, history, conversation_context, **kwargs)  # type: ignore[call-arg]


_DIFF_VERIFIED_KINDS = frozenset({
    "click",
    "double_click",
    "right_click",
    "type.text",
    "key.press",
    "browser.dom_click",
    "browser.dom_type",
})


class AgentLoop:
    def __init__(
        self,
        rt: DotRuntime,
        planner: PlannerProvider,
        memory: Optional[AdminBehaviorStore] = None,
        playbooks: Optional[PlaybookStore] = None,
        max_steps: int = MAX_STEPS,
        step_settle_s: float = 0.30,
        done_hold_s: float = 0.45,
    ) -> None:
        self.rt = rt
        self.planner = planner
        self.memory = memory
        if playbooks is not None:
            self.playbooks: Optional[PlaybookStore] = playbooks
        elif memory is not None and getattr(memory, "vault", None) is not None:
            self.playbooks = PlaybookStore(memory.vault)
        else:
            self.playbooks = None
        self.max_steps = max_steps
        self.step_settle_s = step_settle_s
        self.done_hold_s = done_hold_s
        self.conversation_context: list[str] = []

    def _earcons_enabled(self) -> bool:
        vault = getattr(self.rt, "_vault", None) or (self.memory.vault if self.memory else None)
        if vault is None:
            return True
        try:
            return bool(vault.load().earcons_enabled)
        except Exception:
            return True

    async def _deliver_response(self, plan: StepPlan, input_source: str) -> str:
        """Deliver final or attention-seeking output via SmartModalityRouter.

        Returns 'interact_open' if the INTERACT card was opened (so caller keeps it
        visible instead of overwriting it with LISTENING/DORMANT!).
        """
        modality = choose_modality(
            input_source=input_source,
            spoken_summary=plan.spoken_summary,
            detail_message=plan.detail_message,
            choices=plan.choices,
            needs_attention=bool(plan.needs_attention) or plan.status == "ask_admin",
        )
        card_body = (plan.detail_message or plan.spoken_summary or plan.hud_verb).strip()
        opened_card = False

        if modality in {"text", "both"}:
            await self.rt.set_state(
                "INTERACT",
                label=(plan.hud_verb or "Dot")[:48],
                message=card_body[:500],
                choices=plan.choices[:4] if plan.choices else None,
                attention=bool(plan.needs_attention) or plan.status == "ask_admin",
            )
            opened_card = True
        else:
            await self.rt.set_state("ACTING", label=(plan.hud_verb or "Done")[:48])

        if modality in {"voice", "both"} and self.rt.tts is not None and plan.spoken_summary:
            await self.rt.tts.speak(plan.spoken_summary)
        elif not opened_card and self.done_hold_s > 0:
            await asyncio.sleep(self.done_hold_s)

        return "interact_open" if opened_card else plan.status

    async def run_goal(self, goal: str, input_source: str = "voice") -> str:
        """Execute an Admin goal across multiple screen observations. Returns outcome."""
        if self.playbooks is not None:
            matched_pb = self.playbooks.match(goal)
            if matched_pb is not None:
                log.info("replaying verified playbook %s for goal %r", matched_pb.get("id"), goal)
                pb_res = await self.playbooks.replay(matched_pb, self.rt)
                if pb_res == "done":
                    play_earcon("done", enabled=self._earcons_enabled())
                    self.conversation_context.append(f"Admin: {goal} -> Done (playbook {matched_pb.get('id')})")
                    self.conversation_context = self.conversation_context[-8:]
                    return await self._deliver_response(
                        StepPlan(
                            thought=f"Replayed verified playbook {matched_pb.get('id')}",
                            status="done",
                            hud_verb="Playbook complete",
                            spoken_summary="Done.",
                        ),
                        input_source,
                    )
                if pb_res in {"denied", "aborted"}:
                    return pb_res

        history: list[str] = []
        executed_specs: list[ActionSpec] = []
        tracker = MilestoneTracker.from_goal(goal)
        milestone_warned = False
        pending_diff_check: Optional[tuple[str, Optional[tuple[int, int]], str]] = None
        consecutive_noop = 0
        last_action_noop = False
        last_action_sig: Optional[tuple[str, str, str]] = None
        repeat_count = 0
        profile_txt = self.memory.prompt_profile_summary() if self.memory else ""
        step_budget = estimate_step_budget(goal, self.max_steps)
        await self.rt.set_state("ACTING", label="Watching screen…")

        for step_idx in range(1, step_budget + 1):
            screen = await asyncio.to_thread(self.rt.router.adapter.observe_screen, True)
            curr_raw = screen.raw_screenshot_jpeg_b64 or screen.screenshot_jpeg_b64

            # Post-action perceptual pixel-diff verification (compares clean un-annotated screenshots)
            if pending_diff_check is not None:
                before_raw, focus_xy, prev_kind = pending_diff_check
                pending_diff_check = None
                if before_raw and curr_raw:
                    g_mae, l_mae = compute_screen_diff(
                        before_raw,
                        curr_raw,
                        focus_xy,
                        (screen.screen_width, screen.screen_height),
                    )
                    changed = did_screen_change(g_mae, l_mae)
                    log_trace(
                        "screen_diff",
                        step=step_idx,
                        prev_kind=prev_kind,
                        global_mae=g_mae,
                        local_mae=l_mae,
                        changed=changed,
                    )
                    if not changed:
                        consecutive_noop += 1
                        last_action_noop = True
                        if consecutive_noop >= 2:
                            log.warning("halting honestly after 2 consecutive no-effect UI actions (%s)", prev_kind)
                            self.conversation_context.append(
                                f"Admin: {goal} -> Stuck ({prev_kind} had no visual effect in {screen.window.app_name})"
                            )
                            self.conversation_context = self.conversation_context[-10:]
                            await self.rt.set_state(
                                "INTERACT",
                                label="Action had no effect",
                                message=f"{prev_kind} produced no visible screen change after retrying with a 2× zoomed view. Please check window focus or complete this step.",
                                choices=["Cancel"],
                                attention=True,
                            )
                            return "interact_open"
                        history.append(
                            f"NO_SCREEN_CHANGE: {prev_kind} produced zero visual change (mae={g_mae}) — DO NOT claim done! "
                            "Inspect the 2x zoomed crosshair crop, pick an [id] element or adjusted 0..1000 x_norm/y_norm, "
                            "or use browser.switch_tab / key.press / keyboard shortcut."
                        )
                        if focus_xy is not None:
                            screen.screenshot_jpeg_b64 = crop_zoom_jpeg(
                                curr_raw,
                                focus_xy[0],
                                focus_xy[1],
                                screen.screen_width,
                                screen.screen_height,
                            )
                    else:
                        consecutive_noop = 0
                        last_action_noop = False

            milestones_txt = tracker.format_checklist() if tracker.is_multi_milestone else ""
            try:
                plan: StepPlan = await _call_planner(
                    self.planner,
                    goal,
                    screen,
                    history,
                    self.conversation_context,
                    profile_txt,
                    milestones_text=milestones_txt,
                )
            except PlannerConfigError as e:
                log.warning("planner not configured: %s", e)
                await self.rt.set_state(
                    "INTERACT",
                    label="Setup Needed",
                    message=str(e),
                    attention=True,
                )
                return "interact_open"
            except asyncio.CancelledError:
                raise
            except AllProvidersExhaustedError:
                log.warning("all cloud and local AI backends exhausted at step %d", step_idx)
                await self.rt.set_state(
                    "INTERACT",
                    label="Free AI Limit",
                    message=free_setup_instructions(),
                    attention=True,
                )
                return "interact_open"
            except Exception as e:
                log.exception("planner step %d failed", step_idx)
                msg = str(e).lower()
                if any(k in msg for k in ("429", "503", "504", "timeout", "disconnected", "quota")):
                    await self.rt.set_state(
                        "INTERACT",
                        label="Free AI Limit",
                        message=free_setup_instructions(),
                        attention=True,
                    )
                    return "interact_open"
                await self.rt.set_state("ACTING", label=f"Agent error: {type(e).__name__}"[:48])
                await asyncio.sleep(2.0)
                return "error"

            log.info(
                "step %d/%d status=%s verb=%r thought=%r action=%s",
                step_idx, step_budget, plan.status, plan.hud_verb, plan.thought, plan.action,
            )
            log_trace(
                "agent_step",
                step=step_idx,
                goal=goal,
                active_app=screen.window.app_name,
                ax_count=len(screen.elements),
                has_screenshot=bool(screen.screenshot_jpeg_b64),
                screenshot_error=screen.screenshot_error,
                status=plan.status,
                verb=plan.hud_verb,
                thought=plan.thought,
                spoken_summary=plan.spoken_summary,
                completed_milestone=plan.completed_milestone,
                action=plan.action.model_dump(exclude_none=True) if plan.action else None,
            )

            if plan.learned_preference and self.memory is not None:
                self.memory.add_note(plan.learned_preference)
            if plan.completed_milestone is not None:
                tracker.mark_done(plan.completed_milestone)

            if plan.status == "done":
                # Anti-lying guard: never accept bare status="done" right after a verified zero-change UI action!
                if plan.action is None and last_action_noop:
                    log.warning("blocked unverified status='done' after NO_SCREEN_CHANGE")
                    await self.rt.set_state(
                        "INTERACT",
                        label="Not Verified",
                        message="The last UI action caused no visible screen change, so Dot will not falsely mark this complete.",
                        choices=["Cancel"],
                        attention=True,
                    )
                    return "interact_open"

                # Milestone checkpoint guard: prevent premature completion when compound sub-goals remain
                one_shot = bool(plan.action is not None and plan.action.kind in _ONE_SHOT_COMPLETE_KINDS)
                if (
                    not one_shot
                    and not tracker.can_finish_now(has_accompanying_action=plan.action is not None)
                    and not milestone_warned
                ):
                    milestone_warned = True
                    if plan.action is not None:
                        try:
                            spec = resolve_planned_action(plan.action, screen, plan.hud_verb)
                            await self.rt.set_state("ACTING", label=(plan.hud_verb or spec.kind)[:48])
                            res = await self.rt.router.execute(spec, keep_acting=True)
                            log_trace("os_action", kind=spec.kind, tier=res.tier, status=res.status, detail=res.detail)
                            history.append(f"[{spec.kind}] -> {res.status} ({_format_history_detail(res.detail or '', screen)})")
                            if res.status in {"denied", "aborted"}:
                                return res.status
                            if res.status == "ok":
                                executed_specs.append(spec)
                                tracker.advance_one()
                        except Exception as e:
                            history.append(f"invalid action ({e}) — retry with valid coordinates/args")
                    pending_tail = "; ".join(tracker.unverified_tail[:3])
                    history.append(
                        f"MILESTONE_INCOMPLETE: remaining checkpoints not yet completed ({pending_tail}) — continue until all milestones are verified."
                    )
                    continue

                # Execute an accompanying single-shot action before declaring done!
                if plan.action is not None:
                    try:
                        spec = resolve_planned_action(plan.action, screen, plan.hud_verb)
                    except Exception as e:
                        log.warning("invalid planned action on done step %s: %s", plan.action, e)
                        history.append(f"invalid action ({e}) — retry with valid coordinates/args")
                        continue
                    await self.rt.set_state("ACTING", label=(plan.hud_verb or spec.kind)[:48])
                    res = await self.rt.router.execute(spec, keep_acting=True)
                    log_trace("os_action", kind=spec.kind, tier=res.tier, status=res.status, detail=res.detail)
                    history.append(f"[{spec.kind}] -> {res.status} ({_format_history_detail(res.detail or '', screen)})")
                    if res.status in {"denied", "aborted"}:
                        log.info("goal stopped because step %d returned %s", step_idx, res.status)
                        return res.status
                    if res.status == "error":
                        continue
                    executed_specs.append(spec)

                if self.playbooks is not None and consecutive_noop == 0 and executed_specs:
                    self.playbooks.record_verified_run(goal, executed_specs)
                play_earcon("done", enabled=self._earcons_enabled())
                summary_note = plan.spoken_summary or plan.detail_message or plan.hud_verb
                self.conversation_context.append(f"Admin: {goal} -> Done ({summary_note[:160]})")
                self.conversation_context = self.conversation_context[-10:]
                return await self._deliver_response(plan, input_source)

            if plan.status == "ask_admin":
                q_note = plan.detail_message or plan.spoken_summary or plan.hud_verb
                self.conversation_context.append(f"Admin: {goal} -> Dot asked: {q_note[:180]}")
                self.conversation_context = self.conversation_context[-10:]
                return await self._deliver_response(plan, input_source)

            if plan.status == "cannot_complete" or plan.action is None:
                self.conversation_context.append(f"Admin: {goal} -> Blocked ({plan.thought[:140]})")
                self.conversation_context = self.conversation_context[-10:]
                return await self._deliver_response(plan, input_source)

            try:
                spec = resolve_planned_action(plan.action, screen, plan.hud_verb)
            except Exception as e:
                log.warning("invalid planned action %s: %s", plan.action, e)
                history.append(f"invalid action ({e}) — retry with valid coordinates/args")
                continue

            await self.rt.set_state("ACTING", label=(plan.hud_verb or spec.kind)[:48])
            res = await self.rt.router.execute(spec, keep_acting=True)
            log_trace("os_action", kind=spec.kind, tier=res.tier, status=res.status, detail=res.detail)
            # Record strictly factual primitive results (never the model's optimistic hud_verb!)
            # so the model must verify completion against the live screenshot instead of trusting past claims.
            verify_note = (
                " — verify visually on live screenshot before claiming done"
                if spec.kind in _DIFF_VERIFIED_KINDS
                else ""
            )
            history.append(f"[{spec.kind}] -> {res.status} ({_format_history_detail(res.detail or '', screen)}){verify_note}")

            if res.status in {"denied", "aborted"}:
                log.info("goal stopped because step %d returned %s", step_idx, res.status)
                return res.status

            if res.status == "ok":
                executed_specs.append(spec)
                if spec.kind != "wait" and plan.completed_milestone is None and tracker.is_multi_milestone:
                    tracker.advance_one()
                if spec.kind in _DIFF_VERIFIED_KINDS and curr_raw:
                    fx_fy: Optional[tuple[int, int]] = (
                        (int(spec.args["x"]), int(spec.args["y"]))
                        if "x" in spec.args and "y" in spec.args
                        else None
                    )
                    pending_diff_check = (curr_raw, fx_fy, spec.kind)
                else:
                    last_action_noop = False

            # Bucket click coordinates to a 24px grid so jittery retries (e.g. @(357,787) vs @(353,784)) still break loops
            if spec.kind in {"click", "double_click", "right_click"} and "x" in spec.args and "y" in spec.args:
                norm_args = f"grid=({int(spec.args['x']) // 24},{int(spec.args['y']) // 24})"
                sig = (spec.kind, norm_args, "")
            else:
                sig = (spec.kind, str(sorted(spec.args.items())), (res.detail or "")[:120])
            if sig == last_action_sig:
                repeat_count += 1
                if repeat_count >= 2:
                    log.warning("breaking repeat loop on %s after %d identical executions", spec.kind, repeat_count + 1)
                    await self.rt.set_state(
                        "INTERACT",
                        label="Action repeated",
                        message=f"Repeated {spec.kind} ({res.detail or 'no change'}) without progress. Please clarify or enable Screen Recording.",
                        choices=["Open Screen Settings", "Cancel"],
                        attention=True,
                    )
                    return "interact_open"
                history.append(f"WARNING: {spec.kind} repeated with identical result ({res.detail}); try a different action or finish.")
            else:
                last_action_sig = sig
                repeat_count = 0

            await self.rt.set_state("ACTING", label="Watching screen…")
            if self.step_settle_s > 0:
                await asyncio.sleep(self.step_settle_s)

        self.conversation_context.append(f"Admin: {goal} -> Reached max steps ({step_budget}) on {screen.window.app_name}")
        self.conversation_context = self.conversation_context[-10:]
        return "max_steps"
