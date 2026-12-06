"""Unit & integration tests for Dot's Human Neural TTS, voice presets, and speech humanizer."""
from __future__ import annotations

from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from dot_daemon.app import create_app
from dot_daemon.audio.tts import (
    VOICE_PRESETS,
    EdgeNeuralTTS,
    ElevenLabsTTS,
    GeminiGenerativeTTS,
    HumanHybridTTS,
    humanize_for_speech,
    resolve_voice_preset,
)
from dot_daemon.runtime import DotRuntime
from dot_daemon.security.vault import AdminVault


def _vault(tmp_path: Path) -> AdminVault:
    key = AESGCM.generate_key(bit_length=256)
    return AdminVault(vault_dir=tmp_path, key_provider=lambda _d: key)


def test_humanize_for_speech_removes_bot_phrasing_and_markdown() -> None:
    raw = (
        "I have successfully created your **AI Growth** PPTX at "
        "/Users/adityakumar/Downloads/AI-Growth.pptx — see https://example.com #AI"
    )
    cleaned = humanize_for_speech(raw)
    assert "I have successfully" not in cleaned
    assert "**" not in cleaned
    assert "https://" not in cleaned
    assert "/Users/" not in cleaned
    assert "presentation" in cleaned
    assert "your Downloads folder" in cleaned


def test_voice_preset_resolution_and_bilingual_voice_selection() -> None:
    assert resolve_voice_preset("in").id == "gemini_kore"
    assert resolve_voice_preset("us").id == "gemini_aoede"
    assert resolve_voice_preset("prabhat_in").id == "gemini_puck"
    assert resolve_voice_preset("unknown_id").id == "gemini_kore"
    assert resolve_voice_preset("elevenlabs_aria").engine == "elevenlabs"
    assert resolve_voice_preset("gemini_kore").engine == "gemini"
    assert len(VOICE_PRESETS) >= 10

    edge = EdgeNeuralTTS()
    neerja = VOICE_PRESETS["neerja_in"]
    assert edge._pick_voice("All set — your report is ready.", neerja) == "en-IN-NeerjaExpressiveNeural"
    assert edge._pick_voice("Haan, report ban gaya hai.", neerja) == "hi-IN-SwaraNeural"
    assert edge._pick_voice("सब तैयार है।", neerja) == "hi-IN-SwaraNeural"

    ava = VOICE_PRESETS["ava_multi"]
    assert edge._pick_voice("Haan, all set!", ava) == "en-US-AvaMultilingualNeural"


def test_generative_tts_models_and_key_lookup(monkeypatch) -> None:
    assert GeminiGenerativeTTS.MODELS == ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    assert GeminiGenerativeTTS()._get_api_key() == "test-gemini-key"

    hybrid = HumanHybridTTS(persona_provider=lambda: "gemini_kore")
    assert isinstance(hybrid._gemini, GeminiGenerativeTTS)
    assert isinstance(hybrid._eleven, ElevenLabsTTS)


def test_voice_settings_and_test_endpoints(tmp_path: Path) -> None:
    rt = DotRuntime()
    vault = _vault(tmp_path)
    rt._vault = vault  # type: ignore[attr-defined]
    rt.tts = HumanHybridTTS(persona_provider=lambda: vault.load().voice_persona)
    app = create_app(runtime=rt)

    with TestClient(app) as client:
        r_get = client.get("/settings/voice")
        assert r_get.status_code == 200
        assert r_get.json()["voice_persona"] == "gemini_kore"
        assert len(r_get.json()["presets"]) >= 10

        r_set = client.post("/settings/voice", json={"voice_persona": "gemini_puck"})
        assert r_set.status_code == 200
        assert r_set.json()["voice_persona"] == "gemini_puck"
        assert vault.load().voice_persona == "gemini_puck"

        r_test = client.post("/voice/test", json={"voice_persona": "gemini_aoede"})
        assert r_test.status_code == 200
        assert r_test.json()["voice_persona"] == "gemini_aoede"
        assert r_test.json()["spoken"]
