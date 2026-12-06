"""Fast recent-news research & platform-ready post drafting (zero-CAPTCHA RSS + LLM synthesis)."""
from __future__ import annotations

import logging
import os
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

import httpx

log = logging.getLogger(__name__)

_RSS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
}


def parse_google_news_rss(xml_text: str, max_items: int = 5) -> list[dict[str, str]]:
    """Parse Google News RSS XML into compact {title, source, pub_date} dicts."""
    items: list[dict[str, str]] = []
    if not xml_text or not xml_text.strip():
        return items
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items
    for el in root.findall(".//item"):
        title = (el.findtext("title") or "").strip()
        if not title:
            continue
        source = (el.findtext("source") or "").strip()
        pub_date = (el.findtext("pubDate") or "").strip()
        items.append({"title": title, "source": source, "pub_date": pub_date})
        if len(items) >= max_items:
            break
    return items


def fetch_recent_topic_snippets(
    topic: str,
    *,
    max_items: int = 5,
    timeout: float = 4.5,
) -> list[dict[str, str]]:
    """Fetch recent (last 7 days) headlines on `topic` via Google News RSS, falling back to evergreen search."""
    clean = topic.strip()
    if not clean:
        return []
    for q in (f"{clean} when:7d", clean):
        url = f"https://news.google.com/rss/search?{urllib.parse.urlencode({'q': q, 'hl': 'en-US', 'gl': 'US', 'ceid': 'US:en'})}"
        try:
            resp = httpx.get(url, headers=_RSS_HEADERS, timeout=timeout, follow_redirects=True)
            if resp.status_code == 200 and resp.text:
                items = parse_google_news_rss(resp.text, max_items=max_items)
                if items:
                    return items
        except Exception as e:
            log.warning("RSS research fetch failed for %r: %s", q, e)
            break
    return []


def _format_fallback_draft(topic: str, platform: str, snippets: list[dict[str, str]]) -> str:
    """Clean deterministic fallback draft when offline or all cloud LLMs are unavailable."""
    bullets = "\n".join(
        f"• {s['title']}" + (f" ({s['source']})" if s.get("source") else "")
        for s in snippets[:4]
    )
    if platform.lower() in {"x", "twitter"}:
        lead = snippets[0]["title"] if snippets else f"Big momentum in {topic} this week"
        return f"{lead[:220]} — what's your take? #{topic.replace(' ', '')}"[:280]
    body = bullets or f"• Rapid progress in {topic} over the past week."
    return (
        f"What's moving fast in {topic} right now:\n\n"
        f"{body}\n\n"
        f"The pace of real-world deployment keeps accelerating. Which of these shifts are you watching most closely?\n\n"
        f"#AI #Technology #Innovation"
    )


def synthesize_platform_draft(
    topic: str,
    platform: str = "linkedin",
    snippets: list[dict[str, str]] | None = None,
    *,
    timeout: float = 10.0,
) -> str:
    """Synthesize a polished, ready-to-post draft using the fastest configured free LLM."""
    snippets = snippets or []
    plat = (platform or "linkedin").strip().lower()
    headlines = "\n".join(
        f"- {s['title']}" + (f" ({s['source']}, {s['pub_date'][:16]})" if s.get("source") else "")
        for s in snippets[:5]
    ) or "(Use your current knowledge of recent developments on this topic.)"

    if plat in {"x", "twitter"}:
        style = "Write ONE punchy X/Twitter post under 260 characters with 1-2 relevant hashtags. No preamble."
    elif plat == "email":
        style = "Write a concise, clear professional email summary (Subject line + 3 short bullet takeaways). No preamble."
    else:
        style = (
            "Write ONE ready-to-publish LinkedIn post (120-180 words): strong 1-line hook, "
            "3 crisp bullet takeaways grounded in the headlines below, a 1-line closing question, "
            "and 3 relevant hashtags. Return ONLY the post text — no preamble, no markdown fences."
        )

    user_prompt = f"TOPIC: {topic}\n\nRECENT HEADLINES:\n{headlines}\n\nINSTRUCTIONS:\n{style}"

    # 1. Fast path: Groq Free (~600ms) or OpenRouter :free
    from ..planner.free_providers import configured_free_cloud_endpoints

    for ep in configured_free_cloud_endpoints():
        if ep.provider_id not in {"groq", "cerebras", "openrouter", "mistral", "github"}:
            continue
        try:
            headers = {"Authorization": f"Bearer {ep.api_key}", **ep.extra_headers}
            payload: dict[str, Any] = {
                "model": ep.model,
                "messages": [
                    {"role": "system", "content": "You are an expert tech writer drafting crisp, authentic social posts."},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.4,
            }
            resp = httpx.post(f"{ep.base_url}/chat/completions", headers=headers, json=payload, timeout=timeout)
            if resp.status_code == 200:
                text = (resp.json()["choices"][0]["message"]["content"] or "").strip()
                if text:
                    return text
        except Exception as e:
            log.warning("draft synthesis via %s failed: %s", ep.provider_id, str(e)[:120])

    # 2. Gemini fallback
    gemini_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if gemini_key:
        try:
            from google import genai

            client = genai.Client(api_key=gemini_key, http_options={"timeout": 8000, "retry_options": {"attempts": 1}})
            inter = client.interactions.create(
                model="gemini-3.5-flash-lite",
                input=user_prompt,
                store=False,
            )
            text = (inter.output_text or "").strip()
            if text:
                return text
        except Exception as e:
            log.warning("draft synthesis via gemini failed: %s", str(e)[:120])

    return _format_fallback_draft(topic, plat, snippets)
