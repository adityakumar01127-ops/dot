"""Free Cloud & Zero-Config Local AI provider catalog, discovery, and error classification."""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
import re
import time
from typing import Any, Optional

from ..os_control.base import ScreenState
from .schema import StepPlan

log = logging.getLogger(__name__)

# Compact schema hint appended only for OpenAI-compatible endpoints without strict schema decoding
_SCHEMA_GUIDE = (
    "\n\nReturn ONLY valid JSON matching StepPlan:\n"
    '{"thought": str, "status": "continue"|"done"|"ask_admin"|"cannot_complete", '
    '"hud_verb": str (2-5 words), "spoken_summary": str|null, "detail_message": str|null, '
    '"choices": [str]|null, "needs_attention": bool, "learned_preference": str|null, "completed_milestone": int|null, '
    '"self_check": str|null, "expected_outcome": str|null, '
    '"action": {"kind": "app.open"|"app.quit"|"url.open"|"web.search"|"web.deep_research"|"web.extract_page"|"media.play"|"presentation.create"|'
    '"document.create_docx"|"spreadsheet.create_xlsx"|"pdf.extract_text"|"mail.triage"|"watchdog.create"|"watchdog.list"|"watchdog.delete"|"vault.autofill"|"vault.save_fact"|"calendar.create_event"|"reminder.create"|"notes.create"|'
    '"contacts.search"|"shortcuts.run"|"content.research_draft"|"social.compose"|"browser.switch_tab"|"browser.play_first"|'
    '"browser.dom_click"|"browser.dom_type"|"browser.select_autocomplete"|"photos.select_first"|"photos.share"|"click"|"double_click"|"right_click"|'
    '"type.text"|"key.press"|"scroll"|"wait"|"file.search"|"file.read"|"file.write"|"file.open"|"file.reveal"|'
    '"clipboard.read"|"clipboard.write"|"system.status"|"system.control"|'
    '"system.open_settings"|"shell.exec", '
    '"app": str (for app.open, e.g. "Safari"), "url": str (for url.open or web.extract_page), '
    '"search_site": "youtube"|"google", "search_query": str (for web.search, web.deep_research, media.play, presentation.create, document.create_docx, spreadsheet.create_xlsx, contacts.search, or content.research_draft), '
    '"slide_count": int (for presentation.create, 2..10, default 4), "tab_query": str (for browser.switch_tab), '
    '"event_start_iso": str, "duration_minutes": int, "shortcut_name": str, '
    '"sort_recent": bool (for media.play: true for recent/latest/new video), '
    '"target_platform": "linkedin"|"x"|"email" (for content.research_draft or social.compose), '
    '"element_id": int, "x_norm": int (0..1000), "y_norm": int (0..1000), '
    '"text": str, "select_option": str (for browser.select_autocomplete), "clear_before_typing": bool, "submit_after_typing": bool, '
    '"key": str, "modifiers": [str], "scroll_dy": int, "wait_seconds": float, '
    '"file_query": str, "file_path": str, "system_command": str, "system_value": int, '
    '"share_method": str, "settings_pane": str, "shell_command": str, '
    '"target_label": str, "require_confirmation": bool} | null, '
    '"actions": [PlannedAction] (optional batch of <=4 actions for fast 1-step multi-field form fills) | null}'
)

_VISION_HINTS = ("vl", "vision", "llava", "gemma3", "gemma-3", "gemma4", "gemma-4", "minicpm", "moondream", "pixtral", "4o", "scout", "maverick")
_LOCAL_SERVER_PROBES = (
    ("ollama", "Ollama (Local)", "http://127.0.0.1:11434", "/api/tags"),
    ("lmstudio", "LM Studio (Local)", "http://127.0.0.1:1234", "/v1/models"),
    ("jan", "Jan (Local)", "http://127.0.0.1:1337", "/v1/models"),
    ("llamacpp", "llama.cpp (Local)", "http://127.0.0.1:8080", "/v1/models"),
)


