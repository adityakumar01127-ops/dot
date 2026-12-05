"""100% On-Device Speaker Biometric Verification (`WeSpeaker ResNet34-LM` ONNX).

Extracts Kaldi-compatible 80-bin log-Mel filterbanks (with Cepstral Mean
Normalization) in pure NumPy and runs `voxceleb_resnet34_LM.onnx` locally via
ONNX Runtime to produce L2-normalized 256-d voiceprint embeddings.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Callable, Literal, Optional, Sequence

from .vault import AdminVault

log = logging.getLogger(__name__)

WESPEAKER_REPO = "Wespeaker/wespeaker-voxceleb-resnet34-LM"
WESPEAKER_FILE = "voxceleb_resnet34_LM.onnx"

ADMIN_THRESHOLD = 0.64
UNCERTAIN_THRESHOLD = 0.50

SpeakerBand = Literal["admin", "uncertain", "stranger", "unenrolled", "guest"]


@dataclass(frozen=True)
class SpeakerCheck:
    verified: bool
    band: SpeakerBand
    score: float
    matched_admin: Optional[str] = None


def compute_kaldi_fbank_80(samples: Sequence[float], sample_rate: int = 16_000):
    """Pure-NumPy 80-bin log-Mel filterbanks matching Kaldi/WeSpeaker ResNet34."""
    import numpy as np

    wav = np.asarray(samples, dtype=np.float32) * 32768.0
    if len(wav) < 400:
        wav = np.pad(wav, (0, 400 - len(wav)))

    # Dither-free pre-emphasis (0.97)
    wav = np.append(wav[0], wav[1:] - 0.97 * wav[:-1])

    frame_len = 400   # 25 ms @ 16 kHz
    frame_shift = 160  # 10 ms @ 16 kHz
    num_frames = max(1, 1 + (len(wav) - frame_len) // frame_shift)
    idx = np.arange(frame_len)[None, :] + frame_shift * np.arange(num_frames)[:, None]
    idx = np.minimum(idx, len(wav) - 1)
    frames = wav[idx]
    frames = frames - frames.mean(axis=1, keepdims=True)  # remove DC offset

    # Povey window: hann^0.85
    povey = np.power(0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(frame_len) / (frame_len - 1)), 0.85).astype(np.float32)
    frames = frames * povey[None, :]

    spec = np.abs(np.fft.rfft(frames, n=512, axis=1)) ** 2  # [T, 257]

    # 80 Mel triangular filters from 20 Hz to 7600 Hz
    def hz_to_mel(hz):
        return 1127.0 * np.log(1.0 + hz / 700.0)

    def mel_to_hz(mel):
        return 700.0 * (np.exp(mel / 1127.0) - 1.0)

    mel_pts = np.linspace(hz_to_mel(20.0), hz_to_mel(7600.0), 82)
    bins = np.floor((512 + 1) * mel_to_hz(mel_pts) / sample_rate).astype(int)
    fbank = np.zeros((80, 257), dtype=np.float32)
    for m in range(1, 81):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center == left:
            center = left + 1
        if right == center:
            right = center + 1
        for k in range(left, min(center, 257)):
            fbank[m - 1, k] = (k - left) / (center - left)
        for k in range(center, min(right, 257)):
            fbank[m - 1, k] = (right - k) / (right - center)

    feats = np.log(np.maximum(spec @ fbank.T, 1e-10)).astype(np.float32)  # [T, 80]
    # Cepstral Mean Normalization (CMN)
    feats = feats - feats.mean(axis=0, keepdims=True)
    return feats


def l2_normalize(vec: Sequence[float]) -> list[float]:
    import math

    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm < 1e-12:
        return [0.0 for _ in vec]
    return [float(x) / norm for x in vec]


def cosine_sim(a: Sequence[float], b: Sequence[float]) -> float:
    return float(sum(x * y for x, y in zip(a, b)))


class WeSpeakerEmbedder:
    """Loads cached `voxceleb_resnet34_LM.onnx` and extracts 256-d speaker vectors."""

    def __init__(self, model_path: Optional[str] = None) -> None:
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download

        path = model_path or hf_hub_download(WESPEAKER_REPO, WESPEAKER_FILE, local_files_only=False)
        providers = [p for p in ("CoreMLExecutionProvider", "CPUExecutionProvider")
                     if p in ort.get_available_providers()]
        self._session = ort.InferenceSession(path, providers=providers or ["CPUExecutionProvider"])
        self._in_name = self._session.get_inputs()[0].name

    def embed(self, samples: Sequence[float]) -> list[float]:
        import numpy as np

        feats = compute_kaldi_fbank_80(samples)[None, :, :]  # [1, T, 80]
        raw = self._session.run(None, {self._in_name: np.asarray(feats, dtype=np.float32)})[0][0]
        return l2_normalize(raw.tolist())


EmbedFn = Callable[[Sequence[float]], list[float]]


class AdminAuthGate:
    """Deterministic voiceprint + guest-window + PIN/TouchID authorization gate."""

    def __init__(
        self,
        vault: AdminVault,
        embed_fn: Optional[EmbedFn] = None,
        admin_threshold: float = ADMIN_THRESHOLD,
        uncertain_threshold: float = UNCERTAIN_THRESHOLD,
    ) -> None:
        self.vault = vault
        self._embed_fn = embed_fn
        self.admin_threshold = admin_threshold
        self.uncertain_threshold = uncertain_threshold
        self._guest_until: float = 0.0
        self._touchid_verified_until: float = 0.0

    def _get_embedder(self) -> EmbedFn:
        if self._embed_fn is None:
            self._embed_fn = WeSpeakerEmbedder().embed
        return self._embed_fn

    def grant_guest_window(self, minutes: float = 10.0) -> None:
        self._guest_until = time.monotonic() + max(0.0, minutes * 60.0)
        self.vault.record_audit(actor="admin", event="guest_mode_granted", detail=f"{minutes:.1f}m")

    def revoke_guest_window(self) -> None:
        self._guest_until = 0.0
        self._touchid_verified_until = 0.0
        self.vault.record_audit(actor="admin", event="session_locked")

    def mark_owner_authenticated(self, duration_s: float = 180.0) -> None:
        self._touchid_verified_until = time.monotonic() + duration_s
        self.vault.record_audit(actor="admin", event="owner_biometric_or_pin_verified")

    @property
    def is_guest_active(self) -> bool:
        return time.monotonic() < self._guest_until

    @property
    def is_owner_recently_verified(self) -> bool:
        return time.monotonic() < self._touchid_verified_until

    def extract_embedding(self, samples: Sequence[float]) -> list[float]:
        return self._get_embedder()(samples)

    def verify_samples(self, samples: Sequence[float]) -> SpeakerCheck:
        if not self.vault.is_voice_enrolled:
            return SpeakerCheck(verified=True, band="unenrolled", score=1.0)

        emb = self.extract_embedding(samples)
        return self.verify_embedding(emb)

    def verify_embedding(self, emb: Sequence[float]) -> SpeakerCheck:
        profiles = self.vault.all_admin_profiles()
        if not profiles:
            return SpeakerCheck(verified=True, band="unenrolled", score=1.0)

        norm_emb = l2_normalize(emb)
        best_score = -1.0
        best_name: Optional[str] = None
        for prof in profiles:
            enrolled = prof.get("embeddings") or []
            if not enrolled:
                continue
            dim = len(enrolled[0])
            centroid = l2_normalize([sum(e[i] for e in enrolled) / len(enrolled) for i in range(dim)])
            best_single = max(cosine_sim(norm_emb, l2_normalize(e)) for e in enrolled)
            centroid_score = cosine_sim(norm_emb, centroid)
            prof_score = 0.55 * centroid_score + 0.45 * best_single
            if prof_score > best_score:
                best_score = prof_score
                best_name = str(prof.get("name") or "Admin")

        score = best_score if best_score > -1.0 else 0.0
        if score >= self.admin_threshold or self.is_owner_recently_verified:
            return SpeakerCheck(verified=True, band="admin", score=score, matched_admin=best_name)
        if self.is_guest_active:
            return SpeakerCheck(verified=True, band="guest", score=score, matched_admin=best_name)
        if score >= self.uncertain_threshold:
            return SpeakerCheck(verified=False, band="uncertain", score=score, matched_admin=best_name)
        return SpeakerCheck(verified=False, band="stranger", score=score, matched_admin=best_name)
