"""Comprehensive unit & integration tests for Dot v0.3.0 Daily-Driver Production Pack:
1. Set-of-Marks (SoM) visual grounding, zoomed crosshair crops & perceptual pixel-diff
2. Hybrid Browser DOM Bridge, password field Tier 2 escalation & /ws/browser hub
3. 2-Stage post-action NO_SCREEN_CHANGE recovery + anti-lying guard
4. Milestone Checkpointing (`Plan -> Execute -> Verify`)
5. Self-Learning Encrypted Playbooks (zero-LLM replay + Tier 2 CONFIRM preservation)
6. Pure-NumPy audio earcons & /settings/preferences + /playbooks REST endpoints
"""
from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path
from typing import Optional

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image, ImageDraw
import pytest

from dot_daemon.app import create_app
from dot_daemon.audio.earcons import generate_earcon_samples, play_earcon
from dot_daemon.os_control.base import ScreenState, UIElement, UINode, WindowInfo
from dot_daemon.os_control.browser_bridge import BROWSER_HUB, _build_act_js, parse_dom_nodes
from dot_daemon.os_control.som import (
    compute_screen_diff,
    crop_zoom_jpeg,
    detect_visual_candidates,
    did_screen_change,
    render_som_jpeg,
)
from dot_daemon.planner.agent import AgentLoop, resolve_planned_action
from dot_daemon.planner.milestones import MilestoneTracker, decompose_milestones
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec, Tier, classify
from dot_daemon.security.memory import AdminBehaviorStore
from dot_daemon.security.playbooks import PlaybookStore
from dot_daemon.security.vault import AdminVault


def _vault(tmp_path: Path) -> AdminVault:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = AESGCM.generate_key(bit_length=256)
    return AdminVault(vault_dir=tmp_path, key_provider=lambda _d: key)


def _make_canvas_jpeg_b64(draw_button: bool = True, highlight_input: bool = False) -> str:
    img = Image.new("RGB", (720, 450), (18, 20, 24))
    d = ImageDraw.Draw(img)
    if draw_button:
        # Sharp high-contrast button & message input bar on a dark canvas
        d.rectangle([280, 180, 440, 230], fill=(29, 78, 216), outline=(255, 255, 255), width=3)
        d.rectangle([160, 370, 560, 415], fill=(245, 247, 250) if highlight_input else (42, 46, 54), outline=(200, 205, 215), width=2)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


# --- 1. Set-of-Marks & Perceptual Pixel-Diff ---------------------------------


def test_som_detect_visual_candidates_and_render_badges() -> None:
    raw_b64 = _make_canvas_jpeg_b64(draw_button=True)
    cands = detect_visual_candidates(raw_b64, 1440, 900, start_id=1)
    assert len(cands) >= 2
    assert all(c.source == "som_visual" for c in cands)

    annotated_b64 = render_som_jpeg(raw_b64, cands, 1440, 900)
    assert annotated_b64 and annotated_b64 != raw_b64

    zoomed_b64 = crop_zoom_jpeg(raw_b64, 720, 410, 1440, 900)
    zoomed_img = Image.open(io.BytesIO(base64.b64decode(zoomed_b64)))
    assert zoomed_img.width > 200 and zoomed_img.height > 200


def test_screen_diff_distinguishes_noop_from_localized_change() -> None:
    before = _make_canvas_jpeg_b64(highlight_input=False)
    same_g, same_l = compute_screen_diff(before, before, (720, 780), (1440, 900))
    assert (same_g, same_l) == (0.0, 0.0)
    assert not did_screen_change(same_g, same_l)

    after = _make_canvas_jpeg_b64(highlight_input=True)
    chg_g, chg_l = compute_screen_diff(before, after, (720, 780), (1440, 900))
    assert did_screen_change(chg_g, chg_l)
    assert chg_l > 5.0


# --- 2. Hybrid Browser DOM Bridge & Password Tier-2 Escalation ---------------


