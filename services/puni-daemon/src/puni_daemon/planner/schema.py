"""Structured output schema for Puni's screen-watching multimodal planner."""
from __future__ import annotations

import copy
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

ActionKind = Literal[
    "app.open",
    "url.open",
    "click",
    "double_click",
    "right_click",
    "type.text",
    "key.press",
    "scroll",
    "wait",
]


class PlannedAction(BaseModel):
    kind: ActionKind = Field(description="OS action primitive to execute.")
    app: Optional[str] = Field(
        default=None,
        description="Application name for app.open (e.g. 'YouTube', 'Photos', 'Spotify', 'Safari'). Always prefer app.open over url.open unless the user explicitly asks for a website URL.",
    )
    url: Optional[str] = Field(default=None, description="https:// URL for url.open.")
    element_id: Optional[int] = Field(
        default=None,
        description="Integer [id] from the Accessibility Tree list when the target element is listed.",
    )
    x_norm: Optional[int] = Field(
        default=None,
        ge=0,
        le=1000,
        description="Horizontal screen coordinate normalized 0..1000 (0=left, 1000=right) from the screenshot when element_id is not available.",
    )
    y_norm: Optional[int] = Field(
        default=None,
        ge=0,
        le=1000,
        description="Vertical screen coordinate normalized 0..1000 (0=top, 1000=bottom) from the screenshot when element_id is not available.",
    )
    target_label: Optional[str] = Field(
        default=None,
        description="Short human label of the clicked/typed UI target (e.g. 'Search input', 'Photo 1', 'Share button', 'Send').",
    )
    text: Optional[str] = Field(default=None, description="Text to type when kind == 'type.text'.")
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
    require_confirmation: Optional[bool] = Field(
        default=False,
        description="Set true if this step deletes files/photos, sends an external message/email/post, enters a password, or submits a payment.",
    )


class StepPlan(BaseModel):
    thought: str = Field(
        description="Concise observation of the current active window/screenshot and why the chosen next step moves toward the goal."
    )
    status: Literal["continue", "done", "cannot_complete"] = Field(
        description="'continue' to execute `action` and inspect the updated screen; 'done' ONLY once the screen confirms the entire user request is finished; 'cannot_complete' if impossible."
    )
    hud_verb: str = Field(
        description="2-5 word status shown in the 180px HUD pill (e.g. 'Opening YouTube', 'Searching Godzilla', 'Selecting photo')."
    )
    spoken_summary: Optional[str] = Field(
        default=None,
        description="Optional brief 1-sentence spoken feedback when status is 'done' or 'cannot_complete'.",
    )
    action: Optional[PlannedAction] = Field(
        default=None, description="Required when status == 'continue'; omit when 'done'."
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
