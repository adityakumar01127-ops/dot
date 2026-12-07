"""System 2: Zero-Latency Expectation vs. Reality Semantic Verifier (< 1ms).

Catches semantic failures that fool raw pixel-diff (`changed=True`):
1. Newly appeared `DOMAlert` / server error banners (`504 Gateway Timeout`, `Unable to perform`, `Invalid`, `Session expired`).
2. Wrong input/dropdown values after typing or autocomplete (e.g. `SKP - VISAKHAPATNAM` instead of `Patna`).
3. Failed app foreground transitions (`app.open('Opera')` left `System Settings` active).
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional

from ..os_control.base import ScreenState, UIElement
from ..safety.tiers import SECURE_ROLES, ActionSpec

_ERROR_BANNER_RE = re.compile(
    r"\b(504\s+gateway\s+timeout|502\s+bad\s+gateway|503\s+service\s+unavailable|"
    r"unable\s+to\s+perform\s+this\s+transaction|http\s+failure\s+response|"
    r"session\s+expired|something\s+went\s+wrong|connection\s+timed\s+out|"
    r"invalid\s+(?:station|city|date|input|credentials)|please\s+select\s+valid)\b",
    re.IGNORECASE,
)

_APP_MATCH_ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("google chrome", "chrome"),
    "google chrome": ("google chrome", "chrome"),
    "vscode": ("visual studio code", "code"),
    "vs code": ("visual studio code", "code"),
    "settings": ("system settings", "system preferences"),
    "system settings": ("system settings", "system preferences"),
    "apple music": ("music",),
}


@dataclass(frozen=True)
class RealityCheckResult:
    matched: bool
    reason: str = ""
    is_error_alert: bool = False


def _alert_texts(screen: Optional[ScreenState]) -> set[str]:
    if screen is None:
        return set()
    out: set[str] = set()
    for el in screen.elements:
        lbl = (el.label or "").strip()
        if not lbl:
            continue
        if el.role == "DOMAlert" or _ERROR_BANNER_RE.search(lbl):
            out.add(lbl[:120])
    return out


def _find_target_input(screen: ScreenState, spec: ActionSpec) -> Optional[UIElement]:
    dom_id = spec.args.get("dom_id")
    if dom_id is not None:
        for el in screen.elements:
            if el.dom_id == int(dom_id) and el.role in {"DOMInput", "AXTextField", "AXSearchField", "AXComboBox", "AXTextArea"}:
                return el
    x = spec.args.get("x")
    y = spec.args.get("y")
    if x is not None and y is not None:
        ix, iy = int(x), int(y)
        best: Optional[UIElement] = None
        best_d = 38
        for el in screen.elements:
            if el.role not in {"DOMInput", "AXTextField", "AXSearchField", "AXComboBox", "AXTextArea"}:
                continue
            d = abs(el.x - ix) + abs(el.y - iy)
            if d <= best_d:
                best_d = d
                best = el
        return best
    return None


class SemanticVerifier:
    """Compares what an action expected to accomplish against live `ScreenState` reality."""

    def verify(
        self,
        *,
        prev_spec: ActionSpec,
        prev_expected_outcome: Optional[str],
        prev_screen: Optional[ScreenState],
        curr_screen: ScreenState,
    ) -> RealityCheckResult:
        # 1. Check for newly appeared error alerts / 504 banners (catches changed=True false positives!)
        before_alerts = _alert_texts(prev_screen)
        after_alerts = _alert_texts(curr_screen)
        new_alerts = after_alerts - before_alerts
        for alert in new_alerts:
            if _ERROR_BANNER_RE.search(alert):
                return RealityCheckResult(
                    matched=False,
                    reason=f"Error alert appeared on screen: {alert!r}",
                    is_error_alert=True,
                )

        # 2. Verify app.open actually brought the requested application to foreground
        if prev_spec.kind == "app.open":
            req_app = str(prev_spec.args.get("app") or "").strip().lower()
            cur_app = (curr_screen.window.app_name or "").strip().lower()
            if req_app and cur_app:
                accepted = _APP_MATCH_ALIASES.get(req_app, (req_app,))
                first_tok = req_app.split()[0]
                if not any(a in cur_app or cur_app in a for a in accepted) and first_tok not in cur_app:
                    return RealityCheckResult(
                        matched=False,
                        reason=f"Expected active app {req_app!r}, but foreground app is still {curr_screen.window.app_name!r}",
                    )

        # 3. Verify typed / autocomplete input value matches intended text (never inspect passwords!)
        if (
            prev_spec.kind in {"type.text", "browser.dom_type", "browser.select_autocomplete"}
            and prev_spec.target_role not in SECURE_ROLES
            and not prev_spec.args.get("submit")
        ):
            intended = str(prev_spec.args.get("select_option") or prev_spec.text or "").strip()
            if len(intended) >= 2:
                target_el = _find_target_input(curr_screen, prev_spec)
                if target_el is not None and target_el.value is not None:
                    actual_val = target_el.value.strip()
                    if actual_val:
                        int_tokens = [t for t in re.split(r"[^a-z0-9]+", intended.lower()) if len(t) >= 2]
                        act_tokens = [t for t in re.split(r"[^a-z0-9]+", actual_val.lower()) if len(t) >= 2]
                        if int_tokens and act_tokens:
                            token_hit = any(
                                at == it or (len(it) >= 4 and at.startswith(it)) or (len(at) >= 4 and it.startswith(at))
                                for it in int_tokens
                                for at in act_tokens
                            )
                            if not token_hit:
                                return RealityCheckResult(
                                    matched=False,
                                    reason=(
                                        f"Input {target_el.label!r} holds wrong value {actual_val!r} "
                                        f"instead of expected {intended!r} — clear and re-select!"
                                    ),
                                )

        return RealityCheckResult(matched=True)
