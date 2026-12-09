"""Autonomous Observe -> Think -> Act -> Verify loop with Smart Modality & Memory."""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
from typing import Optional

from ..audio.earcons import play_earcon
from ..blackboard import GLOBAL_BLACKBOARD, BlackboardStore
from ..brain import (
    BrainCortex,
    PostMortemCritic,
    PreFlightStrategist,
    RecalledWisdom,
    ReflectionEngine,
    SemanticVerifier,
    StepRecord,
    get_global_brain,
)
from ..modality import choose_modality
from ..os_control.base import ScreenState, UIElement
from ..os_control.som import compute_screen_diff, did_screen_change
from ..runtime import DotRuntime
from ..safety.tiers import ActionSpec
from ..security.memory import AdminBehaviorStore
from ..security.playbooks import PlaybookStore
from ..trace import log_trace
from .free_providers import free_setup_instructions
from .milestones import MilestoneTracker
from .providers import AllProvidersExhaustedError, PlannerConfigError, PlannerProvider, prefers_text_fast_lane
from .schema import PlannedAction, StepPlan

log = logging.getLogger(__name__)

MAX_STEPS = 8
MAX_COMPOUND_STEPS = 24

_COMPOUND_CUE_RE = re.compile(
    r"\b(and\s+then|after\s+that|copy\s*(?:and\s*)?paste|research.*(?:post|linkedin|email|x\b|ppt|presentation)|"
    r"chatgpt.*linkedin|linkedin.*post|book(?:ing)?\b|reserve|reservation|train\b|flight\b|hotel\b|bus\s+ticket|"
    r"movie\b|cinema\b|bookmyshow|cab\b|taxi\b|uber\b|ola\b|rapido\b|"
    r"ticket|travel\b|from\s+[a-z]{2,}(?:\s+[a-z]{2,})?\s+to\s+[a-z]{2,}|irctc|confirmtkt|ixigo|makemytrip|redbus|cleartrip|"
    r"swiggy|zomato|amazon|flipkart|myntra|clothes|food|compare\s+price|"
    r"fill\s+.*form|checkout|buy\s+|purchase|order\s+|apply\s+for|register\s+for|"
    r"make\s+.*ppt|create\s+.*ppt|presentation|slides|powerpoint|keynote)\b",
    re.IGNORECASE,
)
_RESUME_CUE_RE = re.compile(
    r"^(?:continue(?:\s+\w+){0,3}|resume(?:\s+\w+){0,2}|go\s+ahead|proceed|done(?:\s*,?\s*continue)?|"
    r"i\s+(?:have\s+)?(?:logged|signed)\s+in.*|retry(?:\s+page|\s+irctc)?|pr[ei]vious\s+task.*|finish\s+(?:it|the\s+task).*)$",
    re.IGNORECASE,
)
_FRESH_COMMAND_START_RE = re.compile(
    r"^(?:hey\s+dot\s*,?\s*)?(?:open|launch|start|quit|close|kill|play|watch|listen|volume|mute|unmute|"
    r"create|make|generate|write|build|research|search\s+youtube|schedule|remind|delete|remove)\b",
    re.IGNORECASE,
)
_KNOWN_APPS_RE = re.compile(
    r"\b(chatgpt|claude|gemini|linkedin|youtube|safari|chrome|opera|slack|whatsapp|gmail|mail|notes|notion|figma|vscode|terminal|keynote)\b",
    re.IGNORECASE,
)
_ONE_SHOT_COMPLETE_KINDS = frozenset({
    "media.play",
    "presentation.create",
    "document.create_docx",
    "spreadsheet.create_xlsx",
    "mail.triage",
    "watchdog.create",
    "watchdog.list",
    "watchdog.delete",
    "vault.save_fact",
    "calendar.create_event",
    "reminder.create",
    "notes.create",
    "shortcuts.run",
})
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