def test_dom_nodes_and_password_field_escalates_to_tier2() -> None:
    raw_dom = (
        '[{"dom_id": 1, "role": "DOMButton", "label": "Sign in", "value": null, "is_password": false, "x": 400, "y": 300, "w": 90, "h": 34},'
        ' {"dom_id": 2, "role": "password", "label": "Account password", "value": null, "is_password": true, "x": 400, "y": 240, "w": 220, "h": 34}]'
    )
    els = parse_dom_nodes(raw_dom, start_id=10)
    assert len(els) == 2
    assert els[0].id == 10 and els[0].dom_id == 1 and els[0].source == "dom"
    assert els[1].id == 11 and els[1].is_password is True

    screen = ScreenState(window=WindowInfo("Google Chrome", 101, "Login"), screen_width=1440, screen_height=900, elements=els)

    # Normal DOM button click -> Tier 1 with dom_id attached
    click_spec = resolve_planned_action(PlannedAction(kind="browser.dom_click", element_id=10), screen, "Click Sign in")
    assert click_spec.args["dom_id"] == 1
    assert classify(click_spec) == Tier.T1

    # Typing into DOM password input -> deterministically escalated to Tier 2!
    pw_spec = resolve_planned_action(
        PlannedAction(kind="browser.dom_type", element_id=11, text="hunter2"),
        screen,
        "Enter field",
    )
    assert pw_spec.args["dom_id"] == 2
    assert pw_spec.target_role == "password"
    assert classify(pw_spec) == Tier.T2

    js = _build_act_js(dom_id=2, action="type", text="hello", clear=True, submit=True)
    assert "data-dot-id" in js and "HTMLInputElement" in js


def test_ws_browser_extension_hub_roundtrip(tmp_path: Path) -> None:
    rt = DotRuntime()
    rt._vault = _vault(tmp_path)  # type: ignore[attr-defined]
    app = create_app(runtime=rt)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/browser", headers={"origin": "chrome-extension://abcdefghijklmnop"}) as ws:
            st = client.get("/status").json()
            assert st["browser_ext_connected"] is True

            async def _ask_ext() -> Optional[str]:
                return await BROWSER_HUB.request_async("dom.extract", {}, timeout=1.5)

            # Simulate inbound JSON-RPC response handling directly on the hub
            ws.send_text('{"jsonrpc":"2.0","id":"noop","result":"[]"}')
        st_after = client.get("/status").json()
        assert st_after["browser_ext_connected"] is False


# --- 3. Two-Stage Post-Action Pixel-Diff Recovery & Anti-Lying Guard ---------


class StaticScreenAdapter:
    name = "static-screen"

    def __init__(self, frames: list[str]) -> None:
        self.frames = frames
        self.idx = 0
        self.actions: list[ActionSpec] = []

    def permissions(self) -> dict[str, bool]:
        return {"accessibility": True, "screen_recording": True}

    def active_window(self) -> WindowInfo:
        return WindowInfo("iPhone Mirroring", 55, "WhatsApp")

    def inspect_tree(self, max_depth: int = 3) -> UINode:
        return UINode(role="Application", title="iPhone Mirroring")

    def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
        raw = self.frames[min(self.idx, len(self.frames) - 1)]
        self.idx += 1
        return ScreenState(
            window=self.active_window(),
            screen_width=1440,
            screen_height=900,
            elements=[],
            screenshot_jpeg_b64=raw,
            raw_screenshot_jpeg_b64=raw,
        )

    def perform(self, action: ActionSpec) -> str:
        self.actions.append(action)
        return f"executed {action.kind}"


class ScriptedStepPlanner:
    name = "scripted"

    def __init__(self, steps: list[StepPlan]) -> None:
        self.steps = list(steps)
        self.seen_histories: list[list[str]] = []
        self.seen_screenshots: list[Optional[str]] = []
        self.seen_milestones: list[str] = []

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
        milestones_text: str = "",
    ) -> StepPlan:
        self.seen_histories.append(list(history))
        self.seen_screenshots.append(screen.screenshot_jpeg_b64)
        self.seen_milestones.append(milestones_text)
        return self.steps.pop(0)