@dataclass(frozen=True)
class CloudProviderSpec:
    provider_id: str
    label: str
    base_url: str
    env_vars: tuple[str, ...]
    models: tuple[tuple[str, bool], ...]  # (model_id, supports_vision)
    free_tier_note: str
    extra_headers: tuple[tuple[str, str], ...] = ()


FREE_CLOUD_CATALOG: tuple[CloudProviderSpec, ...] = (
    CloudProviderSpec(
        provider_id="groq",
        label="Groq Free",
        base_url="https://api.groq.com/openai/v1",
        env_vars=("GROQ_API_KEY",),
        models=(
            ("openai/gpt-oss-120b", False),
            ("qwen/qwen3.8-27b", False),
            ("openai/gpt-oss-20b", False),
        ),
        free_tier_note="Free tier (no card required), ~1.2s",
    ),
    CloudProviderSpec(
        provider_id="openrouter",
        label="OpenRouter Free",
        base_url="https://openrouter.ai/api/v1",
        env_vars=("OPENROUTER_API_KEY",),
        models=(
            ("nvidia/nemotron-3.5-super-vl:free", True),
            ("google/gemma-4-26b-a4b-it:free", True),
            ("google/gemma-4-31b-it:free", True),
            ("openrouter/free", True),
            ("nvidia/nemotron-3.5-lightning:free", False),
        ),
        free_tier_note="$0 :free router models (no card required)",
        extra_headers=(("HTTP-Referer", "https://dot-agent.local"), ("X-Title", "Dot OS Agent")),
    ),
    CloudProviderSpec(
        provider_id="cerebras",
        label="Cerebras",
        base_url="https://api.cerebras.ai/v1",
        env_vars=("CEREBRAS_API_KEY",),
        models=(
            ("llama-3.3-70b", False),
            ("qwen-3-32b", False),
        ),
        free_tier_note="Free credits (requires payment method)",
    ),
    CloudProviderSpec(
        provider_id="mistral",
        label="Mistral Free",
        base_url="https://api.mistral.ai/v1",
        env_vars=("MISTRAL_API_KEY",),
        models=(
            ("pixtral-12b-2409", True),
            ("mistral-small-latest", False),
        ),
        free_tier_note="Free Experiment tier",
    ),
    CloudProviderSpec(
        provider_id="github",
        label="GitHub Models",
        base_url="https://models.inference.ai.azure.com",
        env_vars=("GITHUB_MODELS_KEY", "GITHUB_TOKEN"),
        models=(
            ("gpt-4o-mini", True),
            ("Llama-3.3-70B-Instruct", False),
        ),
        free_tier_note="Free with any GitHub PAT",
    ),
    CloudProviderSpec(
        provider_id="nvidia",
        label="NVIDIA NIM",
        base_url="https://integrate.api.nvidia.com/v1",
        env_vars=("NVIDIA_API_KEY",),
        models=(
            ("meta/llama-3.2-11b-vision-instruct", True),
            ("meta/llama-3.3-70b-instruct", False),
        ),
        free_tier_note="Free NIM developer credits",
    ),
    CloudProviderSpec(
        provider_id="huggingface",
        label="HuggingFace Router",
        base_url="https://router.huggingface.co/v1",
        env_vars=("HF_TOKEN", "HUGGINGFACE_API_KEY"),
        models=(
            ("Qwen/Qwen2.5-VL-7B-Instruct", True),
            ("Qwen/Qwen2.5-72B-Instruct", False),
        ),
        free_tier_note="Free HF Inference tier",
    ),
)


@dataclass(frozen=True)
class DiscoveredEndpoint:
    provider_id: str
    label: str
    base_url: str
    api_key: str
    model: str
    supports_vision: bool
    extra_headers: dict[str, str]


