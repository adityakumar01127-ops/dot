"""Tests for headless Email Triage, Recurring Daemon Watchdogs, and Vault Form Autofill."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json

from fastapi.testclient import TestClient

from dot_daemon.app import create_app
from dot_daemon.blackboard import BlackboardStore
from dot_daemon.os_control.base import ScreenState, UIElement, WindowInfo
from dot_daemon.os_control.mail_triage import (
    parse_apple_mail_output,
    parse_gmail_ax_row_texts,
    triage_inbox_messages,
)
from dot_daemon.os_control.vault_autofill import (
    build_dom_autofill_js,
    expand_personal_facts,
    match_ax_elements_to_facts,
    match_fact_for_field_label,
)
from dot_daemon.planner.agent import resolve_planned_action
from dot_daemon.planner.schema import PlannedAction
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec, Tier, classify
from dot_daemon.scheduler import TaskScheduler, classify_goal_execution_mode
from dot_daemon.security.vault import AdminVault
from dot_daemon.watchdog import WatchdogManager, parse_watchdog_goal


def _test_vault(tmp_path) -> AdminVault:
    key = b"\x2a" * 32
    return AdminVault(vault_dir=tmp_path, key_provider=lambda _p: key)


def test_mail_triage_classification_drafts_and_blackboard() -> None:
    raw_dump = "\x1e".join([
        "Deals Weekly <noreply@shop.test>\x1fFlash Sale 50% off today!\x1f2026-12-09\x1ffalse\x1fUnsubscribe anytime",
        "Teammate <alex@acme.dev>\x1fProject Review Feedback\x1f2026-12-09\x1ffalse\x1fCan you review my Q4 deck tomorrow?",
        "Registrar Office <reg@uni.edu>\x1fUrgent: Exam Admit Card Deadline\x1f2026-12-09\x1ftrue\x1fPlease download before Friday",
    ])
    parsed = parse_apple_mail_output(raw_dump)
    assert len(parsed) == 3

    bb = BlackboardStore()
    res = triage_inbox_messages(parsed, draft_replies=True, blackboard=bb)
    assert res["count"] == 3
    assert res["unread_count"] == 2
    assert res["draft_count"] >= 2
    # Urgent Registrar email & Review email rank before Promo newsletter
    assert res["items"][0]["priority"] == "urgent"
    assert res["items"][1]["priority"] == "action"
    assert res["items"][-1]["priority"] == "promo"
    assert res["items"][1]["suggested_reply"]
    assert any(it["kind"] == "mail_triage" for it in bb.list_public())

    # Safety & scheduler routing invariants
    assert classify(ActionSpec(kind="mail.triage", args={"platform": "auto"})) == Tier.T0
    assert classify_goal_execution_mode("Summarize my unread emails and draft replies") == "headless"


def test_watchdog_parsing_vault_persistence_and_price_alert(tmp_path) -> None:
    p_train = parse_watchdog_goal("Check ConfirmTkt every 15 minutes for 3A seat availability")
    assert p_train["kind"] == "agent_goal"
    assert p_train["interval_seconds"] == 900
    assert "every 15 minutes" not in p_train["check_goal"].lower()

    p_btc = parse_watchdog_goal("Alert me if Bitcoin drops below 80000 every 5 minutes")
    assert p_btc["kind"] == "price_alert"
    assert p_btc["target"] == "BTC"
    assert p_btc["condition_op"] == "below"
    assert p_btc["threshold"] == 80000.0
    assert p_btc["interval_seconds"] == 300

    async def _run() -> None:
        v = _test_vault(tmp_path)
        rt = DotRuntime()
        bb = BlackboardStore()
        dispatched: list[str] = []

        async def _fake_runner(goal: str, source: str, rec) -> str:
            dispatched.append(f"{source}:{goal}")
            return "done"

        sched = TaskScheduler(_fake_runner)

        async def _fake_price(sym: str) -> tuple[float, str]:
            return (78450.0, "USD") if sym == "BTC" else (None, "")

        mgr = WatchdogManager(v, sched, runtime=rt, blackboard=bb, price_fetcher=_fake_price)
        wd_btc = mgr.add_watchdog("Alert me if Bitcoin drops below 80000 every 5 minutes")
        wd_trn = mgr.add_watchdog("Check ConfirmTkt every 15 minutes for 3A seat availability")

        # Verify encrypted persistence across fresh AdminVault reload
        v2 = _test_vault(tmp_path)
        assert len(v2.get_watchdogs()) == 2

        # Force due now
        past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        for w in v.get_watchdogs():
            w["next_run_at"] = past
            v.upsert_watchdog(w)

        ran = await mgr.run_due_once()
        await asyncio.sleep(0.02)
        assert ran == 2
        assert rt.hud.state == "INTERACT"
        assert rt.hud.snapshot.attention is True
        assert any(it["kind"] == "watchdog_alert" for it in bb.list_public())
        assert len(dispatched) == 1 and dispatched[0].startswith("watchdog:")

        reloaded = {w["id"]: w for w in v.get_watchdogs()}
        assert reloaded[wd_btc["id"]]["was_triggered"] is True
        assert reloaded[wd_btc["id"]]["triggered_count"] == 1
        assert reloaded[wd_trn["id"]]["run_count"] == 1

    asyncio.run(_run())
    assert classify(ActionSpec(kind="watchdog.create", args={"goal": "BTC < 80k"})) == Tier.T1
    assert classify(ActionSpec(kind="watchdog.list")) == Tier.T0
    assert classify_goal_execution_mode("Check ConfirmTkt every 15 minutes for 3A seat availability") == "headless"


def test_watchdog_http_crud_endpoints(tmp_path) -> None:
    rt = DotRuntime()
    rt._vault = _test_vault(tmp_path)  # type: ignore[attr-defined]
    app = create_app(rt)

    with TestClient(app) as client:
        r_post = client.post("/watchdogs", json={"goal": "Alert me if ETH drops below 2500", "interval_minutes": 10})
        assert r_post.status_code == 200
        wid = r_post.json()["watchdog"]["id"]

        r_list = client.get("/watchdogs")
        assert r_list.status_code == 200
        assert r_list.json()["count"] == 1
        assert r_list.json()["watchdogs"][0]["id"] == wid

        r_del = client.delete(f"/watchdogs/{wid}")
        assert r_del.status_code == 200
        assert client.get("/watchdogs").json()["count"] == 0


def test_vault_autofill_synonym_matching_tiers_and_js() -> None:
    facts = {
        "full_name": "Aditya Kaushik",
        "email": "aditya@example.com",
        "phone": "9876543210",
        "dob": "2002-05-14",
        "pincode": "110001",
        "college": "IIT Delhi",
        "pan_number": "ABCDE1234F",
        "password": "should_never_leak_into_autofill",
    }
    expanded = expand_personal_facts(facts)
    assert expanded["first_name"] == "Aditya"
    assert expanded["last_name"] == "Kaushik"

    assert match_fact_for_field_label("Applicant Full Name", facts) == ("full_name", "Aditya Kaushik")
    assert match_fact_for_field_label("First Name", facts) == ("first_name", "Aditya")
    assert match_fact_for_field_label("E-mail Address", facts) == ("email", "aditya@example.com")
    assert match_fact_for_field_label("PIN Code", facts) == ("pincode", "110001")
    assert match_fact_for_field_label("College / University", facts) == ("college", "IIT Delhi")
    # Forbidden security fields never autofill
    assert match_fact_for_field_label("Password", facts) is None
    assert match_fact_for_field_label("OTP Verification Code", facts) is None

    js = build_dom_autofill_js(facts)
    assert "should_never_leak_into_autofill" not in js
    assert "Aditya Kaushik" in js

    ax_elements = [
        UIElement(id=1, role="AXTextField", label="Smart Search Field", x=700, y=60, width=400, height=30),
        UIElement(id=2, role="AXTextField", label="Full Name", x=400, y=220, width=240, height=32),
        UIElement(id=3, role="AXTextField", label="Email", x=400, y=270, width=240, height=32, value="already@filled.com"),
        UIElement(id=4, role="AXSecureTextField", label="Password", x=400, y=320, width=240, height=32),
        UIElement(id=5, role="AXTextField", label="PAN Card Number", x=400, y=370, width=240, height=32),
    ]
    pairs = match_ax_elements_to_facts(ax_elements, facts, overwrite=False)
    assert [(p[0].id, p[1]) for p in pairs] == [(2, "full_name"), (5, "pan_number")]

    # Non-sensitive college/job form -> Tier 1; Passport/PAN form -> automatically Tier 2 CONFIRM!
    safe_screen = ScreenState(
        window=WindowInfo("Safari", 1, "College Portal"),
        screen_width=1440,
        screen_height=900,
        elements=[UIElement(id=1, role="AXTextField", label="Full Name", x=400, y=220, width=240, height=32)],
    )
    safe_spec = resolve_planned_action(PlannedAction(kind="vault.autofill"), safe_screen, "Autofill form")
    assert classify(safe_spec) == Tier.T1

    sens_screen = ScreenState(
        window=WindowInfo("Safari", 1, "Passport Portal"),
        screen_width=1440,
        screen_height=900,
        elements=ax_elements,
    )
    sens_spec = resolve_planned_action(PlannedAction(kind="vault.autofill"), sens_screen, "Autofill tax form")
    assert sens_spec.args.get("contains_sensitive") is True
    assert classify(sens_spec) == Tier.T2


def test_gmail_ax_row_parser_and_email_address_query_preservation() -> None:
    row_bits = [
        "Veeneta Jamwal",
        "RE: Selection of AEC, VAC, and Foundation Sciences Courses for Second Semester- ",
        "RE: Selection of AEC, VAC, and Foundation Sciences Courses for Second Semester- ",
        "-",
        "Dear Students The Google Form has been opened. Deadline for submitting your pref",
        "Dec 9",
    ]
    parsed = parse_gmail_ax_row_texts(row_bits)
    assert parsed is not None
    assert parsed["sender"] == "Veeneta Jamwal"
    assert parsed["subject"].startswith("RE: Selection of AEC")
    assert "Google Form has been opened" in parsed["snippet"]
    assert parsed["date"] == "Dec 9"

    # Passing the user's own university email address + generic words must NOT filter out all emails!
    bb = BlackboardStore()
    res = triage_inbox_messages(
        [parsed],
        query="check my university email aditya.kumar1.26cse@bmu.edu.in important points",
        account_label="Inbox (516) - aditya.kumar1.26cse@bmu.edu.in",
        blackboard=bb,
    )
    assert res["count"] == 1
    assert "aditya.kumar1.26cse@bmu.edu.in" in res["summary_text"]


def test_agent_rejects_stale_history_done_on_fresh_mail_check() -> None:
    from types import SimpleNamespace
    from dot_daemon.planner.agent import AgentLoop
    from dot_daemon.planner.schema import StepPlan

    class _MockOS:
        def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
            return ScreenState(window=WindowInfo("Antigravity", 1, "IDE"), screen_width=1440, screen_height=900, elements=[])

    class _MockRouter:
        adapter = _MockOS()

        async def execute(self, spec: ActionSpec, keep_acting: bool = True):
            return SimpleNamespace(status="ok", tier=Tier.T0, detail="Inbox Triage (3 emails)")

    class _MockRuntime:
        router = _MockRouter()
        tts = None
        hud = SimpleNamespace(state="ACTING")

        async def set_state(self, state: str, **kwargs) -> None:
            self.hud.state = state

    class _MockPlanner:
        def __init__(self) -> None:
            self.calls = 0

        async def plan_step(self, goal, screen, history, conversation_context, **kwargs) -> StepPlan:
            self.calls += 1
            if self.calls == 1:
                return StepPlan(
                    thought="Already checked mail earlier",
                    status="done",
                    hud_verb="Done",
                    spoken_summary="No new emails.",
                )
            return StepPlan(
                thought="Run live mail.triage",
                status="done",
                hud_verb="Checked inbox",
                spoken_summary="Here are your 3 inbox highlights.",
                action=PlannedAction(kind="mail.triage"),
            )

    planner = _MockPlanner()
    loop = AgentLoop(_MockRuntime(), planner, step_settle_s=0.0, headless=True)
    outcome = asyncio.run(loop.run_goal("Check mail", input_source="typed"))
    assert outcome in {"done", "interact_open"}
    assert planner.calls == 2
