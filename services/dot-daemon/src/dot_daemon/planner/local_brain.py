"""Zero-API deterministic local OS & AX-Tree fallback brain.

Handles common English, Hinglish, and Hindi device/browser/media/AX actions
locally in <20ms without spending cloud quota — acting both as the safety net
when free-tier cloud APIs hit 429/503 and as an offline skill engine.
"""
from __future__ import annotations

import difflib
import re
from typing import Optional

from ..os_control.base import ScreenState, UIElement
from .schema import PlannedAction, StepPlan

_SITE_URLS: dict[str, str] = {
    "netflix": "https://www.netflix.com",
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com",
    "reddit": "https://www.reddit.com",
    "amazon": "https://www.amazon.in",
    "whatsapp web": "https://web.whatsapp.com",
}

_SEARCH_SITE_RE = re.compile(
    r"(?:open\s+(youtube|google)[\s,]+(?:and\s+)?(?:search|type|find|play)?\s*|search\s+(?:on\s+)?(youtube|google)\s+(?:for\s+)?)(.+)",
    re.IGNORECASE,
)
_SEARCH_ON_SITE_RE = re.compile(
    r"(?:search|find|type)\s+(.+?)\s+(?:on|in)\s+(youtube|google)\b",
    re.IGNORECASE,
)
_PLAY_FIRST_RE = re.compile(
    r"(?:play\s+(?:the\s+)?(?:first|1st|top)\s+video|pehla\s+video\s+(?:chalao|play)|first\s+video\s+play)",
    re.IGNORECASE,
)
_PHOTO_FIRST_RE = re.compile(
    r"(?:select\s+(?:the\s+)?(?:first|1st|latest|recent)\s+photo|pehli\s+photo\s+(?:select|dikhao))",
    re.IGNORECASE,
)
_PHOTO_SHARE_RE = re.compile(
    r"(?:share.*?\b(airdrop|eardrop|messages|mail)\b|\b(airdrop|eardrop)\s+karo\b)",
    re.IGNORECASE,
)
_OPEN_CMD_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start|kholo)\s+(.+?)(?:\s+app|\s+website|\s+kholo)?$",
    re.IGNORECASE,
)
_KHOLO_SUFFIX_RE = re.compile(r"^(.+?)\s+(?:kholo|open\s+karo|chalu\s+karo)$", re.IGNORECASE)
_CLICK_TARGET_RE = re.compile(
    r"^(?:click|tap|press|select|open|go\s+to|go\s+inside)\s+(?:on\s+|the\s+)?(.+?)(?:\s+(?:section|profile|button|tab|link|option))?$",
    re.IGNORECASE,
)
_TYPE_TEXT_RE = re.compile(r"^(?:type|likho|write|enter)\s+(.+)$", re.IGNORECASE)
_FILE_SEARCH_RE = re.compile(
    r"^(?:find|search|locate)\s+(?:file|folder|document)\s+(.+?)$|^(.+?)\s+(?:file\s+)?kahan\s+hai$",
    re.IGNORECASE,
)
_VOL_PCT_RE = re.compile(r"\bvolume\s+(?:to\s+)?(\d{1,3})\s*%?", re.IGNORECASE)

_CLICK_ROLES = frozenset({"AXButton", "AXLink", "AXMenuItem", "AXCell", "AXCheckBox", "AXRadioButton", "AXImage", "AXTabGroup"})


def _consonants(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum() and ch not in "aeiou")


def match_ax_element(target: str, elements: list[UIElement]) -> Optional[UIElement]:
    """Match spoken target labels or STT approximations (e.g. 'ADT' -> 'Aditya') against live AX elements."""
    query = re.sub(r"[^\w\s]", "", target).strip().lower()
    if not query or not elements:
        return None
    q_cons = _consonants(query)

    best_score = 0.0
    best_el: Optional[UIElement] = None
    for el in elements:
        label = (el.label or "").strip()
        if not label:
            continue
        low = label.lower()
        score = 0.0
        if low == query:
            score = 1.0
        elif query in low or low in query:
            score = 0.86
        else:
            ratio = difflib.SequenceMatcher(None, query, low).ratio()
            l_cons = _consonants(low)
            if len(q_cons) >= 2 and l_cons.startswith(q_cons):
                score = max(ratio, 0.78)
            else:
                score = ratio
        if el.role in _CLICK_ROLES:
            score += 0.05
        if score > best_score:
            best_score = score
            best_el = el
    return best_el if best_score >= 0.62 else None