def classify_provider_error(exc: Exception) -> tuple[str, float]:
    """Map an SDK or HTTP exception into (category, cooldown_seconds)."""
    msg = f"{type(exc).__name__} {exc}".lower()
    if any(k in msg for k in ("429", "too_many_requests", "resource_exhausted", "rate limit", "quota", "insufficient_quota")):
        return "quota", 600.0
    if any(k in msg for k in ("401", "403", "unauthorized", "invalid_api_key", "api key not valid", "permission_denied")):
        return "auth", 3600.0
    if any(k in msg for k in ("404", "model_not_found", "not found", "does not exist")):
        return "missing", 3600.0
    if any(k in msg for k in ("image", "multimodal", "vision")) and any(k in msg for k in ("unsupported", "not support", "400", "invalid_argument")):
        return "vision_unsupported", 0.0
    if any(k in msg for k in (
        "500", "502", "503", "504", "deadline_exceeded", "unavailable",
        "overloaded", "timeout", "timed out", "disconnected", "connection",
        "remoteprotocol", "connecterror", "readerror", "service",
        "network", "unreachable", "errno 51", "errno 65", "nodename",
    )):
        return "transient", 45.0
    return "fatal", 0.0


def supports_vision_name(model_name: str) -> bool:
    low = model_name.lower()
    return any(h in low for h in _VISION_HINTS)


def _normalize_step_plan_dict(data: Any) -> Any:
    """Normalize common OpenAI-compatible LLM field aliases into canonical StepPlan fields."""
    if not isinstance(data, dict):
        return data
    action = data.get("action")
    raw_actions = data.get("actions")
    if isinstance(raw_actions, list) and not action and len(raw_actions) == 1:
        action = raw_actions[0]
        data["action"] = action
        data["actions"] = None
    candidates = [a for a in ([action] + (raw_actions if isinstance(raw_actions, list) else [])) if isinstance(a, dict)]
    for act_idx, cur_action in enumerate(candidates):
        normalized_act = _normalize_single_action_dict(cur_action)
        if act_idx == 0 and isinstance(action, dict):
            data["action"] = normalized_act
        elif isinstance(raw_actions, list):
            target_pos = act_idx - (1 if isinstance(action, dict) else 0)
            if 0 <= target_pos < len(raw_actions):
                raw_actions[target_pos] = normalized_act
    return data


