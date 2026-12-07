"""Dot Cognitive Brain & Tentacles package (`v0.5.0`)."""
from __future__ import annotations

from typing import Optional

from .cortex import BrainCortex, LearnedLesson, RecalledWisdom, extract_intent_tokens
from .reflector import ReflectionEngine, StepRecord

_GLOBAL_CORTEX: Optional[BrainCortex] = None


def get_global_brain() -> BrainCortex:
    global _GLOBAL_CORTEX
    if _GLOBAL_CORTEX is None:
        _GLOBAL_CORTEX = BrainCortex()
    return _GLOBAL_CORTEX


__all__ = [
    "BrainCortex",
    "LearnedLesson",
    "RecalledWisdom",
    "ReflectionEngine",
    "StepRecord",
    "extract_intent_tokens",
    "get_global_brain",
]