def merge_workflow_goal(pending_goal: Optional[str], incoming_goal: str) -> str:
    """Merge Admin follow-up slot answers or 'Continue Booking' resume cues into an active paused workflow."""
    inc = incoming_goal.strip()
    if not pending_goal or not inc:
        return inc
    if _RESUME_CUE_RE.match(inc):
        if inc.lower() in {"continue", "continue work", "continue booking", "resume", "go ahead", "proceed"}:
            return pending_goal
        return f"{pending_goal[:180]} | Admin update: {inc}"
    words = inc.split()
    if len(words) <= 14 and not _FRESH_COMMAND_START_RE.match(inc):
        return f"{pending_goal[:180]} | Admin details: {inc}"
    return inc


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
    elif k == "app.quit":
        args["app"] = (planned.app or planned.target_label or "").strip()
    elif k == "url.open":
        args["url"] = (planned.url or "").strip()
        if planned.app and planned.app.strip():
            args["app"] = planned.app.strip()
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
    elif k == "document.create_docx":
        args["query"] = (planned.search_query or planned.text or planned.target_label or "").strip()
    elif k == "spreadsheet.create_xlsx":
        args["query"] = (planned.search_query or planned.text or planned.target_label or "").strip()
    elif k == "pdf.extract_text":
        args["path"] = (planned.file_path or "").strip()
        args["query"] = (planned.file_query or planned.search_query or planned.text or planned.target_label or "").strip()
    elif k == "mail.triage":
        args["platform"] = (planned.target_platform or "auto").strip().lower()
        args["query"] = (planned.search_query or planned.text or "").strip()
        args["draft_replies"] = True if planned.draft_replies is None else bool(planned.draft_replies)
        if planned.clear_before_typing:
            args["save_drafts"] = True
    elif k == "watchdog.create":
        args["goal"] = (planned.search_query or planned.text or planned.target_label or "").strip()
        if planned.interval_minutes is not None:
            args["interval_minutes"] = max(1, int(planned.interval_minutes))
    elif k == "watchdog.list":
        pass
    elif k == "watchdog.delete":
        args["id"] = (planned.target_label or planned.search_query or planned.text or "").strip()
    elif k == "vault.save_fact":
        args["fact_key"] = (planned.fact_key or planned.target_label or "").strip()
        args["text"] = (planned.text or "").strip()
    elif k == "vault.autofill":
        args["overwrite"] = bool(planned.clear_before_typing)
        if any(
            re.search(r"\b(pan|passport|aadhaar|aadhar|ssn|tax|bank)\b", e.label or "", re.IGNORECASE)
            for e in screen.elements
            if e.role in {"AXTextField", "AXTextArea", "AXComboBox", "DOMInput"}
        ):
            args["contains_sensitive"] = True
    elif k == "web.deep_research":
        args["query"] = (planned.search_query or planned.text or planned.target_label or "").strip()
    elif k == "web.extract_page":
        args["url"] = (planned.url or planned.text or "").strip()
    elif k == "calendar.create_event":
        args["title"] = (planned.target_label or planned.search_query or planned.text or "").strip()
        if planned.event_start_iso:
            args["start_iso"] = planned.event_start_iso.strip()
        if planned.duration_minutes is not None:
            args["duration_minutes"] = int(planned.duration_minutes)
        if planned.text and planned.target_label:
            args["notes"] = planned.text
    elif k == "reminder.create":
        args["title"] = (planned.target_label or planned.search_query or planned.text or "").strip()
        if planned.text and planned.target_label:
            args["notes"] = planned.text
    elif k == "notes.create":
        args["title"] = (planned.target_label or planned.search_query or "Dot Note").strip()
        if planned.text:
            args["body"] = planned.text
    elif k == "contacts.search":
        args["query"] = (planned.search_query or planned.text or planned.target_label or "").strip()
    elif k == "shortcuts.run":
        args["name"] = (planned.shortcut_name or planned.app or planned.target_label or planned.search_query or "").strip()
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
    elif k == "browser.select_autocomplete":
        dom_id = matched_el.dom_id if (matched_el and matched_el.dom_id is not None) else None
        if dom_id is not None:
            args["dom_id"] = int(dom_id)
        if x is not None and y is not None:
            args["x"], args["y"] = x, y
        if dom_id is None and (x is None or y is None):
            raise ValueError("browser.select_autocomplete requires element_id or x_norm/y_norm")
        args["select_option"] = (planned.select_option or planned.target_label or planned.text or "").strip()
    elif k in {"click", "double_click", "right_click"}:
        if x is None or y is None:
            raise ValueError(f"{k} requires element_id or x_norm/y_norm")
        args["x"], args["y"] = x, y
    elif k == "type.text":
        if x is not None and y is not None:
            args["x"], args["y"] = x, y
        args["clear"] = bool(planned.clear_before_typing)
        args["submit"] = bool(planned.submit_after_typing)
    elif k == "browser.select_autocomplete":
        dom_id = matched_el.dom_id if (matched_el and matched_el.dom_id is not None) else None
        if dom_id is not None:
            args["dom_id"] = int(dom_id)
        if x is not None and y is not None:
            args["x"], args["y"] = x, y
        if dom_id is None and (x is None or y is None):
            raise ValueError("browser.select_autocomplete requires element_id or x_norm/y_norm")
        args["select_option"] = (planned.select_option or planned.target_label or planned.text or "").strip()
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
    elif k == "file.read":
        args["path"] = (planned.file_path or planned.file_query or planned.text or "").strip()
    elif k == "file.write":
        args["path"] = (planned.file_path or "").strip()
        args["text"] = planned.text or ""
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
    blackboard_text: str = "",
    brain_text: str = "",
    strategy_text: str = "",
) -> StepPlan:
    sig = inspect.signature(planner.plan_step)
    kwargs: dict[str, str] = {}
    if "admin_profile" in sig.parameters:
        kwargs["admin_profile"] = admin_profile
    if "milestones_text" in sig.parameters:
        kwargs["milestones_text"] = milestones_text
    if "blackboard_text" in sig.parameters:
        kwargs["blackboard_text"] = blackboard_text
    if "brain_text" in sig.parameters:
        kwargs["brain_text"] = brain_text
    if "strategy_text" in sig.parameters:
        kwargs["strategy_text"] = strategy_text
    return await planner.plan_step(goal, screen, history, conversation_context, **kwargs)  # type: ignore[call-arg]


