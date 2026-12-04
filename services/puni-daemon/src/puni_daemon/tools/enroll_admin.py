"""30-second CLI wizard to enroll the Admin's voiceprint + optional 4-6 digit PIN.

    uv run python -m puni_daemon.tools.enroll_admin
"""
from __future__ import annotations

import asyncio
import getpass
import sys

from ..audio.base import SAMPLE_RATE
from ..audio.capture import MicSource
from ..security.speaker_id import WeSpeakerEmbedder, cosine_sim
from ..security.touch_id import verify_device_owner
from ..security.vault import AdminVault

PROMPTS = [
    "1/4 (English):  “Hey Puni, open YouTube and search for music.”",
    "2/4 (English):  “Hey Puni, select the first photo and check my schedule.”",
    "3/4 (Hinglish): “Hey Puni, Photos kholo aur kal wali photo dikhao.”",
    "4/4 (Hindi/En): “Hey Puni, mera system sirf mere aawaz se chalna chahiye.”",
]


async def _record_seconds(seconds: float = 3.5) -> list[float]:
    src = MicSource()
    target_frames = int(seconds * 1000 // 20)
    samples: list[float] = []
    count = 0
    try:
        async for frame in src.frames():
            samples.extend(float(x) for x in frame)
            count += 1
            if count >= target_frames:
                break
    finally:
        await src.close()
    return samples


async def enroll() -> int:
    vault = AdminVault()
    print("=== Puni Admin Security & Voice Biometric Enrollment ===")
    if vault.is_voice_enrolled:
        print("Existing Admin voiceprint detected — verifying macOS owner via Touch ID / password…")
        if not await verify_device_owner("Re-enroll Puni Admin Voiceprint"):
            print("Owner verification cancelled. Aborting.", file=sys.stderr)
            return 1

    print("Loading on-device WeSpeaker ResNet34 voiceprint model…")
    embedder = WeSpeakerEmbedder()
    embeddings: list[list[float]] = []

    for prompt in PROMPTS:
        input(f"\nPress ENTER, then speak clearly for ~3.5 seconds:\n  {prompt} ")
        print("  ● Recording 3.5s @ 16 kHz… speak now!")
        wav = await _record_seconds(3.5)
        emb = embedder.embed(wav)
        embeddings.append(emb)
        print(f"  ✓ Captured ({len(wav) / SAMPLE_RATE:.1f}s)")

    # Pairwise self-consistency check
    pairs = [
        cosine_sim(embeddings[i], embeddings[j])
        for i in range(len(embeddings))
        for j in range(i + 1, len(embeddings))
    ]
    avg_self = sum(pairs) / len(pairs)
    print(f"\nVoiceprint self-consistency cosine similarity: {avg_self:.3f}")
    if avg_self < 0.45:
        print("Warning: background noise was high; consider re-running in a quieter room.", file=sys.stderr)

    vault.save_voice_embeddings(embeddings)
    vault.record_audit(actor="admin", event="voice_enrolled", speaker_score=avg_self, detail="4 phrases")

    pin = getpass.getpass("\nOptional: Set a 4–6 digit Admin fallback PIN (or press ENTER to skip): ").strip()
    if pin:
        vault.set_pin(pin)
        vault.record_audit(actor="admin", event="pin_configured")
        print("✓ Encrypted Admin PIN saved.")

    print(f"\n✓ Admin voiceprint encrypted and sealed in {vault.vault_path}")
    print("Only your voice (or Touch ID / PIN) can command Puni now.")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(enroll()))


if __name__ == "__main__":
    main()
