"""Fast Lightweight Parallel Web Engine (httpx + lxml.html + optional Playwright hook).

Executes concurrent multi-URL search, readable article distillation, and HTML `<table>`
extraction in background threads/tasks without touching the Admin's mouse, window focus,
or requiring a 350 MB headless browser download.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import os
import re
from typing import Any, Optional
import urllib.parse

import httpx
from lxml import html as lxml_html

from ..blackboard import GLOBAL_BLACKBOARD, BlackboardStore
from .presentations import clean_reference_query, fetch_wikipedia_facts
from .research import fetch_recent_topic_snippets

log = logging.getLogger(__name__)

_UA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_STRIP_TAGS = ("script", "style", "noscript", "svg", "iframe", "nav", "footer", "aside", "form")


def extract_html_readable_and_tables(raw_html: str, url: str = "") -> dict[str, Any]:
    """Distill raw HTML into clean title, readable paragraphs, and structured tables."""
    if not raw_html or not raw_html.strip():
        return {"url": url, "title": "", "text": "", "tables": []}
    try:
        doc = lxml_html.fromstring(raw_html)
    except Exception:
        return {"url": url, "title": "", "text": "", "tables": []}

    title_els = doc.xpath("//title/text()")
    title = " ".join((title_els[0] if title_els else "").split()).strip()[:140]

    # Extract clean tables BEFORE stripping layout elements
    tables: list[list[list[str]]] = []
    for tbl in doc.xpath("//table")[:6]:
        rows: list[list[str]] = []
        for tr in tbl.xpath(".//tr")[:40]:
            cells = [
                " ".join("".join(td.itertext()).split()).strip()[:120]
                for td in tr.xpath("./th|./td")
            ]
            if any(cells) and len(cells) >= 2:
                rows.append(cells)
        if len(rows) >= 2:
            tables.append(rows)

    for bad in doc.xpath("|".join(f"//{t}" for t in _STRIP_TAGS)):
        parent = bad.getparent()
        if parent is not None:
            parent.remove(bad)

    blocks: list[str] = []
    for node in doc.xpath("//article//p | //main//p | //p | //h1 | //h2 | //h3 | //li"):
        txt = " ".join("".join(node.itertext()).split()).strip()
        if len(txt) >= 35 and txt not in blocks:
            blocks.append(txt)
        if sum(len(b) for b in blocks) >= 5500:
            break

    if not blocks:
        fallback_txt = " ".join(doc.text_content().split()).strip()[:3500]
        if fallback_txt:
            blocks.append(fallback_txt)

    return {
        "url": url,
        "title": title or url,
        "text": "\n".join(blocks)[:6000],
        "tables": tables,
    }


def _fetch_html_url(url: str, timeout: float = 4.5) -> str:
    if os.environ.get("DOT_USE_PLAYWRIGHT") == "1":
        try:
            from playwright.sync_api import sync_playwright  # type: ignore

            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
                    return page.content()
                finally:
                    browser.close()
        except Exception as e:
            log.debug("playwright fetch fallback to httpx for %s: %s", url, e)

    resp = httpx.get(url, headers=_UA_HEADERS, timeout=timeout, follow_redirects=True)
    if resp.status_code == 200 and "html" in (resp.headers.get("content-type", "").lower() or "html"):
        return resp.text
    return ""


def search_duckduckgo_urls(query: str, *, max_urls: int = 4, timeout: float = 4.0) -> list[tuple[str, str]]:
    """Fetch top organic web URLs from DuckDuckGo HTML endpoint (zero API key)."""
    out: list[tuple[str, str]] = []
    try:
        resp = httpx.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query.strip()},
            headers=_UA_HEADERS,
            timeout=timeout,
            follow_redirects=True,
        )
        if resp.status_code != 200 or not resp.text:
            return out
        doc = lxml_html.fromstring(resp.text)
        for a in doc.xpath("//a[contains(@class, 'result__a')]"):
            href = str(a.get("href") or "").strip()
            title = " ".join("".join(a.itertext()).split()).strip()
            if "uddg=" in href:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                if qs.get("uddg"):
                    href = qs["uddg"][0]
            if href.startswith(("http://", "https://")) and "duckduckgo.com" not in href:
                out.append((title or href, href))
            if len(out) >= max_urls:
                break
    except Exception as e:
        log.debug("duckduckgo search skipped for %r: %s", query, e)
    return out


def extract_url_content(
    url: str,
    *,
    blackboard: Optional[BlackboardStore] = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Fetch a single URL, distill clean text + HTML tables, and publish to Blackboard."""
    clean_url = url.strip()
    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("web.extract_page requires an http(s) URL")
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
    raw = _fetch_html_url(clean_url, timeout=timeout)
    parsed = extract_html_readable_and_tables(raw, url=clean_url)

    if parsed["text"]:
        bb.put(
            kind="research",
            title=parsed["title"] or clean_url,
            content=parsed["text"],
            metadata={"url": clean_url, "table_count": len(parsed["tables"])},
        )
    if parsed["tables"]:
        first_tbl = parsed["tables"][0]
        csv_preview = "\n".join(" | ".join(row) for row in first_tbl[:15])
        bb.put(
            kind="table",
            title=f"Table from {parsed['title'][:60]}",
            content=csv_preview,
            metadata={"url": clean_url, "rows": first_tbl},
        )
    return parsed