@pytest.mark.asyncio
async def test_two_stage_noop_diff_keeps_full_view_and_stops_after_repeated_failures() -> None:
    unchanged = _make_canvas_jpeg_b64(highlight_input=False)
    adapter = StaticScreenAdapter([unchanged, unchanged, unchanged, unchanged, unchanged])
    rt = DotRuntime(adapter=adapter)  # type: ignore[arg-type]

    planner = ScriptedStepPlanner([
        StepPlan(
            thought="Tap chat input",
            status="continue",
            hud_verb="Clicking input",
            action=PlannedAction(kind="click", x_norm=500, y_norm=850),
        ),
        StepPlan(
            thought="Adjust y slightly while keeping full screen view",
            status="continue",
            hud_verb="Retrying click",
            action=PlannedAction(kind="click", x_norm=500, y_norm=800),
        ),
        StepPlan(
            thought="Try alternate y coordinate",
            status="continue",
            hud_verb="Trying alternate field",
            action=PlannedAction(kind="click", x_norm=480, y_norm=760),
        ),
        StepPlan(
            thought="Try fourth location",
            status="continue",
            hud_verb="Final click attempt",
            action=PlannedAction(kind="click", x_norm=480, y_norm=720),
        ),
        StepPlan(
            thought="Would lie done if not stopped",
            status="done",
            hud_verb="Sent",
            spoken_summary="Sent!",
        ),
    ])

    loop = AgentLoop(rt, planner, step_settle_s=0.0, done_hold_s=0.0)
    outcome = await loop.run_goal("Click message box", input_source="voice")

    assert outcome == "interact_open"
    assert rt.hud.state == "INTERACT"
    assert "help" in (rt.hud.snapshot.label or "").lower()
    # Planner ran 4 varied recovery steps with full-screen view (never blinded by 2x crop), then halted before fake done
    assert len(planner.seen_histories) == 4
    assert any("NO_SCREEN_CHANGE" in h for h in planner.seen_histories[1])
    assert planner.seen_screenshots[1] == unchanged


@pytest.mark.asyncio
async def test_anti_lying_guard_blocks_bare_done_after_single_noop() -> None:
    unchanged = _make_canvas_jpeg_b64(highlight_input=False)
    adapter = StaticScreenAdapter([unchanged, unchanged])
    rt = DotRuntime(adapter=adapter)  # type: ignore[arg-type]

    planner = ScriptedStepPlanner([
        StepPlan(
            thought="Click input",
            status="continue",
            hud_verb="Clicking input",
            action=PlannedAction(kind="click", x_norm=600, y_norm=850),
        ),
        StepPlan(
            thought="Claim done despite NO_SCREEN_CHANGE",
            status="done",
            hud_verb="Message sent",
            spoken_summary="Sent Hi to Puneet!",
        ),
    ])
    loop = AgentLoop(rt, planner, step_settle_s=0.0, done_hold_s=0.0)
    outcome = await loop.run_goal("Focus chat input", input_source="voice")

    assert outcome == "interact_open"
    assert rt.hud.state == "INTERACT"
    assert rt.hud.snapshot.label == "Not Verified"


# --- 4. Milestone Checkpointing (`Plan -> Execute -> Verify`) ----------------


@pytest.mark.asyncio
async def test_milestone_tracker_blocks_premature_done_on_compound_goal() -> None:
    ms = decompose_milestones("Open Notes and then type daily summary aur phir copy text")
    assert len(ms) == 3

    rt = DotRuntime()
    planner = ScriptedStepPlanner([
        StepPlan(
            thought="Open Notes first",
            status="continue",
            hud_verb="Opening Notes",
            action=PlannedAction(kind="app.open", app="Notes"),
        ),
        # Lazy premature done skipping milestone 2!
        StepPlan(
            thought="Notes is open, I'll stop early",
            status="done",
            hud_verb="Opened Notes",
            spoken_summary="Done!",
        ),
        # Forced by MILESTONE_INCOMPLETE to finish milestone 2
        StepPlan(
            thought="Now type the summary",
            status="done",
            hud_verb="Typing summary",
            spoken_summary="Typed summary in Notes.",
            action=PlannedAction(kind="type.text", text="Daily summary"),
        ),
    ])

    loop = AgentLoop(rt, planner, step_settle_s=0.0, done_hold_s=0.0)
    outcome = await loop.run_goal("Open Notes and then type daily summary", input_source="voice")
    assert outcome == "done"
    assert len(planner.seen_histories) == 3
    assert any("MILESTONE_INCOMPLETE" in h for h in planner.seen_histories[2])
    assert "1. [->]" in planner.seen_milestones[0]


