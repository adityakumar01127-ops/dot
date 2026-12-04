"""End-to-end unit tests for Personal Admin Agent features:
- Silent Shield voiceprint blocking & Touch ID / PIN secondary unlock
- Guest mode Tier 2 voice-approval block
- Hindi / Hinglish / English wake, confirm, cancel, and stop
- Smart Audio-vs-Text Modality (`voice` vs `INTERACT` `text` vs `both`)
- System, file, clipboard, and Tier-2 shell action routing
"""
import asyncio
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from puni_daemon.modality import choose_modality
from puni_daemon.os_control.null import NullAdapter
from puni_daemon.planner.agent import resolve_planned_action
from puni_daemon.planner.schema import PlannedAction, StepPlan
from puni_daemon.runtime import PuniRuntime
from puni_daemon.safety.tiers import Tier, classify
from puni_daemon.security.speaker_id import AdminAuthGate, l2_normalize
from puni_daemon.security.vault import AdminVault
from puni_daemon.voice_router import VoiceIntentRouter, extract_wake_command


def _mem_key():
    k = AESGCM.generate_key(bit_length=256)
    return lambda _dir: k


class RecordingTTS:
    def __init__(self) -> None:
        self._playing = False
        self.spoken: list[str] = []
        self.last_ended_monotonic = 0.0

    @property
    def is_playing(self) -> bool:
        return self._playing

    async def speak(self, text: str) -> None:
        self.spoken.append(text)

    def cancel(self) -> None:
        self._playing = False


class CustomStepPlanner:
    name = "custom"

    def __init__(self, reply_plan: StepPlan) -> None:
        self.reply_plan = reply_plan
        self.goals: list[str] = []

    async def plan_step(self, goal, screen, history, conversation_context, admin_profile="") -> StepPlan:
        self.goals.append(goal)
        return self.reply_plan


def test_multilingual_wake_extraction():
    assert extract_wake_command("सुनो पुनी, यूट्यूब खोलो") == (True, "यूट्यूब खोलो")
    assert extract_wake_command("Suno Puni Photos kholo aur pehli photo dikhao") == (
        True, "Photos kholo aur pehli photo dikhao"
    )


