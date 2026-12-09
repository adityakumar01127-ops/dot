"""Structured output schema for Dot's screen-watching, multilingual personal agent."""
from __future__ import annotations

import copy
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

ActionKind = Literal[
    "app.open",
    "app.quit",
    "url.open",
    "web.search",
    "web.deep_research",
    "web.extract_page",
    "media.play",
    "content.research_draft",
    "social.compose",
    "presentation.create",
    "document.create_docx",
    "spreadsheet.create_xlsx",
    "pdf.extract_text",
    "mail.triage",
    "watchdog.create",
    "watchdog.list",
    "watchdog.delete",
    "vault.autofill",
    "vault.save_fact",
    "calendar.create_event",
    "reminder.create",
    "notes.create",
    "contacts.search",
    "shortcuts.run",
    "browser.play_first",
    "browser.switch_tab",
    "browser.dom_click",
    "browser.dom_type",
    "browser.select_autocomplete",
    "photos.select_first",
    "photos.share",
    "click",
    "double_click",
    "right_click",
    "type.text",
    "key.press",
    "scroll",
    "wait",
    "file.search",
    "file.read",
    "file.write",
    "file.open",
    "file.reveal",
    "clipboard.read",
    "clipboard.write",
    "system.status",
    "system.control",
    "system.open_settings",
    "shell.exec",
]


class PlannedAction(BaseModel):
    kind: ActionKind = Field(description="OS action primitive to execute.")
    app: Optional[str] = Field(
        default=None,
        description="Application name for app.open (e.g. 'YouTube', 'Photos', 'Spotify', 'Safari'). Prefer app.open over url.open unless a web URL is explicitly needed.",
    )
    url: Optional[str] = Field(default=None, description="https:// URL for url.open.")
    search_site: Optional[str] = Field(default=None, description="Site for web.search / media.play: 'youtube' or 'google'.")
    search_query: Optional[str] = Field(default=None, description="Search query for web.search or media.play (e.g. 'MrBeast', 'Godzilla').")
    sort_recent: Optional[bool] = Field(
        default=False,
        description="For media.play: set true when the Admin asks for the recent/latest/new/newest video or upload.",
    )
    target_platform: Optional[str] = Field(
        default=None,
        description="For content.research_draft or social.compose: 'linkedin', 'x', 'twitter', or 'email'.",
    )
    slide_count: Optional[int] = Field(
        default=None,
        description="For presentation.create: total number of slides (2..10, default 4; honor explicit requests like '2 page' -> 2).",
    )
    tab_query: Optional[str] = Field(
        default=None,
        description="For browser.switch_tab: browser tab title or keyword (e.g. 'Claude', 'Cloud Code', 'IRCTC').",
    )
    event_start_iso: Optional[str] = Field(
        default=None,
        description="ISO-8601 local start datetime for calendar.create_event (e.g. '2026-12-06T16:00:00').",
    )
    duration_minutes: Optional[int] = Field(
        default=None,
        description="Duration in minutes for calendar.create_event (default 60).",
    )
    shortcut_name: Optional[str] = Field(
        default=None,
        description="Installed macOS Shortcut name for shortcuts.run.",
    )
    share_method: Optional[str] = Field(default=None, description="Share destination for photos.share (e.g. 'airdrop', 'messages').")
    settings_pane: Optional[str] = Field(default=None, description="For system.open_settings: 'screen_recording', 'accessibility', or 'microphone'.")
    element_id: Optional[int] = Field(
        default=None,
        description="Integer [id] from the Accessibility Tree list when the target element is listed.",
    )
    x_norm: Optional[int] = Field(
        default=None,
        ge=0,
        le=1000,
        description="Horizontal screen coordinate normalized 0..1000 (0=left, 1000=right) from the screenshot when element_id is unavailable.",
    )
    y_norm: Optional[int] = Field(
        default=None,
        ge=0,
        le=1000,
        description="Vertical screen coordinate normalized 0..1000 (0=top, 1000=bottom) from the screenshot when element_id is unavailable.",
    )
    target_label: Optional[str] = Field(
        default=None,
        description="Short human label of the UI target (e.g. 'Search input', 'Photo 1', 'Share button', 'Send').",
    )
    text: Optional[str] = Field(default=None, description="Text to type or copy to clipboard.")
    select_option: Optional[str] = Field(
        default=None,
        description="For browser.select_autocomplete: full or partial dropdown option text/code to pick after typing `text` (e.g. 'PATNA JN - PNBE', 'NEW DELHI - NDLS').",
    )
    clear_before_typing: Optional[bool] = Field(
        default=False, description="Select-all and delete existing text before typing."
    )
    submit_after_typing: Optional[bool] = Field(
        default=False, description="Press Return after typing (use true for search bars and prompts)."
    )
    key: Optional[str] = Field(
        default=None,
        description="Key name when kind == 'key.press' (e.g. 'return', 'escape', 'tab', 'space', 'backspace', 'up', 'down', 'left', 'right', 'f', 'k', 'l', '/').",
    )
    modifiers: Optional[list[str]] = Field(
        default=None,
        description="Optional modifier list for key.press: 'cmd', 'shift', 'alt', 'ctrl'.",
    )
    scroll_dy: Optional[int] = Field(
        default=None,
        description="Vertical scroll lines when kind == 'scroll' (negative = scroll down, positive = scroll up).",
    )
    wait_seconds: Optional[float] = Field(
        default=None, description="Seconds to wait (0.5..4.0) when kind == 'wait'."
    )
    file_query: Optional[str] = Field(
        default=None, description="Filename/keyword for file.search across Downloads/Desktop/Documents."
    )
    file_path: Optional[str] = Field(
        default=None, description="Path inside the user's home folder for file.open or file.reveal."
    )
    system_command: Optional[str] = Field(
        default=None,
        description="For system.control: 'volume_set', 'volume_up', 'volume_down', 'mute', 'unmute', 'play_pause', 'next_track', 'prev_track', 'dark_mode_toggle', 'fullscreen', 'minimize'.",
    )
    system_value: Optional[int] = Field(
        default=None, description="Integer value (0..100) when system_command == 'volume_set'."
    )
    shell_command: Optional[str] = Field(
        default=None, description="Shell command for shell.exec (Tier 2 — requires explicit Admin confirmation)."
    )
    interval_minutes: Optional[int] = Field(
        default=None, description="Check interval in minutes for watchdog.create (e.g. 15)."
    )
    draft_replies: Optional[bool] = Field(
        default=True, description="For mail.triage: generate suggested batch reply drafts."
    )
    fact_key: Optional[str] = Field(
        default=None, description="Personal profile key for vault.save_fact (e.g. 'full_name', 'email', 'phone', 'dob', 'college', 'pan_number')."
    )
    require_confirmation: Optional[bool] = Field(
        default=False,
        description="Set true if this step deletes files/photos, sends an external message/email/post, runs shell commands, enters a password, or submits a payment.",
    )


