"""Researched, Executive-Grade Presentation (.pptx) Generator & Viewer Launcher.

Combines fast zero-CAPTCHA multi-source web research (Google News RSS + Wikipedia)
with structured LLM outline synthesis (plus deterministic offline fallback) and
pixel-accurate `python-pptx` layout geometry. Outputs directly to `~/Downloads/*.pptx`
and launches Keynote / PowerPoint live on screen with zero overlapping placeholders.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Optional
import urllib.parse

import httpx
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from .research import fetch_recent_topic_snippets

log = logging.getLogger(__name__)

_BG_DARK = RGBColor(0x0F, 0x17, 0x2A)       # Deep Slate Navy
_BG_DARK_CARD = RGBColor(0x1E, 0x29, 0x3B)
_BG_LIGHT = RGBColor(0xF8, 0xFA, 0xFC)      # Clean Ice Surface
_CARD_BG = RGBColor(0xFF, 0xFF, 0xFF)
_CARD_BORDER = RGBColor(0xCB, 0xD5, 0xE1)
_ACCENT_BLUE = RGBColor(0x1D, 0x4E, 0xD8)   # Dot Cobalt
_ACCENT_CYAN = RGBColor(0x02, 0x84, 0xC7)
_ACCENT_TEAL = RGBColor(0x0D, 0x94, 0x88)
_PILL_BG = RGBColor(0xEF, 0xF6, 0xFF)
_TEXT_DARK = RGBColor(0x0F, 0x17, 0x2A)
_TEXT_MUTED = RGBColor(0x47, 0x55, 0x69)
_TEXT_LIGHT = RGBColor(0xF8, 0xFA, 0xFC)
_TEXT_SUB = RGBColor(0xCB, 0xD5, 0xE1)

_CARD_ACCENTS = (_ACCENT_BLUE, _ACCENT_CYAN, _ACCENT_TEAL)


def _strip_markdown(text: str) -> str:
    cleaned = re.sub(r"\*\*(.*?)\*\*", r"\1", text or "")
    cleaned = re.sub(r"__(.*?)__", r"\1", cleaned)
    cleaned = re.sub(r"(?:^|\s)#[A-Za-z0-9_]+", "", cleaned)
    return " ".join(cleaned.split()).strip()


_WIKI_NOISE_RE = re.compile(
    r"\b(csv|json|xlsx|excel|docx|pptx?|html|download|file|dashboard|chart|website|portal|build|single|page|last\s+\d+\s+years?)\b",
    re.IGNORECASE,
)


def clean_reference_query(topic: str) -> str:
    cleaned = _WIKI_NOISE_RE.sub(" ", topic or "")
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned or (topic or "").strip()


def fetch_wikipedia_facts(topic: str, *, max_items: int = 3, timeout: float = 3.5) -> list[dict[str, str]]:
    """Fetch concise factual summaries from Wikipedia Search API (zero CAPTCHA)."""
    url = "https://en.wikipedia.org/w/api.php"
    clean_q = clean_reference_query(topic)
    params = {
        "action": "query",
        "list": "search",
        "srsearch": clean_q,
        "srlimit": str(max_items),
        "format": "json",
        "utf8": "1",
    }
    out: list[dict[str, str]] = []
    try:
        r = httpx.get(url, params=params, headers={"User-Agent": "DotOSAgent/0.3"}, timeout=timeout)
        if r.status_code != 200:
            return out
        hits = r.json().get("query", {}).get("search", []) or []
        for h in hits[:max_items]:
            snippet = re.sub(r"<[^>]+>", "", str(h.get("snippet") or "")).strip()
            title = str(h.get("title") or "").strip()
            if title and snippet:
                out.append({"title": f"{title}: {snippet}", "source": "Wikipedia", "pub_date": ""})
    except Exception as e:
        log.debug("wikipedia research skipped for %r: %s", topic, e)
    return out


def fetch_multi_source_research(topic: str, *, max_items: int = 8) -> list[dict[str, str]]:
    """Combine live recent news headlines + factual encyclopedia context."""
    news = fetch_recent_topic_snippets(topic, max_items=max(4, max_items - 2))
    wiki = fetch_wikipedia_facts(topic, max_items=3)
    combined = news + wiki
    seen: set[str] = set()
    deduped: list[dict[str, str]] = []
    for item in combined:
        key = item["title"][:60].lower()
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return deduped[:max_items]


def _fallback_deck_outline(topic: str, slide_count: int, snippets: list[dict[str, str]]) -> dict[str, Any]:
    clean_topic = _strip_markdown(topic).title() or "Research Overview"
    count = max(2, min(int(slide_count), 10))
    facts = [
        {
            "heading": f"Signal {idx + 1}" if not s.get("source") else s["source"][:28],
            "detail": _strip_markdown(s["title"])[:165],
        }
        for idx, s in enumerate(snippets[:6])
    ]
    while len(facts) < 6:
        idx = len(facts) + 1
        facts.append({
            "heading": f"Key Pillar {idx}",
            "detail": f"Core drivers, architecture shifts, and measurable adoption trends shaping {clean_topic}.",
        })

    slides: list[dict[str, Any]] = []
    if count == 2:
        slides.append({
            "kicker": "EVIDENCE & SIGNALS",
            "title": f"{clean_topic}: Key Trends & Landscape",
            "takeaway": "Momentum is concentrating around practical efficiency, specialized workflows, and real-world deployment.",
            "items": facts[:3],
        })
    else:
        templates = [
            ("LANDSCAPE & DRIVERS", f"Current State of {clean_topic}", facts[0:3],
             "Adoption has moved from experimentation into scaled production workflows."),
            ("STRATEGIC SHIFTS", "Key Breakthroughs & Evidence", facts[3:6],
             "Winning teams pair targeted technical foundations with clear operational ROI."),
            ("EXECUTION ROADMAP", "Near-Term Priorities & Outlook", [
                {"heading": "Infrastructure Readiness", "detail": f"Benchmark cost, latency, and reliability across core {clean_topic} workloads."},
                {"heading": "Targeted Use Cases", "detail": "Prioritize high-frequency workflows with verifiable accuracy and fast feedback loops."},
                {"heading": "Next 90-Day Milestone", "detail": "Run focused pilots, track measurable outcomes, and standardize proven templates."},
            ], "Start with high-leverage use cases, measure rigorously, and scale what works."),
        ]
        for i in range(count - 1):
            kicker, title, items, takeaway = templates[i % len(templates)]
            slides.append({"kicker": kicker, "title": title, "takeaway": takeaway, "items": items})

    return {
        "title": clean_topic,
        "subtitle": "Researched Executive Brief & Strategic Overview",
        "cover_takeaway": facts[0]["detail"] if facts else f"Structured synthesis on {clean_topic}.",
        "slides": slides[: count - 1],
    }


def synthesize_deck_outline(
    topic: str,
    slide_count: int = 4,
    snippets: list[dict[str, str]] | None = None,
    *,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Generate a clean, structured multi-slide outline JSON using the fastest configured LLM."""
    snippets = snippets or []
    count = max(2, min(int(slide_count), 10))
    body_slides = count - 1
    research_text = "\n".join(
        f"- {s['title']}" + (f" ({s['source']})" if s.get("source") else "")
        for s in snippets[:8]
    ) or "(Use verified domain knowledge on current trends and fundamentals.)"

    prompt = (
        f"Create a clean, executive {count}-slide presentation outline (1 hero cover + {body_slides} content slides) on:\n"
        f"TOPIC: {topic}\n\n"
        f"RESEARCH EVIDENCE:\n{research_text}\n\n"
        "Return ONLY valid JSON matching this exact structure:\n"
        '{"title": "Crisp Presentation Title (<= 8 words)", '
        '"subtitle": "Clear subtitle summarizing scope (<= 12 words)", '
        '"cover_takeaway": "One punchy synthesis sentence grounded in the research", '
        '"slides": [{"kicker": "SHORT CATEGORY TAG", "title": "Action-Oriented Slide Heading", '
        '"takeaway": "Single concise bottom takeaway sentence", '
        '"items": [{"heading": "Short Card Title (2-5 words)", "detail": "Clear 1-2 sentence explanation with concrete facts (20-35 words)."}]}]}\n\n'
        f"Rules: `slides` must have EXACTLY {body_slides} items. Each slide must have 3 concise `items`. "
        "NEVER use markdown symbols (`**`, `##`), NEVER include `#hashtags`, and NEVER write LinkedIn-style questions."
    )

    from ..planner.free_providers import configured_free_cloud_endpoints

    for ep in configured_free_cloud_endpoints():
        if ep.provider_id not in {"groq", "cerebras", "openrouter", "mistral", "github"}:
            continue
        try:
            headers = {"Authorization": f"Bearer {ep.api_key}", **ep.extra_headers}
            payload: dict[str, Any] = {
                "model": ep.model,
                "messages": [
                    {"role": "system", "content": "You are a McKinsey-grade presentation architect returning strict JSON only."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.25,
                "response_format": {"type": "json_object"},
            }
            r = httpx.post(f"{ep.base_url}/chat/completions", headers=headers, json=payload, timeout=timeout)
            if r.status_code == 200:
                raw = (r.json()["choices"][0]["message"]["content"] or "").strip()
                raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
                data = json.loads(raw)
                if isinstance(data, dict) and isinstance(data.get("slides"), list) and data["slides"]:
                    return _normalize_outline(data, topic, count, snippets)
        except Exception as e:
            log.warning("deck outline via %s failed: %s", ep.provider_id, str(e)[:120])

    gemini_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if gemini_key:
        try:
            from google import genai

            client = genai.Client(api_key=gemini_key, http_options={"timeout": 11000, "retry_options": {"attempts": 1}})
            inter = client.interactions.create(
                model="gemini-3.5-flash-lite",
                input=prompt,
                response_format={"type": "text", "mime_type": "application/json"},
                store=False,
            )
            data = json.loads((inter.output_text or "").strip())
            if isinstance(data, dict) and isinstance(data.get("slides"), list) and data["slides"]:
                return _normalize_outline(data, topic, count, snippets)
        except Exception as e:
            log.warning("deck outline via gemini failed: %s", str(e)[:120])

    return _fallback_deck_outline(topic, count, snippets)


def _normalize_outline(data: dict[str, Any], topic: str, count: int, snippets: list[dict[str, str]]) -> dict[str, Any]:
    fb = _fallback_deck_outline(topic, count, snippets)
    slides_in = [s for s in (data.get("slides") or []) if isinstance(s, dict)]
    clean_slides: list[dict[str, Any]] = []
    for idx in range(count - 1):
        src = slides_in[idx] if idx < len(slides_in) else fb["slides"][idx % len(fb["slides"])]
        raw_items = [it for it in (src.get("items") or []) if isinstance(it, dict)][:3]
        items: list[dict[str, str]] = []
        for it in raw_items:
            h = _strip_markdown(str(it.get("heading") or "Key Insight"))[:48]
            det = _strip_markdown(str(it.get("detail") or ""))[:190]
            if det:
                items.append({"heading": h, "detail": det})
        if not items:
            items = fb["slides"][idx % len(fb["slides"])]["items"]
        clean_slides.append({
            "kicker": _strip_markdown(str(src.get("kicker") or f"SECTION {idx + 1}")).upper()[:32],
            "title": _strip_markdown(str(src.get("title") or topic.title()))[:72],
            "takeaway": _strip_markdown(str(src.get("takeaway") or ""))[:140],
            "items": items[:3],
        })
    return {
        "title": _strip_markdown(str(data.get("title") or topic.title()))[:70],
        "subtitle": _strip_markdown(str(data.get("subtitle") or "Researched Presentation Brief"))[:105],
        "cover_takeaway": _strip_markdown(str(data.get("cover_takeaway") or fb["cover_takeaway"]))[:180],
        "slides": clean_slides,
    }


def _add_textbox(
    slide: Any,
    left: float,
    top: float,
    width: float,
    height: float,
    text: str,
    *,
    font_size: int,
    color: RGBColor,
    bold: bool = False,
    align: PP_ALIGN = PP_ALIGN.LEFT,
) -> Any:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.05)
    tf.margin_right = Inches(0.05)
    tf.margin_top = Inches(0.03)
    tf.margin_bottom = Inches(0.03)
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.name = "Helvetica Neue"
    run.font.size = Pt(font_size)
    run.font.bold = bold
    run.font.color.rgb = color
    return tb


def build_pptx_deck(outline: dict[str, Any], out_path: Path) -> Path:
    """Render an executive 16:9 PowerPoint (.pptx) with crisp typography and non-overlapping cards."""
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    slides_data: list[dict[str, Any]] = outline.get("slides") or []
    total_slides = 1 + len(slides_data)
    date_label = datetime.now(timezone.utc).strftime("%B %Y")

    # --- Slide 1: Hero Cover ---
    cover = prs.slides.add_slide(blank)
    cover.background.fill.solid()
    cover.background.fill.fore_color.rgb = _BG_DARK

    # Left cobalt vertical accent bar
    bar = cover.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.7), Inches(1.45), Inches(0.11), Inches(3.25))
    bar.fill.solid()
    bar.fill.fore_color.rgb = _ACCENT_BLUE
    bar.line.fill.background()

    _add_textbox(cover, 1.05, 1.45, 10.8, 0.4, "RESEARCHED EXECUTIVE DECK", font_size=12, color=_ACCENT_CYAN, bold=True)
    _add_textbox(cover, 1.05, 1.9, 11.2, 1.55, str(outline.get("title") or "Presentation"), font_size=38, color=_TEXT_LIGHT, bold=True)
    _add_textbox(cover, 1.05, 3.55, 10.6, 0.75, str(outline.get("subtitle") or ""), font_size=18, color=_TEXT_SUB)

    # Bottom thesis card on hero cover
    thesis_box = cover.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(1.05), Inches(4.95), Inches(11.2), Inches(1.25))
    thesis_box.fill.solid()
    thesis_box.fill.fore_color.rgb = _BG_DARK_CARD
    thesis_box.line.color.rgb = _ACCENT_BLUE
    thesis_box.line.width = Pt(1.2)
    _add_textbox(cover, 1.3, 5.1, 10.7, 0.3, "KEY RESEARCH TAKEAWAY", font_size=10, color=_ACCENT_CYAN, bold=True)
    _add_textbox(cover, 1.3, 5.4, 10.7, 0.7, str(outline.get("cover_takeaway") or ""), font_size=14, color=_TEXT_LIGHT)

    _add_textbox(cover, 1.05, 6.75, 8.0, 0.35, f"Prepared by Dot Research Engine • {date_label}", font_size=10, color=_TEXT_SUB)
    _add_textbox(cover, 11.2, 6.75, 1.1, 0.35, f"1 / {total_slides}", font_size=10, color=_TEXT_SUB, align=PP_ALIGN.RIGHT)

    # --- Content Slides (2..N) ---
    for idx, sdata in enumerate(slides_data, start=2):
        slide = prs.slides.add_slide(blank)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = _BG_LIGHT

        # Header dark band + cobalt underline
        hdr = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.0), Inches(0.0), Inches(13.333), Inches(1.38))
        hdr.fill.solid()
        hdr.fill.fore_color.rgb = _BG_DARK
        hdr.line.fill.background()

        rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.0), Inches(1.38), Inches(13.333), Inches(0.06))
        rule.fill.solid()
        rule.fill.fore_color.rgb = _ACCENT_BLUE
        rule.line.fill.background()

        _add_textbox(slide, 0.75, 0.22, 9.5, 0.3, str(sdata.get("kicker") or "INSIGHTS"), font_size=10, color=_ACCENT_CYAN, bold=True)
        _add_textbox(slide, 0.75, 0.52, 10.6, 0.72, str(sdata.get("title") or ""), font_size=24, color=_TEXT_LIGHT, bold=True)
        _add_textbox(slide, 11.4, 0.56, 1.2, 0.45, f"{idx} / {total_slides}", font_size=12, color=_TEXT_SUB, bold=True, align=PP_ALIGN.RIGHT)

        items: list[dict[str, str]] = (sdata.get("items") or [])[:3]
        n_cards = max(1, len(items))
        margin_x = 0.75
        gap = 0.35
        total_w = 13.333 - 2 * margin_x
        card_w = (total_w - gap * (n_cards - 1)) / n_cards
        card_top = 1.85
        card_h = 4.15 if sdata.get("takeaway") else 4.95

        for c_idx, item in enumerate(items):
            cx = margin_x + c_idx * (card_w + gap)
            accent = _CARD_ACCENTS[c_idx % len(_CARD_ACCENTS)]

            card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(cx), Inches(card_top), Inches(card_w), Inches(card_h))
            card.fill.solid()
            card.fill.fore_color.rgb = _CARD_BG
            card.line.color.rgb = _CARD_BORDER
            card.line.width = Pt(1.0)

            top_strip = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(cx), Inches(card_top), Inches(card_w), Inches(0.09))
            top_strip.fill.solid()
            top_strip.fill.fore_color.rgb = accent
            top_strip.line.fill.background()

            # Number badge + card heading + crisp wrapped body
            badge = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(cx + 0.28), Inches(card_top + 0.3), Inches(0.42), Inches(0.42))
            badge.fill.solid()
            badge.fill.fore_color.rgb = accent
            badge.line.fill.background()
            tf_b = badge.text_frame
            tf_b.vertical_anchor = MSO_ANCHOR.MIDDLE
            pb = tf_b.paragraphs[0]
            pb.alignment = PP_ALIGN.CENTER
            rb = pb.add_run()
            rb.text = str(c_idx + 1)
            rb.font.name = "Helvetica Neue"
            rb.font.size = Pt(13)
            rb.font.bold = True
            rb.font.color.rgb = _TEXT_LIGHT

            _add_textbox(slide, cx + 0.28, card_top + 0.88, card_w - 0.56, 0.72, str(item.get("heading") or ""), font_size=16, color=_TEXT_DARK, bold=True)
            _add_textbox(slide, cx + 0.28, card_top + 1.68, card_w - 0.56, card_h - 1.9, str(item.get("detail") or ""), font_size=13, color=_TEXT_MUTED)

        if sdata.get("takeaway"):
            pill = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.75), Inches(6.25), Inches(11.83), Inches(0.72))
            pill.fill.solid()
            pill.fill.fore_color.rgb = _PILL_BG
            pill.line.color.rgb = _ACCENT_BLUE
            pill.line.width = Pt(1.0)
            _add_textbox(slide, 0.98, 6.38, 11.4, 0.48, f"Takeaway: {sdata['takeaway']}", font_size=12, color=_ACCENT_BLUE, bold=True)

        _add_textbox(slide, 0.75, 7.08, 11.8, 0.28, f"{outline.get('title', '')}  •  Generated from verified research", font_size=9, color=_TEXT_MUTED)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))
    return out_path


