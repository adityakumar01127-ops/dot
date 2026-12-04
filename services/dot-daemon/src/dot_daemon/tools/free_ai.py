"""Inspect active Free AI providers and local runtime servers (`uv run python -m dot_daemon.tools.free_ai`)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from dotenv import load_dotenv

from ..planner.free_providers import FREE_CLOUD_CATALOG
from ..planner.providers import provider_status_report


def main() -> None:
    repo_env = Path(__file__).resolve().parents[5] / ".env"
    load_dotenv(repo_env)
    load_dotenv()

    report = asyncio.run(provider_status_report())
    print("=== Dot Free AI Brain Status ===")
    print(json.dumps(report, indent=2))
    print("\nSupported zero-cost providers you can add to `.env`:")
    for spec in FREE_CLOUD_CATALOG:
        vars_str = " / ".join(spec.env_vars)
        print(f"  - {spec.label:18s} | {vars_str:24s} | {spec.free_tier_note}")
    print("  - Local Auto-Discovery | Ollama (:11434), LM Studio (:1234), Jan (:1337), llama.cpp (:8080)")
    print("  - Offline Skill Engine | Built-in zero-API OS + Accessibility Tree fallback (always ON)")


if __name__ == "__main__":
    main()
