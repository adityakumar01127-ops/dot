"""Deterministic Tier 0/1/2 classifier. No LLM is ever consulted here.

Unknown action kinds fail closed to Tier 2.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Optional


class Tier(IntEnum):
    T0 = 0  # auto: read-only / navigation / waiting
    T1 = 1  # reversible UI interaction
    T2 = 2  # mandatory human gate


TIER0_KINDS = frozenset({
    "tree.inspect", "screen.observe", "scroll", "window.focus", "media.control",
    "window.active", "wait", "file.search", "file.read", "clipboard.read", "system.status",
    "content.research_draft", "browser.switch_tab", "web.deep_research",
    "web.extract_page", "pdf.extract_text", "contacts.search", "mail.triage", "watchdog.list",
})
TIER1_KINDS = frozenset({
    "type.text", "app.open", "app.quit", "url.open", "web.search", "media.play", "social.compose",
    "presentation.create", "document.create_docx", "spreadsheet.create_xlsx",
    "calendar.create_event", "reminder.create", "notes.create",
    "watchdog.create", "watchdog.delete", "vault.autofill", "vault.save_fact",
    "click", "double_click", "right_click",
    "key.press", "file.open", "file.reveal", "file.write", "clipboard.write", "system.control",
    "system.open_settings", "browser.play_first", "browser.dom_click", "browser.dom_type",
    "browser.select_autocomplete",
    "photos.select_first", "photos.share",
})
TIER2_KINDS = frozenset({
    "file.delete", "file.overwrite", "message.send", "email.send", "shell.exec",
    "network.write", "payment", "password.type", "shortcuts.run",
})

TIER2_LABEL_RE = re.compile(
    r"\b(delet(?:e|ing)|remov(?:e|ing)|trash(?:ing)?|eras(?:e|ing)|send(?:ing)?|submit(?:ting)?|"
    r"post(?:ing)?|publish(?:ing)?|pay(?:ing|ment)?|checkout|purchas(?:e|ing)|buy(?:ing)?|"
    r"place\s+(?:your\s+)?order|proceed\s+to\s+pay|make\s+payment|complete\s+booking|"
    r"request\s+(?:uber|ride|cab)|book\s+now|upi|netbanking|credit\s+card|debit\s+card|"
    r"transfer(?:ring)?|sudo|format|uninstall(?:ing)?|empty\s+trash|confirm\s+order|bhej(?:na|o| raha)?)\b",
    re.IGNORECASE,
)
SECURE_ROLES = frozenset({"AXSecureTextField", "password", "PasswordBox", "secure_text"})
SHELL_ESCALATION_RE = re.compile(r"\b(sudo|rm\s+-rf?|curl|wget|scp|ssh|mkfs|dd)\b")
DESTRUCTIVE_KEYS = frozenset({"backspace", "delete", "forwarddelete"})


@dataclass(frozen=True)
class ActionSpec:
    kind: str
    target_label: Optional[str] = None
    target_role: Optional[str] = None
    text: Optional[str] = None
    args: dict[str, Any] = field(default_factory=dict)
    action_id: str = field(default_factory=lambda: f"act-{uuid.uuid4().hex[:12]}")

    def summary(self) -> str:
        bits = [self.kind]
        if self.target_label:
            bits.append(f"“{self.target_label}”")
        if self.args.get("path"):
            bits.append(str(self.args["path"]))
        # never echo text typed into secure fields
        if self.text and self.target_role not in SECURE_ROLES and self.kind != "password.type":
            bits.append(f"“{self.text[:60]}”")
        return " ".join(bits)[:200]


def classify(action: ActionSpec) -> Tier:
    if action.args.get("require_confirmation") is True:
        return Tier.T2
    if action.kind in TIER2_KINDS:
        return Tier.T2
    if action.target_role in SECURE_ROLES:
        return Tier.T2
    if action.target_label and TIER2_LABEL_RE.search(action.target_label):
        return Tier.T2
    if action.kind == "vault.autofill":
        if action.args.get("contains_sensitive") or (
            action.target_label and re.search(r"\b(pan|passport|aadhaar|aadhar|ssn|tax|bank)\b", action.target_label, re.IGNORECASE)
        ):
            return Tier.T2
    if action.text and action.kind == "type.text" and SHELL_ESCALATION_RE.search(action.text):
        return Tier.T2
    # Cmd+Backspace / Cmd+Delete moves files or photos to Trash on macOS
    if action.kind == "key.press":
        key = str(action.args.get("key", "")).lower()
        mods = {str(m).lower() for m in (action.args.get("modifiers") or [])}
        if key in DESTRUCTIVE_KEYS and ("cmd" in mods or "command" in mods or "super" in mods):
            return Tier.T2
    if action.kind in TIER1_KINDS:
        return Tier.T1
    if action.kind in TIER0_KINDS:
        return Tier.T0
    return Tier.T2  # fail closed