_DIFF_VERIFIED_KINDS = frozenset({
    "click",
    "double_click",
    "right_click",
    "type.text",
    "key.press",
    "browser.dom_click",
    "browser.dom_type",
    "browser.select_autocomplete",
})


class AgentLoop:
    def __init__(
        self,
        rt: DotRuntime,
        planner: PlannerProvider,
        memory: Optional[AdminBehaviorStore] = None,
        playbooks: Optional[PlaybookStore] = None,
        blackboard: Optional[BlackboardStore] = None,
        brain: Optional[BrainCortex] = None,
        strategist: Optional[PreFlightStrategist] = None,
        verifier: Optional[SemanticVerifier] = None,
        critic: Optional[PostMortemCritic] = None,
        headless: bool = False,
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
        self.blackboard: BlackboardStore = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
        self.brain: BrainCortex = brain if brain is not None else get_global_brain()
        self.reflector: ReflectionEngine = ReflectionEngine(self.brain)
        self.strategist: PreFlightStrategist = strategist if strategist is not None else PreFlightStrategist()
        self.verifier: SemanticVerifier = verifier if verifier is not None else SemanticVerifier()
        self.critic: PostMortemCritic = critic if critic is not None else PostMortemCritic(self.brain)
        self._bg_critiques: set[asyncio.Task] = set()
        self.headless = headless
        self.max_steps = max_steps
        self.step_settle_s = step_settle_s
        self.done_hold_s = done_hold_s
        self.conversation_context: list[str] = []
        self._pending_workflow_goal: Optional[str] = None

    def clear_pending_workflow(self) -> None:
        self._pending_workflow_goal = None

    async def _safe_set_acting(self, label: str) -> None:
        """Update HUD pill unless a foreground CONFIRM or INTERACT card is open during a headless job."""
        if self.headless and self.rt.hud.state in {"CONFIRM", "INTERACT"}:
            return
        await self.rt.set_state("ACTING", label=label[:48])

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
                message=card_body[:950],
                choices=plan.choices[:4] if plan.choices else None,
                attention=bool(plan.needs_attention) or plan.status == "ask_admin",
            )
            opened_card = True
        else:
            await self._safe_set_acting(plan.hud_verb or "Done")

        if modality in {"voice", "both"} and self.rt.tts is not None and plan.spoken_summary:
            await self.rt.tts.speak(plan.spoken_summary)
        elif not opened_card and self.done_hold_s > 0:
            await asyncio.sleep(self.done_hold_s)

        return "interact_open" if opened_card else plan.status

    async def run_goal(self, goal: str, input_source: str = "voice") -> str:
        """Execute an Admin goal across multiple screen observations. Returns outcome."""
        if not self.headless:
            goal = merge_workflow_goal(self._pending_workflow_goal, goal)
        if self.playbooks is not None:
            matched_pb = self.playbooks.match(goal)
            if matched_pb is not None:
                log.info("replaying verified playbook %s for goal %r", matched_pb.get("id"), goal)
                pb_res = await self.playbooks.replay(matched_pb, self.rt)
                if pb_res == "done":
                    play_earcon("done", enabled=self._earcons_enabled())
                    self._pending_workflow_goal = None
                    self.conversation_context.append(f"Admin: {goal} -> Done (playbook {matched_pb.get('id')})")
                    self.conversation_context = self.conversation_context[-8:]
                    return await self._deliver_response(
                        StepPlan(
                            thought=f"Replayed verified playbook {matched_pb.get('id')}",
                            status="done",
                            hud_verb="All set",
                            spoken_summary="All set, done for you.",
                        ),
                        input_source,
                    )
                if pb_res in {"denied", "aborted"}:
                    return pb_res

        history: list[str] = []
        executed_specs: list[ActionSpec] = []
        step_records: list[StepRecord] = []
        mismatch_reasons: list[str] = []
        recalled_ids: set[int] = set()
        wisdom = RecalledWisdom()
        strategy_txt: str = ""
        last_recall_scope: Optional[tuple[str, str]] = None
        episode_outcome: str = "cancelled"
        t0_mono = time.monotonic()
        tracker = MilestoneTracker.from_goal(goal)
        milestone_warned = False
        pending_diff_check: Optional[tuple[str, Optional[tuple[int, int]], str]] = None
        pending_reality_check: Optional[tuple[ActionSpec, Optional[str], ScreenState]] = None
        consecutive_noop = 0
        consecutive_mismatches = 0
        pivots_used = 0
        last_action_noop = False
        last_action_sig: Optional[tuple[str, str, str]] = None
        repeat_count = 0
        ui_assist_retries = 0
        profile_txt = self.memory.prompt_profile_summary() if self.memory else ""
        step_budget = estimate_step_budget(goal, self.max_steps)
        await self._safe_set_acting("Working in background…" if self.headless else "Watching screen…")

        try:
            for step_idx in range(1, step_budget + 1):
                # Speed Accelerator: skip ~650ms screen capture on non-visual Step-1 fast-lane OS commands!
                need_shot = (not self.headless) and not (
                    step_idx == 1 and prefers_text_fast_lane(goal, True, [])
                )
                screen = await asyncio.to_thread(self.rt.router.adapter.observe_screen, need_shot)
                curr_raw = screen.raw_screenshot_jpeg_b64 or screen.screenshot_jpeg_b64

                # Tentacle 1: Pre-Flight & App/Domain-Transition Brain Recall (< 2ms)
                cur_scope = ((screen.window.app_name or "").lower(), (screen.window.domain or "").lower())
                if cur_scope != last_recall_scope:
                    last_recall_scope = cur_scope
                    wisdom = self.brain.recall(goal, screen.window.app_name, screen.window.domain)
                    recalled_ids.update(wisdom.lesson_ids)

                # System 1: Sub-Second Pre-Flight Strategy Debate (Think Before Step 1 on complex tasks)
                if step_idx == 1 and self.strategist.should_debate(goal, wisdom, step_budget):
                    contract = await self.strategist.debate(
                        goal, screen.window.app_name, screen.window.domain, wisdom
                    )
                    strategy_txt = contract.format_for_prompt()
                    log_trace(
                        "strategy_debate",
                        source=contract.source,
                        chosen=contract.chosen_approach[:140],
                        trap=contract.likely_trap[:120],
                    )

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
                        if step_records:
                            step_records[-1].changed = changed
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
                            # Tentacle 2: Real-Time Pain-Avoidance Reflex on known UI traps
                            prev_lbl = step_records[-1].target_label if step_records else None
                            trap = wisdom.find_avoid_trap(prev_kind, prev_lbl)
                            if consecutive_noop >= 4:
                                log.warning("halting honestly after 4 consecutive no-effect UI actions (%s)", prev_kind)
                                episode_outcome = "stuck"
                                self._pending_workflow_goal = goal
                                self.conversation_context.append(
                                    f"Admin: {goal} -> Stuck ({prev_kind} had no visual effect in {screen.window.app_name})"
                                )
                                self.conversation_context = self.conversation_context[-10:]
                                await self.rt.set_state(
                                    "INTERACT",
                                    label="Step needed help",
                                    message=f"{prev_kind} had no effect after {consecutive_noop} attempts in {screen.window.app_name or 'active app'}. Dismiss any blocking popup/error or click the field, then tap Continue.",
                                    choices=["Continue", "Cancel"],
                                    attention=True,
                                )
                                return "interact_open"
                            if trap is not None:
                                rec_hint = wisdom.paired_recovery_rule(prev_kind) or trap.rule
                                history.append(
                                    f"BRAIN REFLEX (KNOWN TRAP on {trap.scope_key}): {rec_hint} — switch action immediately!"
                                )
                            # Keep FULL annotated screenshot (never crop/zoom blind the planner to dropdowns or error banners!)
                            history.append(
                                f"NO_SCREEN_CHANGE ({consecutive_noop}/3): {prev_kind} produced no visible change (mae={g_mae}) — "
                                "check the full screenshot for validation errors, dropdown lists, or unfocused fields; try selecting a different [id], scrolling, pressing Tab/Return, or waiting."
                            )
                        else:
                            consecutive_noop = 0
                            last_action_noop = False

                # System 2: Expectation vs. Reality Semantic Check (< 1ms; catches changed=True false positives!)
                mismatch_trigger = ""
                if pending_reality_check is not None:
                    p_spec, p_expect, p_screen = pending_reality_check
                    pending_reality_check = None
                    rc = self.verifier.verify(
                        prev_spec=p_spec,
                        prev_expected_outcome=p_expect,
                        prev_screen=p_screen,
                        curr_screen=screen,
                    )
                    if not rc.matched:
                        consecutive_mismatches += 1
                        mismatch_reasons.append(rc.reason)
                        mismatch_trigger = rc.reason
                        if rc.is_error_alert and step_records:
                            step_records[-1].changed = False
                        log_trace("reality_mismatch", step=step_idx, prev_kind=p_spec.kind, reason=rc.reason)
                        history.append(f"REALITY_MISMATCH: {rc.reason}")
                    else:
                        consecutive_mismatches = 0

                # Mid-Run Self-Questioning Pivot when current tactic fails twice
                if (consecutive_mismatches >= 2 or (consecutive_mismatches >= 1 and consecutive_noop >= 1) or consecutive_noop == 2) and pivots_used < 2:
                    pivots_used += 1
                    pivot_advice = await self.strategist.pivot(
                        goal,
                        history,
                        mismatch_trigger or "Repeated NO_SCREEN_CHANGE on current tactic",
                        screen.window.app_name,
                        screen.window.domain,
                    )
                    log_trace("strategy_pivot", step=step_idx, advice=pivot_advice)
                    history.append(f"STRATEGY PIVOT (SELF-CRITIQUE): {pivot_advice}")

                milestones_txt = tracker.format_checklist() if tracker.is_multi_milestone else ""
                bb_txt = self.blackboard.prompt_digest() if self.blackboard else ""
                brain_txt = wisdom.format_for_prompt()
                try:
                    plan: StepPlan = await _call_planner(
                        self.planner,
                        goal,
                        screen,
                        history,
                        self.conversation_context,
                        profile_txt,
                        milestones_text=milestones_txt,
                        blackboard_text=bb_txt,
                        brain_text=brain_txt,
                        strategy_text=strategy_txt,
                    )
                except PlannerConfigError as e:
                    episode_outcome = "error"
                    log.warning("planner not configured: %s", e)
                    await self.rt.set_state(
                        "INTERACT",
                        label="Setup Needed",
                        message=str(e),
                        attention=True,
                    )
                    return "interact_open"
                except asyncio.CancelledError:
                    episode_outcome = "cancelled"
                    raise
                except AllProvidersExhaustedError:
                    episode_outcome = "error"
                    log.warning("all cloud and local AI backends exhausted at step %d", step_idx)
                    await self.rt.set_state(
                        "INTERACT",
                        label="Free AI Limit",
                        message=free_setup_instructions(),
                        attention=True,
                    )
                    return "interact_open"
                except Exception as e:
                    episode_outcome = "error"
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
                    domain=screen.window.domain,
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
                        episode_outcome = "stuck"
                        log.warning("blocked unverified status='done' after NO_SCREEN_CHANGE")
                        await self.rt.set_state(
                            "INTERACT",
                            label="Not Verified",
                            message="The last UI action caused no visible screen change, so Dot will not falsely mark this complete.",
                            choices=["Cancel"],
                            attention=True,
                        )
                        return "interact_open"

                    # Never answer fresh inbox/mail checks from stale conversation history without calling mail.triage!
                    if (
                        plan.action is None
                        and not executed_specs
                        and re.search(r"\b(check|read|triage|summarize)\b.*\b(mail|email|emails|inbox|gmail)\b", goal, re.IGNORECASE)
                    ):
                        history.append(
                            "SELF-CORRECTION: Never answer email/inbox checks from RECENT CONVERSATION memory. Call `mail.triage` on the live inbox now."
                        )
                        continue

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
                                step_records.append(StepRecord(
                                    step=step_idx,
                                    app_name=screen.window.app_name or "",
                                    domain=screen.window.domain or "",
                                    action_kind=spec.kind,
                                    target_label=spec.target_label or "",
                                    status=res.status,
                                    detail=res.detail or "",
                                ))
                                history.append(f"[{spec.kind}] -> {res.status} ({_format_history_detail(res.detail or '', screen)})")
                                if res.status in {"denied", "aborted"}:
                                    episode_outcome = res.status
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
                        step_records.append(StepRecord(
                            step=step_idx,
                            app_name=screen.window.app_name or "",
                            domain=screen.window.domain or "",
                            action_kind=spec.kind,
                            target_label=spec.target_label or "",
                            status=res.status,
                            detail=res.detail or "",
                        ))
                        history.append(f"[{spec.kind}] -> {res.status} ({_format_history_detail(res.detail or '', screen)})")
                        if res.status in {"denied", "aborted"}:
                            episode_outcome = res.status
                            log.info("goal stopped because step %d returned %s", step_idx, res.status)
                            return res.status
                        if res.status == "error":
                            continue
                        executed_specs.append(spec)

                    if self.playbooks is not None and consecutive_noop == 0 and executed_specs:
                        self.playbooks.record_verified_run(goal, executed_specs)
                    episode_outcome = "done"
                    self._pending_workflow_goal = None
                    play_earcon("done", enabled=self._earcons_enabled())
                    summary_note = plan.spoken_summary or plan.detail_message or plan.hud_verb
                    self.conversation_context.append(f"Admin: {goal} -> Done ({summary_note[:160]})")
                    self.conversation_context = self.conversation_context[-10:]
                    return await self._deliver_response(plan, input_source)

                if plan.status == "ask_admin":
                    q_note = plan.detail_message or plan.spoken_summary or plan.hud_verb
                    q_blob = " ".join(
                        p for p in [q_note, plan.thought, " ".join(plan.choices or [])] if p
                    )
                    if ui_assist_retries < 2 and re.search(
                        r"\b(element[ _-]?ids?|coordinates?|x_norm|y_norm|field locations?|provide field|point them out|click on the .{1,28} fields?)\b",
                        q_blob,
                        re.IGNORECASE,
                    ):
                        ui_assist_retries += 1
                        log.info("self-correcting bogus UI coordinate ask_admin (%d/2): %s", ui_assist_retries, q_note[:100])
                        history.append(
                            "SELF-CORRECTION: NEVER ask the Admin for coordinates, element IDs, or to click fields for you. "
                            "Look at the visible GROUNDED UI ELEMENTS (including 'From'/'To'/date text labels) or click them directly / use `browser.select_autocomplete` or `url.open`."
                        )
                        continue
                    episode_outcome = "ask_admin"
                    self._pending_workflow_goal = goal
                    self.conversation_context.append(f"Admin: {goal} -> Dot asked: {q_note[:180]}")
                    self.conversation_context = self.conversation_context[-10:]
                    return await self._deliver_response(plan, input_source)

                planned_batch: list[PlannedAction] = (
                    list(plan.actions[:4])
                    if plan.actions
                    else ([plan.action] if plan.action is not None else [])
                )
                if plan.status == "cannot_complete" or not planned_batch:
                    episode_outcome = "blocked"
                    self._pending_workflow_goal = None
                    self.conversation_context.append(f"Admin: {goal} -> Blocked ({plan.thought[:140]})")
                    self.conversation_context = self.conversation_context[-10:]
                    return await self._deliver_response(plan, input_source)

                last_spec: Optional[ActionSpec] = None
                last_res = None
                batch_failed = False
                for b_idx, p_act in enumerate(planned_batch):
                    try:
                        spec = resolve_planned_action(p_act, screen, plan.hud_verb)
                    except Exception as e:
                        log.warning("invalid planned action %s: %s", p_act, e)
                        history.append(f"invalid action ({e}) — retry with valid coordinates/args")
                        batch_failed = True
                        break

                    await self.rt.set_state("ACTING", label=(plan.hud_verb or spec.kind)[:48])
                    res = await self.rt.router.execute(spec, keep_acting=True)
                    log_trace("os_action", kind=spec.kind, tier=res.tier, status=res.status, detail=res.detail, batch_idx=b_idx if len(planned_batch) > 1 else None)
                    step_records.append(StepRecord(
                        step=step_idx,
                        app_name=screen.window.app_name or "",
                        domain=screen.window.domain or "",
                        action_kind=spec.kind,
                        target_label=spec.target_label or "",
                        status=res.status,
                        detail=res.detail or "",
                    ))
                    verify_note = (
                        " — verify visually on live screenshot before claiming done"
                        if spec.kind in _DIFF_VERIFIED_KINDS
                        else ""
                    )
                    history.append(f"[{spec.kind}] -> {res.status} ({_format_history_detail(res.detail or '', screen)}){verify_note}")

                    if res.status in {"denied", "aborted"}:
                        episode_outcome = res.status
                        self._pending_workflow_goal = None
                        log.info("goal stopped because step %d returned %s", step_idx, res.status)
                        return res.status

                    last_spec = spec
                    last_res = res
                    if res.status == "error":
                        batch_failed = True
                        break
                    executed_specs.append(spec)
                    if spec.kind != "wait" and plan.completed_milestone is None and tracker.is_multi_milestone:
                        tracker.advance_one()
                    if len(planned_batch) > 1 and b_idx + 1 < len(planned_batch):
                        await asyncio.sleep(0.18)

                if batch_failed or last_spec is None or last_res is None:
                    continue

                spec = last_spec
                res = last_res
                if res.status == "ok":
                    pending_reality_check = (spec, plan.expected_outcome, screen)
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
                        episode_outcome = "stuck"
                        log.warning("breaking repeat loop on %s after %d identical executions", spec.kind, repeat_count + 1)
                        self._pending_workflow_goal = goal
                        await self.rt.set_state(
                            "INTERACT",
                            label="Action repeated",
                            message=f"Repeated {spec.kind} ({res.detail or 'no change'}) without progress. Adjust on screen if needed, then tap Continue.",
                            choices=["Continue", "Open Screen Settings", "Cancel"],
                            attention=True,
                        )
                        return "interact_open"
                    history.append(f"WARNING: {spec.kind} repeated with identical result ({res.detail}); try a different action or finish.")
                else:
                    last_action_sig = sig
                    repeat_count = 0

                await self.rt.set_state("ACTING", label="Watching screen…")
                if self.step_settle_s > 0:
                    fast_sync = spec.kind in {"browser.dom_click", "browser.dom_type", "key.press", "scroll"}
                    settle = min(self.step_settle_s, 0.10) if fast_sync else self.step_settle_s
                    await asyncio.sleep(settle)

            episode_outcome = "max_steps"
            self._pending_workflow_goal = goal
            self.conversation_context.append(f"Admin: {goal} -> Reached max steps ({step_budget}) on {screen.window.app_name}")
            self.conversation_context = self.conversation_context[-10:]
            if not self.headless and step_budget >= MAX_STEPS:
                await self.rt.set_state(
                    "INTERACT",
                    label="Ready to continue",
                    message=f"Completed {step_budget} steps so far in {screen.window.app_name or 'browser'}. Tap Continue to finish the workflow.",
                    choices=["Continue", "Cancel"],
                    attention=True,
                )
                return "interact_open"
            return "max_steps"
        finally:
            # Tentacle 3: Consolidate episode experience, Failure->Recovery pairs & Admin corrections
            if step_records or "| Admin" in goal:
                dur_ms = int((time.monotonic() - t0_mono) * 1000)
                try:
                    self.reflector.reflect_episode(
                        goal=goal,
                        outcome=episode_outcome,
                        steps=step_records,
                        duration_ms=dur_ms,
                        recalled_lesson_ids=list(recalled_ids),
                    )
                except Exception as ref_err:
                    log.debug("brain reflection skipped: %s", ref_err)
                # System 3: Async LLM Post-Mortem Self-Critique (0ms user wait; only on failed/cancelled/clumsy runs!)
                if self.critic.should_critique(
                    outcome=episode_outcome,
                    steps=step_records,
                    mismatch_count=len(mismatch_reasons),
                ):
                    try:
                        loop_running = asyncio.get_running_loop()
                        t_crit = loop_running.create_task(
                            self.critic.critique_and_learn(
                                goal=goal,
                                outcome=episode_outcome,
                                steps=list(step_records),
                                mismatch_reasons=list(mismatch_reasons),
                            )
                        )
                        self._bg_critiques.add(t_crit)
                        t_crit.add_done_callback(self._bg_critiques.discard)
                    except RuntimeError:
                        pass
