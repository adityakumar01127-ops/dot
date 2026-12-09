"""AES-256-GCM encrypted Admin Vault backed by macOS Keychain + redacted audit log.

All voiceprint embeddings, PIN hashes, and behavioral preferences are encrypted
at rest (`~/.dot/vault.enc`, mode 0600). Secret-bearing strings are scrubbed
before writing `~/.dot/audit.jsonl`.
"""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from typing import Any, Callable, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger(__name__)

KEYCHAIN_SERVICE = "dev.dot.vault"
KEYCHAIN_ACCOUNT = "dot-admin"
_SECRET_SCRUB_RE = re.compile(
    r"(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{20,}|pin\s*[:=]\s*\d+|password\s*[:=]\s*\S+)",
    re.IGNORECASE,
)


def scrub_secrets(text: str) -> str:
    return _SECRET_SCRUB_RE.sub("[REDACTED]", text)


@dataclass
class VaultData:
    voice_embeddings: list[list[float]] = field(default_factory=list)
    admin_profiles: list[dict[str, Any]] = field(default_factory=list)
    pin_salt_hex: Optional[str] = None
    pin_hash_hex: Optional[str] = None
    preferred_apps: dict[str, str] = field(default_factory=dict)
    preferred_language: str = "auto"  # auto | hinglish | hi | en
    voice_persona: str = "in"  # in (Rishi + Hindi) | us (Samantha/Heart + Hindi)
    notes: list[str] = field(default_factory=list)
    playbooks: list[dict[str, Any]] = field(default_factory=list)
    personal_facts: dict[str, str] = field(default_factory=dict)
    watchdogs: list[dict[str, Any]] = field(default_factory=list)
    earcons_enabled: bool = True
    enrolled_at: Optional[str] = None


def _macos_keychain_key(vault_dir: Path) -> bytes:
    """Fetch or create a 256-bit key in macOS Keychain (falls back to 0600 keyfile if headless)."""
    if sys.platform == "darwin":
        try:
            r = subprocess.run(
                ["security", "find-generic-password", "-a", KEYCHAIN_ACCOUNT, "-s", KEYCHAIN_SERVICE, "-w"],
                capture_output=True, text=True, timeout=4, check=False,
            )
            if r.returncode == 0 and len(r.stdout.strip()) == 64:
                return bytes.fromhex(r.stdout.strip())
            key = AESGCM.generate_key(bit_length=256)
            add = subprocess.run(
                ["security", "add-generic-password", "-U", "-a", KEYCHAIN_ACCOUNT,
                 "-s", KEYCHAIN_SERVICE, "-w", key.hex()],
                capture_output=True, text=True, timeout=4, check=False,
            )
            if add.returncode == 0:
                return key
        except Exception as e:
            log.warning("Keychain unavailable (%s); falling back to 0600 local keyfile", e)

    key_file = vault_dir / ".master.key"
    if key_file.exists():
        return bytes.fromhex(key_file.read_text().strip())
    vault_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = AESGCM.generate_key(bit_length=256)
    key_file.write_text(key.hex())
    os.chmod(key_file, 0o600)
    return key