def fetch_duckduckgo_instant(query: str, *, timeout: float = 3.5) -> list[str]:
    """Zero-CAPTCHA DuckDuckGo Instant Answer API fallback when HTML search is rate-limited."""
    out: list[str] = []
    try:
        r = httpx.get(
            "https://api.duckduckgo.com/",
            params={"q": clean_reference_query(query), "format": "json", "no_html": "1", "skip_disambig": "1"},
            headers={"User-Agent": "DotOSAgent/0.4"},
            timeout=timeout,
        )
        if r.status_code != 200:
            return out
        data = r.json()
        abstract = str(data.get("AbstractText") or "").strip()
        if abstract:
            out.append(abstract[:500])
        for rel in (data.get("RelatedTopics") or [])[:4]:
            if isinstance(rel, dict) and rel.get("Text"):
                out.append(str(rel["Text"])[:260])
    except Exception as e:
        log.debug("ddg instant skipped for %r: %s", query, e)
    return out


def parallel_web_research(
    query: str,
    *,
    max_pages: int = 4,
    blackboard: Optional[BlackboardStore] = None,
) -> dict[str, Any]:
    """Run parallel multi-source search + concurrent page extraction and publish to Blackboard."""
    clean_q = (query or "").strip()
    if not clean_q:
        raise ValueError("web.deep_research requires a query")
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
    ref_q = clean_reference_query(clean_q)

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_ddg = pool.submit(search_duckduckgo_urls, clean_q, max_urls=max_pages)
        f_news = pool.submit(fetch_recent_topic_snippets, ref_q, max_items=5)
        f_wiki = pool.submit(fetch_wikipedia_facts, ref_q, max_items=3)
        f_ia = pool.submit(fetch_duckduckgo_instant, ref_q)
        urls = f_ddg.result()
        news = f_news.result()
        wiki = f_wiki.result()
        instant = f_ia.result()

    pages: list[dict[str, Any]] = []
    if urls:
        with ThreadPoolExecutor(max_workers=min(4, len(urls))) as pool:
            futs = [pool.submit(_fetch_html_url, u, 4.0) for _t, u in urls[:max_pages]]
            for (title_hint, u), fut in zip(urls[:max_pages], futs):
                try:
                    raw = fut.result()
                    if raw:
                        distilled = extract_html_readable_and_tables(raw, url=u)
                        if not distilled["title"]:
                            distilled["title"] = title_hint
                        if distilled["text"] or distilled["tables"]:
                            pages.append(distilled)
                except Exception:
                    continue

    sections: list[str] = []
    if instant:
        sections.append("INSTANT SUMMARY:\n" + "\n".join(f"- {s}" for s in instant[:4]))
    if news:
        sections.append(
            "RECENT NEWS:\n" + "\n".join(f"- {n['title']} ({n.get('source', '')})" for n in news[:5])
        )
    if wiki:
        sections.append("REFERENCE FACTS:\n" + "\n".join(f"- {w['title']}" for w in wiki[:3]))
    all_tables: list[list[list[str]]] = []
    for p in pages:
        if p["text"]:
            snippet = re.sub(r"\s+", " ", p["text"])[:700]
            sections.append(f"PAGE [{p['title'][:70]}] ({p['url']}):\n{snippet}")
        if p["tables"]:
            all_tables.extend(p["tables"])

    compiled = "\n\n".join(sections).strip() or f"No external pages reachable for {clean_q!r}."
    bb.put(
        kind="research",
        title=f"Deep Research: {clean_q}",
        content=compiled,
        metadata={"query": clean_q, "pages_read": len(pages), "news_count": len(news)},
    )
    if all_tables:
        top_tbl = all_tables[0]
        bb.put(
            kind="table",
            title=f"Extracted Table: {clean_q}",
            content="\n".join(" | ".join(r) for r in top_tbl[:20]),
            metadata={"query": clean_q, "rows": top_tbl},
        )
    return {
        "query": clean_q,
        "pages_read": len(pages),
        "news_count": len(news),
        "tables_found": len(all_tables),
        "compiled_text": compiled,
    }
