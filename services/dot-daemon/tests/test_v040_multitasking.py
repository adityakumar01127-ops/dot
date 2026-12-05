"""Comprehensive unit & integration tests for Dot v0.4.0 Autonomous Multitasking Pack:
1. Concurrent TaskScheduler (parallel headless workers + FIFO GUI lock + cancel/kill-switch)
2. Shared BlackboardStore cross-task working memory & planner prompt injection
3. Parallel Web Engine HTML text & `<table>` distillation (`web_engine.py`)
4. Office Creators (`document.create_docx`, `spreadsheet.create_xlsx` with =SUM, `pdf.extract_text`)
5. Zero-Click macOS bridges, deterministic Tier 0/1/2 safety (`shortcuts.run` -> Tier 2),
   encrypted `personal_facts` in `vault.enc`, and `/tasks` + `/blackboard` + `/profile` REST APIs
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from dot_daemon.app import create_app
from dot_daemon.blackboard import BlackboardStore
from dot_daemon.os_control.base import ScreenState
from dot_daemon.os_control.documents import (
    create_and_open_docx,
    create_and_open_xlsx,
    extract_pdf_document,
)
from dot_daemon.os_control.macos_bridges import build_calendar_applescript
from dot_daemon.os_control.web_engine import extract_html_readable_and_tables
from dot_daemon.planner.agent import AgentLoop, resolve_planned_action
from dot_daemon.planner.free_providers import parse_step_plan_payload
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec, Tier, classify
from dot_daemon.scheduler import TaskRecord, TaskScheduler, classify_goal_execution_mode
from dot_daemon.security.memory import AdminBehaviorStore
from dot_daemon.security.vault import AdminVault


def _vault(tmp_path: Path) -> AdminVault:
    key = AESGCM.generate_key(bit_length=256)
    return AdminVault(vault_dir=tmp_path, key_provider=lambda _d: key)


def _write_minimal_text_pdf(pdf_path: Path, text: str) -> None:
    """Write a valid single-page PDF with embedded Helvetica text stream for `pypdf` testing."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    pdf_path.write_bytes(bytes(out))


# --- 1. Concurrent TaskScheduler (Parallel Headless + FIFO GUI Lock) ---------


def test_goal_execution_mode_classifier() -> None:
    assert classify_goal_execution_mode("Research semiconductor trends and make an Excel sheet") == "headless"
    assert classify_goal_execution_mode("Make a Word report on renewable energy") == "headless"
    assert classify_goal_execution_mode("Schedule team meeting tomorrow") == "headless"
    assert classify_goal_execution_mode("Extract text from quarterly PDF") == "headless"
    assert classify_goal_execution_mode("Open WhatsApp and click Send") == "gui"
    assert classify_goal_execution_mode("Book train ticket on IRCTC") == "gui"


@pytest.mark.asyncio
async def test_scheduler_runs_headless_in_parallel_and_serializes_gui_fifo() -> None:
    active_headless = 0
    peak_headless = 0
    active_gui = 0
    peak_gui = 0
    gui_order: list[str] = []

    async def fake_runner(goal: str, _src: str, rec: TaskRecord) -> str:
        nonlocal active_headless, peak_headless, active_gui, peak_gui
        if rec.mode == "headless":
            active_headless += 1
            peak_headless = max(peak_headless, active_headless)
            await asyncio.sleep(0.08)
            active_headless -= 1
            return "done"
        active_gui += 1
        peak_gui = max(peak_gui, active_gui)
        gui_order.append(goal)
        await asyncio.sleep(0.05)
        active_gui -= 1
        return "done"

    sched = TaskScheduler(fake_runner, max_parallel_headless=4)

    # Dispatch 3 headless + 2 GUI tasks simultaneously
    r_h1 = sched.submit("Make a Word report on AI", mode_override="headless")
    r_h2 = sched.submit("Create an Excel spreadsheet on GPUs", mode_override="headless")
    r_h3 = sched.submit("Research solar storage", mode_override="headless")
    r_g1 = sched.submit("gui-first", mode_override="gui")
    r_g2 = sched.submit("gui-second", mode_override="gui")

    await asyncio.gather(*(r._task for r in (r_h1, r_h2, r_h3, r_g1, r_g2) if r._task is not None))

    # Headless tasks ran concurrently (>= 3 at once), while GUI tasks strictly serialized (peak == 1, FIFO)
    assert peak_headless == 3
    assert peak_gui == 1
    assert gui_order == ["gui-first", "gui-second"]
    assert all(r.status == "done" for r in (r_h1, r_h2, r_h3, r_g1, r_g2))

    # Verify individual & global cancellation
    slow = sched.submit("Research long topic", mode_override="headless")
    assert sched.cancel(slow.id) is True
    await asyncio.sleep(0.02)
    assert slow.status == "cancelled"


