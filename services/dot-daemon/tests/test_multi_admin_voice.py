"""Tests for Multi-Admin Encrypted Voice Vault, Pre-STT Admin-Only Filter, and Studio Voice API."""
from __future__ import annotations

from pathlib import Path
from typing import AsyncIterator

from fastapi.testclient import TestClient

from dot_daemon.app import create_app
from dot_daemon.audio.barge_in import BargeInController
from dot_daemon.audio.pipeline import VoicePipeline
from dot_daemon.audio.vad import VadGate
from dot_daemon.os_control.null import NullAdapter
from dot_daemon.runtime import DotRuntime
from dot_daemon.security.speaker_id import AdminAuthGate
from dot_daemon.security.vault import AdminVault


def _fixed_key(_dir: Path) -> bytes:
    return b"\x42" * 32


def test_multi_admin_vault_and_auth_gate_verification(tmp_path: Path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_fixed_key)
    assert vault.is_voice_enrolled is False

    a1 = vault.add_admin_profile(name="Aditya", embeddings=[[1.0, 0.0, 0.0, 0.0]])
    a2 = vault.add_admin_profile(name="Priya", embeddings=[[0.0, 1.0, 0.0, 0.0]])
    assert vault.is_voice_enrolled is True

    public = vault.list_admins_public()
    assert len(public) == 2
    assert {p["name"] for p in public} == {"Aditya", "Priya"}
    assert all("embeddings" not in p for p in public)  # Never expose raw vectors

    gate = AdminAuthGate(vault)
    chk1 = gate.verify_embedding([0.99, 0.05, 0.0, 0.0])
    assert chk1.verified is True and chk1.band == "admin" and chk1.matched_admin == "Aditya"

    chk2 = gate.verify_embedding([0.05, 0.99, 0.0, 0.0])
    assert chk2.verified is True and chk2.band == "admin" and chk2.matched_admin == "Priya"

    chk_stranger = gate.verify_embedding([0.0, 0.0, 1.0, 0.0])
    assert chk_stranger.verified is False and chk_stranger.band == "stranger"

    # Removing one admin keeps the second admin active
    assert vault.remove_admin_profile(a1["id"]) is True
    assert len(vault.list_admins_public()) == 1
    assert gate.verify_embedding([0.99, 0.05, 0.0, 0.0]).band == "stranger"
    assert gate.verify_embedding([0.05, 0.99, 0.0, 0.0]).band == "admin"
    assert vault.remove_admin_profile(a2["id"]) is True
    assert vault.is_voice_enrolled is False


async def test_pre_stt_filter_blocks_stranger_before_whisper_runs():
    class FakeSource:
        async def frames(self) -> AsyncIterator[list[float]]:
            # 6 speech frames + 20 silence frames -> triggers speech_start then speech_end
            for _ in range(6):
                yield [0.2] * 320
            for _ in range(20):
                yield [0.0] * 320

    stt_calls = 0

    class CountingSTT:
        name = "fake-stt"

        def transcribe(self, samples):
            nonlocal stt_calls
            stt_calls += 1
            return "hello", 0.9

    transcripts: list[str] = []

    async def on_t(text, is_final, conf):
        transcripts.append(text)

    barge = BargeInController(tts=None, clear_os_queue=lambda: None, get_state=lambda: "DORMANT", set_state=lambda s: _noop())
    gate = VadGate(start_threshold=0.5, end_threshold=0.3, hangover_ms=60, min_speech_ms=40)

    # 1. Pre-STT filter rejects stranger/YouTube audio -> STT is NEVER called!
    pipe_block = VoicePipeline(
        FakeSource(),
        prob=lambda f: 0.9 if f[0] > 0.1 else 0.0,
        stt=CountingSTT(),
        barge_in=barge,
        on_transcript=on_t,
        gate=gate,
        pre_stt_filter=lambda _samples: False,
    )
    await pipe_block.run()
    assert stt_calls == 0
    assert transcripts == []

    # 2. Pre-STT filter accepts Admin -> STT runs normally!
    gate2 = VadGate(start_threshold=0.5, end_threshold=0.3, hangover_ms=60, min_speech_ms=40)
    pipe_allow = VoicePipeline(
        FakeSource(),
        prob=lambda f: 0.9 if f[0] > 0.1 else 0.0,
        stt=CountingSTT(),
        barge_in=barge,
        on_transcript=on_t,
        gate=gate2,
        pre_stt_filter=lambda _samples: True,
    )
    await pipe_allow.run()
    assert stt_calls == 1
    assert transcripts == ["hello"]


async def _noop() -> None:
    return None


def test_studio_voice_admin_endpoints(tmp_path: Path):
    rt = DotRuntime(adapter=NullAdapter())
    vault = AdminVault(vault_dir=tmp_path, key_provider=_fixed_key)
    a1 = vault.add_admin_profile(name="Aditya", embeddings=[[1.0, 0.0]])
    rt._vault = vault  # type: ignore[attr-defined]

    client = TestClient(create_app(runtime=rt))
    r_list = client.get("/voice/admins")
    assert r_list.status_code == 200
    assert r_list.json()["enrolled"] is True
    assert r_list.json()["admins"][0]["name"] == "Aditya"

    r_status = client.get("/status")
    assert r_status.json()["admin_count"] == 1
    assert r_status.json()["voice_enrolled"] is True

    r_del = client.delete(f"/voice/admins/{a1['id']}")
    assert r_del.status_code == 200
    assert r_del.json()["admins"] == []


def test_enroll_capture_accepts_json_body_without_422(tmp_path: Path, monkeypatch):
    import sys
    import types
    import numpy as np

    rt = DotRuntime(adapter=NullAdapter())
    vault = AdminVault(vault_dir=tmp_path, key_provider=_fixed_key)
    gate = AdminAuthGate(vault, embed_fn=lambda _s: [1.0, 0.0, 0.0, 0.0])
    rt._vault = vault  # type: ignore[attr-defined]
    rt._auth_gate = gate  # type: ignore[attr-defined]

    fake_sd = types.SimpleNamespace(
        rec=lambda frames, **kw: np.full((frames, 1), 0.1, dtype=np.float32),
        wait=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    client = TestClient(create_app(runtime=rt))
    for expected_step in (1, 2, 3):
        resp = client.post(
            "/voice/enroll/capture",
            json={"name": "Aditya", "duration_s": 1.5, "reset": expected_step == 1},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["step"] == expected_step
        assert data["done"] is (expected_step == 3)

    assert vault.is_voice_enrolled is True
    assert vault.list_admins_public()[0]["name"] == "Aditya"
