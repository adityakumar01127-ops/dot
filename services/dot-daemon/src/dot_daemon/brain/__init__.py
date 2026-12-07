"""Dot Cognitive & Metacognitive Brain package (`v0.6.0`)."""
from __future__ import annotations

from typing import Optional

from .cortex import BrainCortex, LearnedLesson, RecalledWisdom, extract_intent_tokens
from .critic import PostMortemCritic
from .reflector import ReflectionEngine, StepRecord
from .strategist import PreFlightStrategist, StrategyContract
from .verifier import RealityCheckResult, SemanticVerifier

_GLOBAL_CORTEX: Optional[BrainCortex] = None


def get_global_brain() -> BrainCortex:
    global _GLOBAL_CORTEX
    if _GLOBAL_CORTEX is None:
        _GLOBAL_CORTEX = BrainCortex()
    return _GLOBAL_CORTEX


__all__ = [
    "BrainCortex",
    "LearnedLesson",
    "PostMortemCritic",
    "PreFlightStrategist",
    "RealityCheckResult",
    "RecalledWisdom",
    "ReflectionEngine",
    "SemanticVerifier",
    "StepRecord",
    "StrategyContract",
    "extract_intent_tokens",
    "get_global_brain",
]