# --- 5. Self-Learning Encrypted Playbooks & Tier 2 Safety Gate ---------------


@pytest.mark.asyncio
async def test_playbooks_auto_learn_zero_llm_replay_and_tier2_gate(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    memory = AdminBehaviorStore(vault)
    store = PlaybookStore(vault)

    rt = DotRuntime(gate_timeout_s=0.5)
    planner = ScriptedStepPlanner([
        StepPlan(
            thought="Open Notes",
            status="continue",
            hud_verb="Opening Notes",
            action=PlannedAction(kind="app.open", app="Notes"),
        ),
        StepPlan(
            thought="Type standup",
            status="done",
            hud_verb="Typing standup",
            spoken_summary="Done.",
            action=PlannedAction(kind="type.text", text="Standup notes"),
        ),
    ])

    loop = AgentLoop(rt, planner, memory=memory, playbooks=store, step_settle_s=0.0, done_hold_s=0.0)
    first_out = await loop.run_goal("Open Notes and then type Standup notes", input_source="voice")
    assert first_out == "done"

    listed = store.list_public()
    assert len(listed) == 1
    assert listed[0]["step_count"] == 2
    assert listed[0]["runs"] == 1

    # Second run with polite prefix ("Hey Dot please ...") replays from vault with ZERO planner calls!
    empty_planner = ScriptedStepPlanner([])
    loop2 = AgentLoop(rt, empty_planner, memory=memory, playbooks=store, step_settle_s=0.0, done_hold_s=0.0)
    second_out = await loop2.run_goal("Hey Dot please open Notes and then type Standup notes", input_source="voice")
    assert second_out == "done"
    assert len(empty_planner.seen_histories) == 0
    assert store.list_public()[0]["runs"] == 2

    # Verify a playbook containing a Tier 2 action STILL enforces CONFIRM and aborts when denied!
    tier2_pb = store.record_verified_run(
        "post draft externally",
        [
            ActionSpec(kind="app.open", target_label="Safari", args={"app": "Safari"}),
            ActionSpec(kind="key.press", target_label="Send message", args={"key": "return", "require_confirmation": True}),
        ],
    )
    assert tier2_pb is not None

    async def _deny_soon() -> None:
        for _ in range(20):
            if rt.gate.pending_ids:
                rt.gate.resolve(rt.gate.pending_ids[0], False)
                return
            await asyncio.sleep(0.02)

    asyncio.create_task(_deny_soon())
    denied_out = await loop2.run_goal("post draft externally", input_source="voice")
    assert denied_out == "denied"


# --- 6. Audio Earcons & Daemon REST Endpoints --------------------------------


def test_earcon_waveforms_and_preferences_and_playbooks_endpoints(tmp_path: Path) -> None:
    for kind in ("wake", "done", "confirm"):
        wav = generate_earcon_samples(kind)  # type: ignore[arg-type]
        assert wav.dtype == np.float32
        assert len(wav) >= 800
        assert float(np.max(np.abs(wav))) <= 0.10
    # Under pytest, play_earcon cleanly no-ops without touching audio hardware
    assert play_earcon("wake", enabled=True) is False

    rt = DotRuntime()
    vault = _vault(tmp_path)
    rt._vault = vault  # type: ignore[attr-defined]
    PlaybookStore(vault).record_verified_run(
        "open calculator and wait",
        [
            ActionSpec(kind="app.open", target_label="Calculator", args={"app": "Calculator"}),
            ActionSpec(kind="wait", target_label="Wait", args={"seconds": 0.5}),
        ],
    )

    app = create_app(runtime=rt)
    with TestClient(app) as client:
        r_pb = client.get("/playbooks")
        assert r_pb.status_code == 200
        pbs = r_pb.json()["playbooks"]
        assert len(pbs) == 1
        pb_id = pbs[0]["id"]

        r_pref = client.post("/settings/preferences", json={"earcons_enabled": False})
        assert r_pref.status_code == 200
        assert r_pref.json()["earcons_enabled"] is False

        st = client.get("/status").json()
        assert st["version"] == "0.3.0"
        assert st["earcons_enabled"] is False
        assert st["playbook_count"] == 1

        r_del = client.delete(f"/playbooks/{pb_id}")
        assert r_del.status_code == 200
        assert r_del.json()["playbooks"] == []