def plan_locally(goal: str, screen: ScreenState, history: list[str]) -> Optional[StepPlan]:
    """Return a valid StepPlan for deterministic local OS/AX intents, or None if generative AI is needed."""
    clean = goal.strip()
    lower = clean.lower()
    if not clean:
        return None

    # Step 2+ completion for deterministic single-action sequences
    if history:
        last = history[-1]
        if "-> ok" in last:
            verb = last.split("[", 1)[0].strip() or "Done"
            return StepPlan(
                thought=f"Local deterministic step completed: {last}",
                status="done",
                hud_verb=verb[:32],
                spoken_summary=f"{verb}.",
            )
        return None

    if "screen recording" in lower or "screen settings" in lower:
        return StepPlan(
            thought="Open Screen Recording privacy pane locally.",
            status="continue",
            hud_verb="Opening Screen Settings",
            action=PlannedAction(kind="system.open_settings", settings_pane="screen_recording"),
        )

    m_s1 = _SEARCH_SITE_RE.match(clean)
    if m_s1:
        site = (m_s1.group(1) or m_s1.group(2) or "youtube").lower()
        query = re.sub(r"^(?:and\s+)?(?:search|type|find)\s+", "", m_s1.group(3), flags=re.IGNORECASE).strip()
        if query:
            return StepPlan(
                thought=f"Run direct web.search on {site} for {query!r}.",
                status="continue",
                hud_verb=f"Searching {site.title()}",
                action=PlannedAction(kind="web.search", search_site=site, search_query=query),
            )

    m_s2 = _SEARCH_ON_SITE_RE.search(clean)
    if m_s2:
        query, site = m_s2.group(1).strip(), m_s2.group(2).lower()
        return StepPlan(
            thought=f"Run direct web.search on {site} for {query!r}.",
            status="continue",
            hud_verb=f"Searching {site.title()}",
            action=PlannedAction(kind="web.search", search_site=site, search_query=query),
        )

    if _PLAY_FIRST_RE.search(clean):
        return StepPlan(
            thought="Play first video result in active browser.",
            status="continue",
            hud_verb="Playing first video",
            action=PlannedAction(kind="browser.play_first"),
        )

    if _PHOTO_FIRST_RE.search(clean):
        return StepPlan(
            thought="Open Photos and select first photo locally.",
            status="continue",
            hud_verb="Selecting first photo",
            action=PlannedAction(kind="photos.select_first"),
        )

    m_share = _PHOTO_SHARE_RE.search(clean)
    if m_share:
        raw_method = (m_share.group(1) or m_share.group(2) or "airdrop").lower()
        method = "airdrop" if raw_method in {"airdrop", "eardrop"} else raw_method
        return StepPlan(
            thought=f"Open Photos Share sheet for {method}.",
            status="continue",
            hud_verb=f"Sharing via {method.title()}",
            action=PlannedAction(kind="photos.share", share_method=method),
        )

    m_file = _FILE_SEARCH_RE.match(clean)
    if m_file:
        q = (m_file.group(1) or m_file.group(2) or "").strip()
        if q:
            return StepPlan(
                thought=f"Search local files for {q!r}.",
                status="continue",
                hud_verb="Searching files",
                action=PlannedAction(kind="file.search", file_query=q),
            )

    if "volume up" in lower or "louder" in lower or "aawaz badhao" in lower:
        return StepPlan(
            thought="Increase system volume.",
            status="continue",
            hud_verb="Volume Up",
            action=PlannedAction(kind="system.control", system_command="volume_up"),
        )
    if "volume down" in lower or "quieter" in lower or "aawaz kam" in lower:
        return StepPlan(
            thought="Decrease system volume.",
            status="continue",
            hud_verb="Volume Down",
            action=PlannedAction(kind="system.control", system_command="volume_down"),
        )
    m_vol = _VOL_PCT_RE.search(lower)
    if m_vol:
        pct = max(0, min(int(m_vol.group(1)), 100))
        return StepPlan(
            thought=f"Set volume to {pct}%.",
            status="continue",
            hud_verb=f"Volume {pct}%",
            action=PlannedAction(kind="system.control", system_command="volume_set", system_value=pct),
        )
    if any(k in lower for k in ("dark mode", "light mode")):
        return StepPlan(
            thought="Toggle macOS dark mode.",
            status="continue",
            hud_verb="Toggling Dark Mode",
            action=PlannedAction(kind="system.control", system_command="dark_mode_toggle"),
        )
    if any(k in lower for k in ("battery status", "system status", "how much battery", "kitni battery")):
        return StepPlan(
            thought="Read macOS system/battery status.",
            status="continue",
            hud_verb="Checking status",
            action=PlannedAction(kind="system.status"),
        )
    if lower in {"scroll down", "neeche scroll karo", "niche scroll karo"}:
        return StepPlan(
            thought="Scroll down.",
            status="continue",
            hud_verb="Scrolling down",
            action=PlannedAction(kind="scroll", scroll_dy=-6),
        )
    if lower in {"scroll up", "upar scroll karo", "uppar scroll karo"}:
        return StepPlan(
            thought="Scroll up.",
            status="continue",
            hud_verb="Scrolling up",
            action=PlannedAction(kind="scroll", scroll_dy=6),
        )
    if lower in {"new tab", "open new tab"}:
        return StepPlan(
            thought="Open a new browser tab.",
            status="continue",
            hud_verb="New Tab",
            action=PlannedAction(kind="key.press", key="t", modifiers=["cmd"]),
        )
    if lower in {"reload", "refresh", "reload page", "refresh page"}:
        return StepPlan(
            thought="Reload current page.",
            status="continue",
            hud_verb="Reloading",
            action=PlannedAction(kind="key.press", key="r", modifiers=["cmd"]),
        )
    if lower in {"go back", "back"}:
        return StepPlan(
            thought="Navigate back.",
            status="continue",
            hud_verb="Going back",
            action=PlannedAction(kind="key.press", key="[", modifiers=["cmd"]),
        )

    m_type = _TYPE_TEXT_RE.match(clean)
    if m_type:
        txt = m_type.group(1).strip()
        if txt:
            return StepPlan(
                thought=f"Type {txt!r} into active field.",
                status="continue",
                hud_verb="Typing text",
                action=PlannedAction(kind="type.text", text=txt, submit_after_typing=True),
            )

    # Check live AX tree first when the command references a section/button/profile name
    m_click = _CLICK_TARGET_RE.match(clean)
    if m_click:
        target = m_click.group(1).strip()
        el = match_ax_element(target, screen.elements)
        if el is not None:
            return StepPlan(
                thought=f"Matched live AX element [{el.id}] {el.label!r} for {target!r}.",
                status="continue",
                hud_verb=f"Clicking {el.label[:20]}",
                action=PlannedAction(kind="click", element_id=el.id, target_label=el.label),
            )

    m_open = _OPEN_CMD_RE.match(clean) or _KHOLO_SUFFIX_RE.match(clean)
    if m_open:
        target = m_open.group(1).strip()
        t_low = target.lower()
        # Avoid intercepting complex multi-clause requests like "open Safari and log into bank"
        if " and " not in t_low and " aur " not in t_low and len(t_low.split()) <= 3:
            if t_low in _SITE_URLS:
                return StepPlan(
                    thought=f"Open {t_low} URL directly.",
                    status="continue",
                    hud_verb=f"Opening {target.title()}",
                    action=PlannedAction(kind="url.open", url=_SITE_URLS[t_low]),
                )
            return StepPlan(
                thought=f"Open application {target!r} locally.",
                status="continue",
                hud_verb=f"Opening {target}",
                action=PlannedAction(kind="app.open", app=target),
            )

    return None


class LocalRulePlanner:
    """Offline zero-quota fallback planner backed by deterministic OS + AX rules."""

    name = "local-skill"

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
    ) -> Optional[StepPlan]:
        return plan_locally(goal, screen, history)