async def test_silent_shield_blocks_stranger_voice(tmp_path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    admin_vec = l2_normalize([1.0, 0.0, 0.0, 0.0])
    stranger_vec = l2_normalize([0.0, 1.0, 0.0, 0.0])
    vault.save_voice_embeddings([admin_vec])

    current_vec = stranger_vec
    gate = AdminAuthGate(vault, embed_fn=lambda _s: current_vec)
    tts = RecordingTTS()
    rt = PuniRuntime(adapter=NullAdapter(), tts=tts)
    planner = CustomStepPlanner(StepPlan(thought="ok", status="done", hud_verb="Done", spoken_summary="Done"))

    vr = VoiceIntentRouter(
        rt, planner=planner, vault=vault, auth_gate=gate,
        samples_provider=lambda: [0.1] * 16000, followup_window_s=0.2,
    )

    await vr.on_transcript("Hey Puni, open WhatsApp and read my messages", True, 0.95)
    await asyncio.sleep(0.05)

    assert planner.goals == []
    assert tts.spoken == []  # Silent Shield: zero noise!
    assert rt.hud.state == "DORMANT"
    assert rt.hud.snapshot.locked is True
    assert "voice_rejected" in vault.audit_path.read_text()


async def test_uncertain_voice_unlocks_with_pin_and_resumes_goal(tmp_path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    vault.set_pin("7391")
    admin_vec = l2_normalize([1.0, 0.0, 0.0, 0.0])
    uncertain_vec = l2_normalize([0.55, 0.835, 0.0, 0.0])  # cosine ~0.55
    vault.save_voice_embeddings([admin_vec])

    gate = AdminAuthGate(vault, embed_fn=lambda _s: uncertain_vec)
    rt = PuniRuntime(adapter=NullAdapter(), tts=RecordingTTS())
    planner = CustomStepPlanner(StepPlan(thought="ok", status="done", hud_verb="Done", spoken_summary="Opened Notes"))

    vr = VoiceIntentRouter(
        rt, planner=planner, vault=vault, auth_gate=gate,
        samples_provider=lambda: [0.1] * 16000, followup_window_s=0.1,
    )
    vr.agent.done_hold_s = 0.01

    await vr.on_transcript("Hey Puni, Notes kholo", True, 0.92)
    await asyncio.sleep(0.03)
    assert planner.goals == []
    assert rt.hud.state == "INTERACT"
    assert rt.hud.snapshot.attention is True

    # Wrong PIN rejected
    await vr.on_user_input("1111", "typed")
    assert planner.goals == []

    # Correct PIN unlocks and resumes the buffered Hinglish command!
    await vr.on_user_input("7391", "typed")
    await asyncio.sleep(0.06)
    assert planner.goals == ["Notes kholo"]


async def test_guest_mode_cannot_voice_confirm_tier2(tmp_path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    admin_vec = l2_normalize([1.0, 0.0, 0.0, 0.0])
    guest_vec = l2_normalize([0.0, 1.0, 0.0, 0.0])
    vault.save_voice_embeddings([admin_vec])

    active_vec = admin_vec
    gate = AdminAuthGate(vault, embed_fn=lambda _s: active_vec)
    gate.grant_guest_window(5.0)
    adapter = NullAdapter()
    rt = PuniRuntime(adapter=adapter, gate_timeout_s=5.0)
    vr = VoiceIntentRouter(
        rt, planner=CustomStepPlanner(StepPlan(thought="ok", status="done", hud_verb="Done")),
        vault=vault, auth_gate=gate, samples_provider=lambda: [0.1] * 16000,
    )

    await vr.on_transcript("Hey Puni, delete test file", True, 0.95)
    await asyncio.sleep(0.05)
    assert rt.hud.state == "CONFIRM"

    # Switch speaker to guest -> "haan confirm" MUST be blocked on Tier 2!
    active_vec = guest_vec
    await vr.on_transcript("Haan kar do", True, 0.95)
    await asyncio.sleep(0.05)
    assert rt.hud.state == "CONFIRM"
    assert adapter.performed == []

    # Switch back to Admin voice -> Hindi "हाँ कर दो" approves!
    active_vec = admin_vec
    await vr.on_transcript("हाँ कर दो", True, 0.98)
    await asyncio.sleep(0.05)
    assert len(adapter.performed) == 1


async def test_smart_modality_typed_stays_silent_and_ask_admin_uses_both():
    assert choose_modality(
        input_source="typed", spoken_summary="Found 2 files", detail_message="/Users/a/1.pdf\n/Users/a/2.pdf"
    ) == "text"
    assert choose_modality(
        input_source="voice", spoken_summary="Kaunsa app kholun?", detail_message="Choose YouTube target:",
        choices=["Desktop App", "Safari"], needs_attention=True,
    ) == "both"
    assert choose_modality(
        input_source="voice", spoken_summary="Photos khol diya.", detail_message=None
    ) == "voice"

    # Verify typed input via VoiceIntentRouter never invokes TTS and leaves INTERACT open
    tts = RecordingTTS()
    rt = PuniRuntime(adapter=NullAdapter(), tts=tts)
    plan = StepPlan(
        thought="Found downloaded file",
        status="done",
        hud_verb="Found file",
        spoken_summary="Here is the file.",
        detail_message="/Users/adityakumar/Downloads/puni_antigravity_starter_kit.md",
    )
    vr = VoiceIntentRouter(rt, planner=CustomStepPlanner(plan), followup_window_s=0.2)
    await rt.handle_frame('{"jsonrpc":"2.0","method":"agent.user_input","params":{"text":"starter kit file kahan hai","source":"typed"}}')
    await asyncio.sleep(0.06)
    assert tts.spoken == []
    assert rt.hud.state == "INTERACT"
    assert "starter_kit.md" in (rt.hud.snapshot.message or "")


def test_new_device_tools_tier_classification():
    screen = NullAdapter().observe_screen()
    s_search = resolve_planned_action(PlannedAction(kind="file.search", file_query="starter"), screen, "Search")
    s_vol = resolve_planned_action(PlannedAction(kind="system.control", system_command="volume_set", system_value=40), screen, "Volume")
    s_shell = resolve_planned_action(PlannedAction(kind="shell.exec", shell_command="ls -la"), screen, "Shell")

    assert classify(s_search) is Tier.T0
    assert classify(s_vol) is Tier.T1
    assert classify(s_shell) is Tier.T2


def test_whisper_hallucination_and_vad_onset_filters():
    from puni_daemon.audio.stt import clean_whisper_output
    from puni_daemon.audio.vad import VadGate

    # Collapse repetitive loop + reject phantom "Thank you." silence on low confidence
    assert clean_whisper_output("Hey, hey, hey, hey, hey, hey, hey, hey, hey, hey", 0.7, 3.0) == ""
    assert clean_whisper_output("Thank you.", 0.35, 1.5) == ""
    assert clean_whisper_output("Hey Puni, Photos kholo", 0.85, 1.8) == "Hey Puni, Photos kholo"

    # min_speech_ms=80 rejects single-frame 20ms clicks while firing cleanly at 80ms
    g = VadGate(start_threshold=0.45, end_threshold=0.28, hangover_ms=650, min_speech_ms=80)
    assert g.process(0.8) is None
    assert g.process(0.1) is None  # click ended -> reset
    for _ in range(3):
        assert g.process(0.8) is None
    assert g.process(0.8) == "speech_start"


def test_gemini_planner_failover_cooldown():
    from puni_daemon.planner.providers import GeminiPlanner

    p = GeminiPlanner(model="gemini-4-hydrogen", api_key="test")
    assert p._candidate_models()[0] == "gemini-4-hydrogen"
    p._cooldown_until["gemini-4-hydrogen"] = 1e12
    cands = p._candidate_models()
    assert cands[0] == "gemini-3.5-flash-lite"
    assert "gemini-4-hydrogen" not in cands