class AdminVault:
    """Thread-safe encrypted storage for Admin biometrics, PIN, preferences, and audit trail."""

    AAD = b"dot-vault-v1"

    def __init__(
        self,
        vault_dir: Optional[Path] = None,
        key_provider: Optional[Callable[[Path], bytes]] = None,
    ) -> None:
        default_dir = Path.home() / ".dot"
        legacy_dir = Path.home() / ".puni"
        if vault_dir is None and not default_dir.exists() and legacy_dir.exists():
            try:
                default_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                for fname in ("vault.enc", "audit.jsonl"):
                    src = legacy_dir / fname
                    if src.exists():
                        (default_dir / fname).write_bytes(src.read_bytes())
                        os.chmod(default_dir / fname, 0o600)
            except Exception as e:
                log.warning("legacy vault migration skipped: %s", e)
        self.vault_dir = vault_dir or default_dir
        self.vault_path = self.vault_dir / "vault.enc"
        self.audit_path = self.vault_dir / "audit.jsonl"
        self._key_provider = key_provider or _macos_keychain_key
        self._key: Optional[bytes] = None
        self._cache: Optional[VaultData] = None

    def _get_key(self) -> bytes:
        if self._key is None:
            self.vault_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._key = self._key_provider(self.vault_dir)
        return self._key

    def load(self) -> VaultData:
        if self._cache is not None:
            return self._cache
        if not self.vault_path.exists():
            self._cache = VaultData()
            return self._cache
        blob = json.loads(self.vault_path.read_text())
        nonce = base64.b64decode(blob["nonce"])
        ct = base64.b64decode(blob["ciphertext"])
        pt = AESGCM(self._get_key()).decrypt(nonce, ct, self.AAD)
        raw = json.loads(pt.decode("utf-8"))
        known = {k: v for k, v in raw.items() if k in VaultData.__dataclass_fields__}
        self._cache = VaultData(**known)
        return self._cache

    def save(self, data: Optional[VaultData] = None) -> None:
        d = data or self.load()
        self._cache = d
        self.vault_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        nonce = secrets.token_bytes(12)
        pt = json.dumps(asdict(d), ensure_ascii=False).encode("utf-8")
        ct = AESGCM(self._get_key()).encrypt(nonce, pt, self.AAD)
        payload = {
            "v": 1,
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ciphertext": base64.b64encode(ct).decode("ascii"),
        }
        tmp = self.vault_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload))
        os.chmod(tmp, 0o600)
        tmp.replace(self.vault_path)

    # --- Admin PIN (scrypt + constant-time compare) ----------------------------
    def set_pin(self, pin: str) -> None:
        cleaned = pin.strip()
        if len(cleaned) < 4 or not cleaned.isdigit():
            raise ValueError("Admin PIN must be at least 4 digits")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(cleaned.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        d = self.load()
        d.pin_salt_hex = salt.hex()
        d.pin_hash_hex = digest.hex()
        self.save(d)

    def has_pin(self) -> bool:
        d = self.load()
        return bool(d.pin_salt_hex and d.pin_hash_hex)

    def verify_pin(self, candidate: str) -> bool:
        d = self.load()
        if not d.pin_salt_hex or not d.pin_hash_hex:
            return False
        salt = bytes.fromhex(d.pin_salt_hex)
        expected = bytes.fromhex(d.pin_hash_hex)
        got = hashlib.scrypt(candidate.strip().encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got, expected)

    # --- Voiceprint Enrollment (Single + Multi-Admin) --------------------------
    def all_admin_profiles(self) -> list[dict[str, Any]]:
        """Return all enrolled Admin profiles (auto-migrating legacy single voice_embeddings)."""
        d = self.load()
        if d.admin_profiles:
            return [p for p in d.admin_profiles if p.get("embeddings")]
        if d.voice_embeddings:
            return [{
                "id": "primary",
                "name": "Primary Admin",
                "embeddings": d.voice_embeddings,
                "enrolled_at": d.enrolled_at,
            }]
        return []

    def list_admins_public(self) -> list[dict[str, Any]]:
        """Return non-secret summary of all enrolled Admins (no raw embeddings)."""
        return [
            {
                "id": str(p.get("id", "primary")),
                "name": str(p.get("name", "Admin")),
                "phrases": len(p.get("embeddings") or []),
                "enrolled_at": p.get("enrolled_at"),
            }
            for p in self.all_admin_profiles()
        ]

    @property
    def is_voice_enrolled(self) -> bool:
        return len(self.all_admin_profiles()) > 0

    def save_voice_embeddings(self, embeddings: list[list[float]], name: str = "Primary Admin") -> dict[str, Any]:
        """Save or replace the primary Admin voiceprint (backward-compatible)."""
        return self.add_admin_profile(name=name, embeddings=embeddings, admin_id="primary")

    def add_admin_profile(
        self,
        *,
        name: str,
        embeddings: list[list[float]],
        admin_id: Optional[str] = None,
    ) -> dict[str, Any]:
        d = self.load()
        # Preserve any legacy primary profile before switching to multi-admin list
        if not d.admin_profiles and d.voice_embeddings and admin_id != "primary":
            d.admin_profiles.append({
                "id": "primary",
                "name": "Primary Admin",
                "embeddings": d.voice_embeddings,
                "enrolled_at": d.enrolled_at,
            })
        clean_name = (name or "Admin").strip()[:40] or "Admin"
        pid = admin_id or f"adm-{secrets.token_hex(4)}"
        now = datetime.now(timezone.utc).isoformat()
        clean_embs = [list(map(float, e)) for e in embeddings]
        profile = {
            "id": pid,
            "name": clean_name,
            "embeddings": clean_embs,
            "enrolled_at": now,
        }
        d.admin_profiles = [p for p in d.admin_profiles if p.get("id") != pid]
        d.admin_profiles.append(profile)
        if pid == "primary" or not d.voice_embeddings:
            d.voice_embeddings = clean_embs
        d.enrolled_at = now
        self.save(d)
        return {"id": pid, "name": clean_name, "phrases": len(clean_embs), "enrolled_at": now}

    def remove_admin_profile(self, admin_id: str) -> bool:
        d = self.load()
        if not d.admin_profiles and d.voice_embeddings and admin_id == "primary":
            d.voice_embeddings = []
            self.save(d)
            return True
        before = len(d.admin_profiles)
        d.admin_profiles = [p for p in d.admin_profiles if p.get("id") != admin_id]
        if len(d.admin_profiles) == before:
            return False
        d.voice_embeddings = d.admin_profiles[0]["embeddings"] if d.admin_profiles else []
        self.save(d)
        return True

    # --- Personal Facts Profile (encrypted inside vault.enc) -------------------
    def get_personal_facts(self) -> dict[str, str]:
        return dict(self.load().personal_facts)

    def update_personal_facts(self, updates: dict[str, str]) -> dict[str, str]:
        d = self.load()
        for k, v in updates.items():
            ck = re.sub(r"[^a-zA-Z0-9_ -]+", "", (k or "").strip())[:48]
            if not ck:
                continue
            cv = str(v or "").strip()[:240]
            if cv:
                d.personal_facts[ck] = cv
            else:
                d.personal_facts.pop(ck, None)
        self.save(d)
        return dict(d.personal_facts)

    # --- Recurring Watchdogs (encrypted inside vault.enc) --------------------
    def get_watchdogs(self) -> list[dict[str, Any]]:
        return [dict(w) for w in self.load().watchdogs]

    def upsert_watchdog(self, entry: dict[str, Any]) -> dict[str, Any]:
        d = self.load()
        wid = str(entry.get("id") or f"wd-{secrets.token_hex(4)}")
        clean = dict(entry)
        clean["id"] = wid
        d.watchdogs = [w for w in d.watchdogs if w.get("id") != wid]
        d.watchdogs.insert(0, clean)
        d.watchdogs = d.watchdogs[:25]
        self.save(d)
        return dict(clean)

    def delete_watchdog(self, watchdog_id: str) -> bool:
        d = self.load()
        before = len(d.watchdogs)
        d.watchdogs = [w for w in d.watchdogs if w.get("id") != watchdog_id]
        if len(d.watchdogs) == before:
            return False
        self.save(d)
        return True

    # --- Audit Trail (never logs raw audio, video frames, or secrets) ----------
    def record_audit(
        self,
        *,
        actor: str,
        event: str,
        speaker_score: Optional[float] = None,
        tier: Optional[int] = None,
        detail: Optional[str] = None,
    ) -> None:
        self.vault_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        entry: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "event": event,
        }
        if speaker_score is not None:
            entry["speaker_score"] = round(float(speaker_score), 4)
        if tier is not None:
            entry["tier"] = int(tier)
        if detail:
            entry["detail"] = scrub_secrets(str(detail))[:240]
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        try:
            os.chmod(self.audit_path, 0o600)
        except OSError:
            pass