class StepPlan(BaseModel):
    thought: str = Field(
        description="Concise observation of the active window/screenshot and why the chosen step moves toward the Admin's goal."
    )
    status: Literal["continue", "done", "ask_admin", "cannot_complete"] = Field(
        description="'continue' to execute `action` and inspect updated screen; 'done' ONLY once the screen confirms completion; 'ask_admin' when needing Admin clarification, login/OTP, or choice; 'cannot_complete' if blocked."
    )
    hud_verb: str = Field(
        description="2-5 word live status for the 180px HUD pill (e.g. 'Opening YouTube', 'Searching Godzilla', 'Selecting photo')."
    )
    spoken_summary: Optional[str] = Field(
        default=None,
        description="Short, natural 1-sentence voice response (<= 18 words) in the Admin's language (English, Hinglish, or हिंदी) when status is 'done', 'ask_admin', or 'cannot_complete'. Omit long URLs/paths here.",
    )
    detail_message: Optional[str] = Field(
        default=None,
        description="Optional structured text shown in the 320x190 INTERACT card (use for file paths, URLs, lists, answers, or disambiguation questions).",
    )
    choices: Optional[list[str]] = Field(
        default=None,
        description="Up to 4 short clickable/speakable option chips (<= 32 chars each) when status == 'ask_admin'.",
    )
    needs_attention: Optional[bool] = Field(
        default=False,
        description="True when the screen shows a login wall, 2FA/OTP, CAPTCHA (never solve CAPTCHAs—hand off to Admin!), or requires Admin decision.",
    )
    learned_preference: Optional[str] = Field(
        default=None,
        description="If the Admin stated a lasting personal preference or correction (e.g. 'Always open YouTube desktop app'), summarize it in one short sentence to remember.",
    )
    completed_milestone: Optional[int] = Field(
        default=None,
        description="1-based milestone number completed by or verified on this step (if milestones are listed).",
    )
    self_check: Optional[str] = Field(
        default=None,
        description="On step 2+: 1-sentence check verifying whether the previous step's expected outcome actually occurred on screen (or naming the mismatch).",
    )
    expected_outcome: Optional[str] = Field(
        default=None,
        description="Concrete visual/UI state expected on screen right after `action` executes (e.g. 'To field displays PATNA JN - PNBE', 'Opera window is frontmost').",
    )
    action: Optional[PlannedAction] = Field(
        default=None, description="Single primary action when status == 'continue' (omit if `actions` batch is set).",
    )
    actions: Optional[list[PlannedAction]] = Field(
        default=None,
        description="Optional fast batch of up to 4 safe actions executed sequentially in ONE step (e.g. select From + To + Click Search, or pick Size + Add to Cart). Each sub-action still passes deterministic Tier 0/1/2 safety checks.",
    )


def inline_json_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """Return a JSON schema with all $defs/$ref inlined for universal VLM compatibility."""
    raw = copy.deepcopy(model_cls.model_json_schema())
    defs = raw.pop("$defs", {})

    def deref(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                ref_name = str(node["$ref"]).rsplit("/", 1)[-1]
                merged = copy.deepcopy(defs.get(ref_name, {}))
                for k, v in node.items():
                    if k != "$ref":
                        merged[k] = v
                return deref(merged)
            return {k: deref(v) for k, v in node.items()}
        if isinstance(node, list):
            return [deref(x) for x in node]
        return node

    return deref(raw)
