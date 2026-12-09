"""Admin Behavioral Memory: learns preferred apps, language mix, and corrections."""
from __future__ import annotations

import re

from .vault import AdminVault

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_MARKERS = frozenset({
    "kholo", "karo", "kar", "do", "mein", "pe", "par", "aur", "wali", "wala",
    "bhejo", "dikhao", "chala", "band", "ruko", "haan", "nahi", "mera", "meri", "isko", "usko",
})


def detect_language_style(text: str) -> str:
    """Classify utterance into 'hi' (Devanagari), 'hinglish' (Romanized Hindi+En), or 'en'."""
    if _DEVANAGARI_RE.search(text):
        return "hi"
    words = {w.lower() for w in re.findall(r"[A-Za-z]+", text)}
    if len(words & _HINGLISH_MARKERS) >= 1:
        return "hinglish"
    return "en"


class AdminBehaviorStore:
    def __init__(self, vault: AdminVault) -> None:
        self.vault = vault
        self.last_detected_style: str = "en"

    def observe_utterance(self, text: str) -> str:
        style = detect_language_style(text)
        self.last_detected_style = style
        return style

    def record_app_preference(self, alias: str, resolved_app: str) -> None:
        d = self.vault.load()
        key = alias.strip().lower()
        if key and resolved_app and d.preferred_apps.get(key) != resolved_app:
            d.preferred_apps[key] = resolved_app
            self.vault.save(d)

    def add_note(self, note: str) -> None:
        cleaned = note.strip()[:160]
        if not cleaned:
            return
        d = self.vault.load()
        if cleaned not in d.notes:
            d.notes.append(cleaned)
            d.notes = d.notes[-20:]
            self.vault.save(d)

    def prompt_profile_summary(self) -> str:
        d = self.vault.load()
        lang_pref = d.preferred_language if d.preferred_language != "auto" else self.last_detected_style
        lines = [
            f"- Admin current language style: {lang_pref} (mirror this language/tone naturally in `spoken_summary` and questions).",
        ]
        if d.preferred_apps:
            pairs = ", ".join(f"{k} -> {v}" for k, v in list(d.preferred_apps.items())[:10])
            lines.append(f"- Admin preferred desktop apps: {pairs}")
        if d.personal_facts:
            facts = "; ".join(f"{k}={v}" for k, v in list(d.personal_facts.items())[:25])
            lines.append(f"- Admin encrypted Vault personal facts (`~/.dot/vault.enc`): {facts}")
        if d.notes:
            for n in d.notes[-5:]:
                lines.append(f"- Habit/Preference: {n}")
        return "\n".join(lines)