# --- 2. Blackboard Cross-Task Memory & Planner Prompt Injection --------------


class BlackboardInspectingPlanner:
    name = "bb-inspector"

    def __init__(self) -> None:
        self.seen_blackboards: list[str] = []

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
        milestones_text: str = "",
        blackboard_text: str = "",
    ) -> StepPlan:
        self.seen_blackboards.append(blackboard_text)
        return StepPlan(thought="Read blackboard", status="done", hud_verb="Done", spoken_summary="Done.")


@pytest.mark.asyncio
async def test_blackboard_passes_structured_context_to_subsequent_agent_loop() -> None:
    bb = BlackboardStore()
    bb.put(
        kind="research",
        title="EV Battery Density 2026",
        content="Solid-state cells reached 450 Wh/kg in pilot lines.",
    )
    rt = DotRuntime()
    planner = BlackboardInspectingPlanner()
    loop = AgentLoop(rt, planner, blackboard=bb, headless=True, step_settle_s=0.0, done_hold_s=0.0)
    out = await loop.run_goal("Summarize EV battery research")
    assert out == "done"
    assert len(planner.seen_blackboards) == 1
    assert "450 Wh/kg" in planner.seen_blackboards[0]


# --- 3. Parallel Web Engine HTML + Table Extractor ---------------------------


def test_web_engine_distills_html_and_extracts_tables() -> None:
    raw_html = """
    <html>
      <head><title>Q4 Cloud Benchmarks</title><script>var secret = 123;</script></head>
      <body>
        <nav>Menu links</nav>
        <article>
          <p>Cloud inference throughput improved by 3.2x across major providers during Q4 testing.</p>
          <table>
            <tr><th>Provider</th><th>TokensPerSec</th><th>CostPerM</th></tr>
            <tr><td>Groq</td><td>680</td><td>0.20</td></tr>
            <tr><td>Cerebras</td><td>1100</td><td>0.35</td></tr>
          </table>
        </article>
        <footer>Copyright 2026</footer>
      </body>
    </html>
    """
    parsed = extract_html_readable_and_tables(raw_html, url="https://example.com/bench")
    assert parsed["title"] == "Q4 Cloud Benchmarks"
    assert "3.2x" in parsed["text"]
    assert "var secret" not in parsed["text"]
    assert len(parsed["tables"]) == 1
    assert parsed["tables"][0][0] == ["Provider", "TokensPerSec", "CostPerM"]
    assert parsed["tables"][0][1] == ["Groq", "680", "0.20"]


# --- 4. Office Creators (.docx, .xlsx with =SUM, and .pdf extraction) --------


def test_docx_xlsx_and_pdf_creators_end_to_end(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dot_daemon.os_control.documents.fetch_multi_source_research",
        lambda topic, max_items=6: [
            {"title": "Grid battery installations doubled year-over-year", "source": "Bloomberg", "pub_date": ""},
            {"title": "Solar LCOE fell by 14 percent across utility projects", "source": "IEA", "pub_date": ""},
        ],
    )
    monkeypatch.setattr("dot_daemon.planner.free_providers.configured_free_cloud_endpoints", lambda: [])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    bb = BlackboardStore()

    # 1. PDF Extraction -> Blackboard
    sample_pdf = tmp_path / "quarterly_brief.pdf"
    _write_minimal_text_pdf(sample_pdf, "Revenue grew 42 percent in Q4 driven by enterprise automation.")
    pdf_info = extract_pdf_document(str(sample_pdf), blackboard=bb)
    assert pdf_info["pages"] == 1
    assert "Revenue grew 42 percent" in pdf_info["text"]
    assert bb.latest(kind="pdf_extract") is not None

    # 2. Word Report (.docx) consuming research & Blackboard
    docx_path, doc_title = create_and_open_docx(
        "Quarterly Enterprise Automation",
        output_dir=tmp_path,
        open_file=False,
        blackboard=bb,
    )
    assert docx_path.exists() and docx_path.suffix == ".docx"
    doc = Document(str(docx_path))
    full_docx_txt = "\n".join(p.text for p in doc.paragraphs)
    assert doc_title in full_docx_txt
    assert len(doc.tables) >= 1

    # 3. Excel Spreadsheet (.xlsx) consuming a Blackboard HTML table with automatic =SUM formula
    bb.put(
        kind="table",
        title="Cloud Spend Q4",
        content="Service | Spend",
        metadata={
            "rows": [
                ["Service", "Region", "MonthlySpend"],
                ["Compute", "ap-south-1", "1200"],
                ["Storage", "ap-south-1", "450"],
                ["Inference", "us-east-1", "850"],
            ]
        },
    )
    xlsx_path, nrows, _sheet_title = create_and_open_xlsx(
        "Cloud Spend Q4",
        output_dir=tmp_path,
        open_file=False,
        blackboard=bb,
    )
    assert xlsx_path.exists() and xlsx_path.suffix == ".xlsx"
    assert nrows == 3
    wb = load_workbook(str(xlsx_path), data_only=False)
    ws = wb.active
    assert ws is not None
    assert ws["A1"].value == "Service"
    assert ws["C2"].value == 1200
    assert ws["A5"].value == "Total"
    assert ws["C5"].value == "=SUM(C2:C4)"


