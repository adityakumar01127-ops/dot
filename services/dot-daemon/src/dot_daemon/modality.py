"""Smart Modality Router: chooses Voice Audio, Text Card (`INTERACT`), or Both.

Rules:
- If the Admin typed their query (`input_source == "typed"`), reply SILENTLY in
  the `INTERACT` card (respecting quiet/meeting contexts) unless they explicitly
  asked Puni to speak.
- If the response contains URLs, file paths, code snippets, multi-line lists, or
  long explanations (> 160 chars), show the full text in `INTERACT` and speak at
  most a short summary (or stay silent if typed).
- If `needs_attention` or `choices` are present (disambiguation, login wall, OTP,
  blocker), show `INTERACT` with clickable chips AND speak a short prompt when
  triggered by voice.
- Otherwise (fast hands-free OS action completed), speak the concise 1-sentence
  `spoken_summary` and show the compact `ACTING` pill.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

Modality = Literal["voice", "text", "both"]

_STRUCTURED_TEXT_RE = re.compile(r"(https?://|/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+|```|\n\s*[-*1-9])")


def choose_modality(
    *,
    input_source: str,
    spoken_summary: Optional[str],
    detail_message: Optional[str],
    choices: Optional[list[str]] = None,
    needs_attention: bool = False,
) -> Modality:
    body = (detail_message or spoken_summary or "").strip()
    has_rich_text = (
        bool(detail_message and len(detail_message.strip()) > 0)
        or len(body) > 150
        or bool(_STRUCTURED_TEXT_RE.search(body))
    )

    if input_source == "typed":
        return "text"

    if needs_attention or choices:
        return "both" if spoken_summary else "text"

    if has_rich_text:
        return "both" if spoken_summary else "text"

    return "voice"