def _normalize_single_action_dict(action: dict[str, Any]) -> dict[str, Any]:
    if isinstance(action, dict):
        # Flatten nested {"kind": ..., "args": {...}} if a model wrapped arguments
        if isinstance(action.get("args"), dict):
            merged = {**action["args"], **{k: v for k, v in action.items() if k != "args"}}
            action = merged
        kind = str(action.get("kind") or "")
        if kind in {"app.open", "app.quit"} and not action.get("app"):
            for alias in ("app_name", "application", "name", "target_app"):
                if action.get(alias):
                    action["app"] = action[alias]
                    break
        elif kind in {"web.search", "web.deep_research", "media.play", "content.research_draft", "social.compose", "presentation.create", "document.create_docx", "spreadsheet.create_xlsx", "contacts.search"}:
            if not action.get("search_query"):
                for alias in ("query", "q", "term", "title", "video", "song", "topic", "name"):
                    if action.get(alias):
                        action["search_query"] = action[alias]
                        break
            if kind == "presentation.create" and action.get("slide_count") is None:
                for alias in ("slides", "pages", "num_slides", "count"):
                    if action.get(alias) is not None:
                        try:
                            action["slide_count"] = int(action[alias])
                        except Exception:
                            pass
                        break
            if not action.get("search_site") and action.get("site"):
                action["search_site"] = action["site"]
            if not action.get("target_platform") and action.get("platform"):
                action["target_platform"] = action["platform"]
            if kind == "media.play" and action.get("sort_recent") is None:
                for alias in ("recent", "latest", "newest"):
                    if action.get(alias) is not None:
                        action["sort_recent"] = bool(action[alias])
                        break
        elif kind == "browser.switch_tab" and not action.get("tab_query"):
            for alias in ("tab", "query", "title", "name", "target_label"):
                if action.get(alias):
                    action["tab_query"] = action[alias]
                    break
        elif kind == "file.search" and not action.get("file_query"):
            for alias in ("query", "filename", "name"):
                if action.get(alias):
                    action["file_query"] = action[alias]
                    break
        elif kind in {"file.open", "file.reveal", "file.read", "file.write", "pdf.extract_text"}:
            if not action.get("file_path"):
                for alias in ("path", "filepath", "file"):
                    if action.get(alias):
                        action["file_path"] = action[alias]
                        break
            if kind == "file.write" and not action.get("text") and action.get("content") is not None:
                action["text"] = str(action["content"])
            if kind in {"pdf.extract_text", "file.read"} and not action.get("file_query") and action.get("query"):
                action["file_query"] = action["query"]
        elif kind in {"calendar.create_event", "reminder.create", "notes.create"}:
            if not action.get("target_label") and action.get("title"):
                action["target_label"] = action["title"]
            if not action.get("text") and (action.get("body") or action.get("notes")):
                action["text"] = action.get("body") or action.get("notes")
            if not action.get("event_start_iso") and action.get("start_iso"):
                action["event_start_iso"] = action["start_iso"]
        elif kind == "shortcuts.run" and not action.get("shortcut_name"):
            for alias in ("name", "shortcut", "query"):
                if action.get(alias):
                    action["shortcut_name"] = action[alias]
                    break
        elif kind == "system.control":
            if not action.get("system_command") and action.get("command"):
                action["system_command"] = action["command"]
            if action.get("system_value") is None and action.get("value") is not None:
                action["system_value"] = action["value"]
        elif kind == "shell.exec" and not action.get("shell_command") and action.get("command"):
            action["shell_command"] = action["command"]
        elif kind == "photos.share" and not action.get("share_method") and action.get("method"):
            action["share_method"] = action["method"]
        elif kind == "system.open_settings" and not action.get("settings_pane") and action.get("pane"):
            action["settings_pane"] = action["pane"]
        elif kind in {"click", "browser.dom_click", "browser.dom_type", "browser.select_autocomplete"}:
            if action.get("element_id") is None and action.get("dom_id") is not None:
                action["element_id"] = int(action["dom_id"])
            if kind == "browser.select_autocomplete":
                if not action.get("text") and action.get("query"):
                    action["text"] = str(action["query"])
                if not action.get("select_option"):
                    for alias in ("option", "match", "station", "target_option"):
                        if action.get(alias):
                            action["select_option"] = str(action[alias])
                            break
            if kind == "click":
                if action.get("x_norm") is None and isinstance(action.get("x"), (int, float)) and 0 <= action["x"] <= 1000:
                    action["x_norm"] = int(round(action["x"]))
                if action.get("y_norm") is None and isinstance(action.get("y"), (int, float)) and 0 <= action["y"] <= 1000:
                    action["y_norm"] = int(round(action["y"]))
        elif kind in {"double_click", "right_click"}:
            if action.get("x_norm") is None and isinstance(action.get("x"), (int, float)) and 0 <= action["x"] <= 1000:
                action["x_norm"] = int(round(action["x"]))
            if action.get("y_norm") is None and isinstance(action.get("y"), (int, float)) and 0 <= action["y"] <= 1000:
                action["y_norm"] = int(round(action["y"]))
    return action