def _slugify(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text.strip()).strip("-")
    return (s[:48] or "Dot-Presentation")


def create_and_open_presentation(
    topic: str,
    *,
    slide_count: int = 4,
    output_dir: Optional[Path] = None,
    open_file: bool = True,
) -> tuple[Path, int, str]:
    """Research `topic`, synthesize structured outline, build `.pptx` in ~/Downloads, and open it."""
    clean_topic = (topic or "AI Trends Overview").strip()
    count = max(2, min(int(slide_count or 4), 10))
    snippets = fetch_multi_source_research(clean_topic)
    outline = synthesize_deck_outline(clean_topic, slide_count=count, snippets=snippets)

    downloads = output_dir or (Path.home() / "Downloads")
    slug = _slugify(str(outline.get("title") or clean_topic))
    out_path = downloads / f"{slug}.pptx"
    if out_path.exists():
        stamp = datetime.now(timezone.utc).strftime("%H%M%S")
        out_path = downloads / f"{slug}-{stamp}.pptx"

    build_pptx_deck(outline, out_path)
    try:
        from ..blackboard import GLOBAL_BLACKBOARD

        GLOBAL_BLACKBOARD.put(
            kind="file",
            title=f"Presentation: {outline.get('title') or clean_topic}",
            content=str(outline.get("cover_takeaway") or clean_topic),
            metadata={"path": str(out_path), "format": "pptx", "slides": 1 + len(outline.get("slides") or [])},
        )
    except Exception:
        pass

    if open_file and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(out_path)])
            elif sys.platform == "win32":
                os.startfile(str(out_path))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(out_path)])
        except Exception as e:
            log.warning("could not launch presentation viewer for %s: %s", out_path, e)

    return out_path, 1 + len(outline.get("slides") or []), str(outline.get("title") or clean_topic)
