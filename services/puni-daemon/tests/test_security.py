"""Unit tests for AdminVault (AES-256-GCM + PIN + audit scrubbing), Speaker Biometrics,
and AdminBehaviorStore.
"""
import json
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest

from puni_daemon.security.memory import AdminBehaviorStore, detect_language_style
from puni_daemon.security.speaker_id import AdminAuthGate, compute_kaldi_fbank_80, l2_normalize
from puni_daemon.security.vault import AdminVault


def _mem_key():
    k = AESGCM.generate_key(bit_length=256)
    return lambda _dir: k


def test_vault_aes_gcm_roundtrip_and_tamper_rejection(tmp_path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    vault.set_pin("4829")
    vault.save_voice_embeddings([[1.0, 0.0, 0.0], [0.98, 0.2, 0.0]])

    # Fresh instance with same key decrypts cleanly
    v2 = AdminVault(vault_dir=tmp_path, key_provider=vault._key_provider)
    assert v2.is_voice_enrolled
    assert v2.verify_pin("4829") is True
    assert v2.verify_pin("0000") is False

    # Wrong key fails AES-GCM authentication tag
    wrong = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    with pytest.raises(InvalidTag):
        wrong.load()


def test_audit_log_scrubs_secrets(tmp_path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    vault.record_audit(
        actor="stranger",
        event="voice_rejected",
        speaker_score=0.21,
        detail="Attempted key AIzaSyB1234567890123456789012345 and pin=9988",
    )
    line = json.loads(vault.audit_path.read_text().strip())
    assert "AIza" not in line["detail"]
    assert "9988" not in line["detail"]
    assert "[REDACTED]" in line["detail"]


def test_kaldi_fbank_80_shape_and_cmn():
    import math

    # 1.2s of synthetic 220 Hz voiced tone @ 16 kHz
    samples = [0.25 * math.sin(2 * math.pi * 220 * i / 16000) for i in range(19200)]
    feats = compute_kaldi_fbank_80(samples)
    assert feats.shape[1] == 80
    assert feats.shape[0] > 100
    # Cepstral Mean Normalization ensures near-zero column mean
    assert abs(float(feats.mean())) < 1e-4


def test_speaker_gate_admin_uncertain_stranger_and_guest(tmp_path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    admin_vec = l2_normalize([1.0, 0.0, 0.0, 0.0])
    vault.save_voice_embeddings([admin_vec])

    gate = AdminAuthGate(vault, embed_fn=lambda _s: admin_vec)

    # 1. Enrolled Admin voice passes
    chk_admin = gate.verify_embedding([0.96, 0.28, 0.0, 0.0])
    assert chk_admin.verified is True and chk_admin.band == "admin"

    # 2. Orthogonal stranger voice is hard-blocked
    chk_stranger = gate.verify_embedding([0.0, 1.0, 0.0, 0.0])
    assert chk_stranger.verified is False and chk_stranger.band == "stranger"

    # 3. Uncertain band (cosine ~0.55) requires secondary TouchID/PIN
    chk_uncertain = gate.verify_embedding([0.55, 0.835, 0.0, 0.0])
    assert chk_uncertain.verified is False and chk_uncertain.band == "uncertain"

    # 4. Owner TouchID/PIN authentication unlocks uncertain speaker
    gate.mark_owner_authenticated(duration_s=30.0)
    assert gate.verify_embedding([0.55, 0.835, 0.0, 0.0]).verified is True

    # 5. Revoking locks immediately; explicit guest mode allows guest band
    gate.revoke_guest_window()
    assert gate.verify_embedding([0.0, 1.0, 0.0, 0.0]).verified is False
    gate.grant_guest_window(minutes=5.0)
    chk_guest = gate.verify_embedding([0.0, 1.0, 0.0, 0.0])
    assert chk_guest.verified is True and chk_guest.band == "guest"


def test_behavior_store_detects_hindi_hinglish_and_english(tmp_path):
    vault = AdminVault(vault_dir=tmp_path, key_provider=_mem_key())
    mem = AdminBehaviorStore(vault)

    assert detect_language_style("Open Safari and search weather") == "en"
    assert detect_language_style("Photos kholo aur kal wali photo dikhao") == "hinglish"
    assert detect_language_style("यूट्यूब खोलो") == "hi"

    mem.observe_utterance("YouTube kholo")
    mem.record_app_preference("youtube", "/Users/admin/Applications/YouTube.app")
    summary = mem.prompt_profile_summary()
    assert "hinglish" in summary
    assert "YouTube.app" in summary