def parse_step_plan_payload(raw: str) -> StepPlan:
    """Extract and validate a StepPlan JSON object even when wrapped in fences or <think> tags."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL | re.IGNORECASE).strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        return StepPlan.model_validate(_normalize_step_plan_dict(json.loads(cleaned)))
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return StepPlan.model_validate(_normalize_step_plan_dict(json.loads(cleaned[start : end + 1])))
        raise


def build_openai_messages(
    system_instruction: str,
    prompt: str,
    screen: ScreenState,
    attach_image: bool,
) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    if attach_image and screen.screenshot_jpeg_b64:
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{screen.screenshot_jpeg_b64}"},
        })
    return [
        {"role": "system", "content": system_instruction + _SCHEMA_GUIDE},
        {"role": "user", "content": content if len(content) > 1 else prompt},
    ]


def collect_gemini_keys() -> list[str]:
    """Read `GEMINI_API_KEYS` (comma-separated) plus `GEMINI_API_KEY` / `GOOGLE_API_KEY`."""
    raw_multi = os.environ.get("GEMINI_API_KEYS") or ""
    keys = [k.strip() for k in raw_multi.split(",") if k.strip()]
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = (os.environ.get(var) or "").strip()
        if val and val not in keys:
            keys.append(val)
    return keys


def configured_free_cloud_endpoints() -> list[DiscoveredEndpoint]:
    """Return every configured free OpenAI-compatible cloud endpoint from env."""
    endpoints: list[DiscoveredEndpoint] = []
    for spec in FREE_CLOUD_CATALOG:
        key = ""
        for var in spec.env_vars:
            val = (os.environ.get(var) or "").strip()
            if val:
                key = val
                break
        if not key:
            continue
        headers = {k: v for k, v in spec.extra_headers}
        for model_id, vis in spec.models:
            endpoints.append(
                DiscoveredEndpoint(
                    provider_id=spec.provider_id,
                    label=spec.label,
                    base_url=spec.base_url,
                    api_key=key,
                    model=model_id,
                    supports_vision=vis,
                    extra_headers=headers,
                )
            )

    custom_url = (os.environ.get("DOT_OPENAI_BASE_URL") or "").strip().rstrip("/")
    custom_key = (os.environ.get("DOT_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    custom_model = (os.environ.get("DOT_LOCAL_MODEL") or os.environ.get("DOT_MODEL") or "").strip()
    if custom_url and (custom_key or "127.0.0.1" in custom_url or "localhost" in custom_url):
        m = custom_model or "qwen2.5vl:7b"
        endpoints.append(
            DiscoveredEndpoint(
                provider_id="custom",
                label="Custom OpenAI-Compatible",
                base_url=custom_url,
                api_key=custom_key or "ollama",
                model=m,
                supports_vision=supports_vision_name(m),
                extra_headers={},
            )
        )
    return endpoints


_LOCAL_CACHE_TTL_S = 20.0
_local_cache_at: float = 0.0
_local_cache_val: list[DiscoveredEndpoint] = []


def _rank_local_models(names: list[str]) -> list[str]:
    clean = [n.strip() for n in names if n and n.strip()]
    return sorted(
        clean,
        key=lambda n: (
            0 if supports_vision_name(n) else 1,
            0 if any(k in n.lower() for k in ("qwen", "gemma", "llama", "mistral")) else 1,
            len(n),
        ),
    )


async def discover_local_endpoints(timeout_s: float = 0.25, force_refresh: bool = False) -> list[DiscoveredEndpoint]:
    """Auto-discover running Ollama, LM Studio, Jan, or llama.cpp local AI servers."""
    global _local_cache_at, _local_cache_val
    now = time.monotonic()
    if not force_refresh and (now - _local_cache_at) < _LOCAL_CACHE_TTL_S:
        return list(_local_cache_val)

    import httpx

    found: list[DiscoveredEndpoint] = []
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        for pid, label, root_url, probe_path in _LOCAL_SERVER_PROBES:
            try:
                resp = await client.get(f"{root_url}{probe_path}")
                if resp.status_code != 200:
                    continue
                data = resp.json()
                if pid == "ollama":
                    models = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
                else:
                    models = [m.get("id", "") for m in data.get("data", []) if isinstance(m, dict)]
                ranked = _rank_local_models(models)
                for model_name in ranked[:3]:
                    found.append(
                        DiscoveredEndpoint(
                            provider_id=pid,
                            label=label,
                            base_url=f"{root_url}/v1",
                            api_key="local",
                            model=model_name,
                            supports_vision=supports_vision_name(model_name),
                            extra_headers={},
                        )
                    )
            except Exception:
                continue

    _local_cache_at = now
    _local_cache_val = found
    return list(found)


def free_setup_instructions() -> str:
    """Short user-facing instructions for enabling unlimited free AI fallback."""
    return (
        "All configured cloud AI models are temporarily busy or out of free quota.\n"
        "Add any free option in `.env` (no credit card):\n"
        "• GROQ_API_KEY=... (~200ms free tier)\n"
        "• OPENROUTER_API_KEY=... ($0 `:free` vision models)\n"
        "• GITHUB_TOKEN=... (free GitHub Models PAT)\n"
        "• Or run Ollama / LM Studio locally (auto-detected, unlimited)."
    )