# --- 5. macOS Bridges, Safety Tiers, Personal Vault & REST Endpoints ---------


def test_macos_bridges_tiers_personal_profile_and_api_endpoints(tmp_path: Path) -> None:
    # AppleScript escaping & deterministic structure
    script = build_calendar_applescript(
        'Sync "v0.4" Roadmap',
        datetime(2026, 12, 6, 16, 30),
        duration_minutes=45,
        notes="Line 1\nLine 2",
    )
    assert 'Sync \\"v0.4\\" Roadmap' in script
    assert "2700" in script

    # Deterministic Tier 0 / 1 / 2 classification
    assert classify(ActionSpec(kind="web.deep_research", args={"query": "AI"})) == Tier.T0
    assert classify(ActionSpec(kind="pdf.extract_text", args={"query": "invoice"})) == Tier.T0
    assert classify(ActionSpec(kind="contacts.search", args={"query": "Puneet"})) == Tier.T0
    assert classify(ActionSpec(kind="document.create_docx", args={"query": "AI"})) == Tier.T1
    assert classify(ActionSpec(kind="spreadsheet.create_xlsx", args={"query": "Budget"})) == Tier.T1
    assert classify(ActionSpec(kind="calendar.create_event", args={"title": "Standup"})) == Tier.T1
    assert classify(ActionSpec(kind="reminder.create", args={"title": "Pay utility"})) == Tier.T1
    assert classify(ActionSpec(kind="notes.create", args={"title": "Ideas"})) == Tier.T1
    # Arbitrary Apple Shortcuts can perform external writes -> strictly Tier 2 CONFIRM!
    assert classify(ActionSpec(kind="shortcuts.run", args={"name": "Morning Digest"})) == Tier.T2

    # Schema alias normalization + resolve_planned_action
    plan = parse_step_plan_payload(
        '{"thought":"Run shortcut","status":"done","hud_verb":"Running shortcut",'
        '"action":{"kind":"shortcuts.run","shortcut":"Morning Routine"}}'
    )
    assert plan.action is not None and plan.action.shortcut_name == "Morning Routine"
    spec = resolve_planned_action(
        plan.action,
        ScreenState(window=type("W", (), {"app_name": "Finder", "pid": 1, "title": ""})(), screen_width=1440, screen_height=900),
        "Run shortcut",
    )
    assert spec.args["name"] == "Morning Routine"

    # Encrypted personal_facts in AdminVault + prompt_profile_summary + FastAPI endpoints
    vault = _vault(tmp_path)
    mem = AdminBehaviorStore(vault)
    rt = DotRuntime()
    rt._vault = vault  # type: ignore[attr-defined]
    bb = BlackboardStore()
    rt._blackboard = bb  # type: ignore[attr-defined]

    async def quick_runner(goal: str, _src: str, rec: TaskRecord) -> str:
        bb.put(kind="note", title=goal, content="completed in test")
        rec.detail = "done"
        return "done"

    rt._scheduler = TaskScheduler(quick_runner)  # type: ignore[attr-defined]
    app = create_app(runtime=rt)

    with TestClient(app) as client:
        r_prof = client.post("/profile", json={"facts": {"home_station": "New Delhi - NDLS", "role": "Founder"}})
        assert r_prof.status_code == 200
        assert r_prof.json()["facts"]["home_station"] == "New Delhi - NDLS"
        assert "home_station=New Delhi - NDLS" in mem.prompt_profile_summary()

        # Delete a fact by passing empty value
        r_del = client.post("/profile", json={"facts": {"role": ""}})
        assert "role" not in r_del.json()["facts"]

        r_sub = client.post("/tasks/submit", json={"goal": "Make an Excel sheet of Q4 metrics"})
        assert r_sub.status_code == 200
        task_data = r_sub.json()["task"]
        assert task_data["mode"] == "headless"

        r_tasks = client.get("/tasks")
        assert r_tasks.status_code == 200
        assert len(r_tasks.json()["tasks"]) == 1

        r_bb = client.get("/blackboard")
        assert r_bb.status_code == 200

        st = client.get("/status").json()
        assert st["version"] == "0.4.0"
        assert st["personal_fact_count"] == 1

        r_clr = client.delete("/blackboard")
        assert r_clr.status_code == 200
        assert r_clr.json()["items"] == []
