"""Regression tests for all 5 failures audited from live_trace.jsonl:
1. Fast non-Spotlight file discovery + safe home-scoped `file.read` (T0) & `file.write` (T1)
2. Targeted `app.quit` (T1) so closing one app never blindly sends Cmd+Q to Terminal
3. `clean_reference_query` & evergreen RSS fallback when `when:7d` returns 0 items
4. Prompt compaction in `build_step_prompt()` preventing Groq 429 Request too large
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dot_daemon.os_control.base import ScreenState, UIElement, WindowInfo
from dot_daemon.os_control.macos import MacOSAdapter
from dot_daemon.os_control.presentations import clean_reference_query
from dot_daemon.os_control.research import fetch_recent_topic_snippets
from dot_daemon.planner.agent import resolve_planned_action
from dot_daemon.planner.free_providers import parse_step_plan_payload
from dot_daemon.planner.providers import build_step_prompt
from dot_daemon.safety.tiers import ActionSpec, Tier, classify


def test_file_read_write_and_fast_walk_search_within_home(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    adapter = MacOSAdapter()

    # Write creates nested parent folders cleanly inside home
    wrote = adapter._file_write("~/Dashboard/index.html", "<html><body>India vs China</body></html>")
    assert "wrote" in wrote
    assert (tmp_path / "Dashboard" / "index.html").exists()

    # Fast non-Spotlight walk locates newly created Test/marks.csv
    (tmp_path / "Test").mkdir()
    (tmp_path / "Test" / "marks.csv").write_text("Subject,Score\nMath,88\nPhysics,61\n", encoding="utf-8")
    hits = adapter._fast_walk_matches([tmp_path], "marks.csv", max_depth=3)
    assert any(h.name == "marks.csv" for h in hits)

    read_out = adapter._file_read("~/Test/marks.csv")
    assert "Physics,61" in read_out

    # Path traversal outside home is rejected deterministically
    outside = tmp_path.parent / "dot_outside_evil.txt"
    with pytest.raises(ValueError):
        adapter._file_write(str(outside), "nope")


def test_app_quit_and_file_actions_tiers_and_aliases() -> None:
    assert classify(ActionSpec(kind="file.read", args={"path": "~/Test/marks.csv"})) == Tier.T0
    assert classify(ActionSpec(kind="file.write", args={"path": "~/Dashboard/index.html", "text": "<html/>"})) == Tier.T1
    assert classify(ActionSpec(kind="app.quit", args={"app": "Antigravity"})) == Tier.T1

    quit_plan = parse_step_plan_payload(
        '{"thought":"Quit Antigravity","status":"continue","hud_verb":"Quitting Antigravity",'
        '"action":{"kind":"app.quit","app_name":"Antigravity"}}'
    )
    assert quit_plan.action is not None and quit_plan.action.app == "Antigravity"

    write_plan = parse_step_plan_payload(
        '{"thought":"Write dashboard","status":"done","hud_verb":"Writing HTML",'
        '"action":{"kind":"file.write","path":"~/Dashboard/index.html","content":"<h1>Chart</h1>"}}'
    )
    assert write_plan.action is not None
    spec = resolve_planned_action(
        write_plan.action,
        ScreenState(window=WindowInfo("Safari", 1, "Dashboard"), screen_width=1440, screen_height=900),
        "Writing HTML",
    )
    assert spec.args["path"] == "~/Dashboard/index.html"
    assert spec.args["text"] == "<h1>Chart</h1>"


def test_clean_reference_query_and_rss_evergreen_fallback(monkeypatch) -> None:
    q = clean_reference_query("India population last 10 years World Bank data CSV")
    assert "CSV" not in q and "last 10 years" not in q
    assert "India" in q and "World Bank" in q

    seen_urls: list[str] = []

    def fake_get(url, headers=None, timeout=4.5, follow_redirects=True):
        seen_urls.append(url)
        if "when%3A7d" in url:
            return SimpleNamespace(status_code=200, text="<rss><channel></channel></rss>")
        return SimpleNamespace(
            status_code=200,
            text="<rss><channel><item><title>India population reaches 1.44B</title><source>World Bank</source></item></channel></rss>",
        )

    monkeypatch.setattr("dot_daemon.os_control.research.httpx.get", fake_get)
    items = fetch_recent_topic_snippets("India population World Bank")
    assert len(seen_urls) == 2
    assert len(items) == 1 and "1.44B" in items[0]["title"]


def test_build_step_prompt_compacts_elements_and_blackboard() -> None:
    els = [UIElement(id=i, role="AXButton", label=f"Btn {i}", x=10, y=10, width=20, height=20) for i in range(1, 90)]
    screen = ScreenState(window=WindowInfo("Safari", 1, "Page"), screen_width=1440, screen_height=900, elements=els)
    prompt = build_step_prompt(
        "Click button",
        screen,
        history=[f"step {i}" for i in range(20)],
        conversation_context=[f"turn {i}" for i in range(10)],
        blackboard_text="X" * 3000,
    )
    assert "[45] AXButton 'Btn 45'" in prompt
    assert "[46] AXButton 'Btn 46'" not in prompt
    assert "X" * 950 not in prompt
