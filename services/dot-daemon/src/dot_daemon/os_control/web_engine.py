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
import xml.etree.ElementTree as ET

import httpx
from lxml import html as lxml_html

from ..blackboard import GLOBAL_BLACKBOARD, BlackboardStore
from .presentations import clean_reference_query, fetch_wikipedia_facts
from .research import fetch_recent_topic_snippets
from .web_atlas import build_cross_platform_compare_urls, detect_goal_category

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


def classify_research_domain(query: str) -> str:
    """Route research query to specialized high-signal source pools."""
    low = (query or "").lower()
    if any(
        k in low
        for k in (
            "paper", "arxiv", "benchmark", "llm", "ai ", "model", "python", "rust", "github",
            "library", "framework", "algorithm", "quantum", "react", "api", "sdk", "open source",
        )
    ):
        return "tech_science"
    if detect_goal_category(low) in {"train", "flight", "cinema", "cab", "food", "shopping"} or any(
        k in low for k in ("price", "compare", "best laptop", "best phone", "cheapest", "vs ", "review")
    ):
        return "comparison"
    if any(k in low for k in ("stock", "market", "gdp", "revenue", "inflation", "nse", "bse", "crypto", "startup", "funding")):
        return "finance_market"
    return "general"


def fetch_hackernews_snippets(query: str, *, max_items: int = 4, timeout: float = 3.0) -> list[str]:
    """Query HackerNews Algolia API (zero CAPTCHA, sub-second structured tech insights)."""
    out: list[str] = []
    try:
        r = httpx.get(
            "https://hn.algolia.com/api/v1/search",
            params={"query": clean_reference_query(query), "tags": "story", "hitsPerPage": max_items},
            timeout=timeout,
        )
        if r.status_code == 200:
            for hit in (r.json().get("hits") or [])[:max_items]:
                title = str(hit.get("title") or "").strip()
                pts = hit.get("points") or 0
                url = str(hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}")
                if title:
                    out.append(f"{title} ({pts} pts) — {url}")
    except Exception as e:
        log.debug("hn search skipped for %r: %s", query, e)
    return out


def fetch_github_repos(query: str, *, max_items: int = 3, timeout: float = 3.0) -> list[str]:
    """Find top GitHub repositories with star counts (zero API key)."""
    out: list[str] = []
    try:
        r = httpx.get(
            "https://api.github.com/search/repositories",
            params={"q": clean_reference_query(query), "sort": "stars", "per_page": max_items},
            headers={"Accept": "application/vnd.github+json", "User-Agent": "DotOSAgent/0.5"},
            timeout=timeout,
        )
        if r.status_code == 200:
            for item in (r.json().get("items") or [])[:max_items]:
                name = str(item.get("full_name") or "").strip()
                stars = item.get("stargazers_count") or 0
                desc = str(item.get("description") or "").strip()[:100]
                if name:
                    out.append(f"{name} ({stars:,}★): {desc}")
    except Exception as e:
        log.debug("github search skipped for %r: %s", query, e)
    return out


def fetch_arxiv_papers(query: str, *, max_items: int = 3, timeout: float = 3.5) -> list[str]:
    """Fetch recent ArXiv preprints when query touches research papers or technical topics."""
    out: list[str] = []
    try:
        r = httpx.get(
            "https://export.arxiv.org/api/query",
            params={"search_query": f"all:{clean_reference_query(query)}", "start": 0, "max_results": max_items},
            timeout=timeout,
        )
        if r.status_code == 200 and r.text:
            root = ET.fromstring(r.text)
            ns = {"a": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("a:entry", ns)[:max_items]:
                title = " ".join((entry.findtext("a:title", default="", namespaces=ns) or "").split())
                pub = (entry.findtext("a:published", default="", namespaces=ns) or "")[:10]
                if title:
                    out.append(f"[{pub}] {title}")
    except Exception as e:
        log.debug("arxiv search skipped for %r: %s", query, e)
    return out


def parallel_web_research(
    query: str,
    *,
    max_pages: int = 4,
    blackboard: Optional[BlackboardStore] = None,
) -> dict[str, Any]:
    """Run intelligent topic-routed multi-source search + extraction and publish to Blackboard."""
    clean_q = (query or "").strip()
    if not clean_q:
        raise ValueError("web.deep_research requires a query")
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
    ref_q = clean_reference_query(clean_q)
    domain_kind = classify_research_domain(clean_q)

    # Smart domain-routed DuckDuckGo query refinement
    ddg_q = clean_q
    if domain_kind == "comparison" and "price" not in clean_q.lower():
        ddg_q = f"{ref_q} price comparison specs review"

    with ThreadPoolExecutor(max_workers=6) as pool:
        f_ddg = pool.submit(search_duckduckgo_urls, ddg_q, max_urls=max_pages)
        f_news = pool.submit(fetch_recent_topic_snippets, ref_q, max_items=5)
        f_wiki = pool.submit(fetch_wikipedia_facts, ref_q, max_items=3)
        f_ia = pool.submit(fetch_duckduckgo_instant, ref_q)
        f_hn = pool.submit(fetch_hackernews_snippets, ref_q, max_items=4) if domain_kind == "tech_science" else None
        f_gh = pool.submit(fetch_github_repos, ref_q, max_items=3) if domain_kind == "tech_science" else None
        f_ax = pool.submit(fetch_arxiv_papers, ref_q, max_items=3) if domain_kind == "tech_science" and any(k in clean_q.lower() for k in ("paper", "arxiv", "research", "model", "algorithm")) else None

        urls = f_ddg.result()
        news = f_news.result()
        wiki = f_wiki.result()
        instant = f_ia.result()
        hn = f_hn.result() if f_hn is not None else []
        gh = f_gh.result() if f_gh is not None else []
        arxiv = f_ax.result() if f_ax is not None else []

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

    sections: list[str] = [f"RESEARCH ROUTE: {domain_kind}"]
    if instant:
        sections.append("INSTANT SUMMARY:\n" + "\n".join(f"- {s}" for s in instant[:4]))
    if hn:
        sections.append("TECHNICAL DISCUSSIONS (HN):\n" + "\n".join(f"- {h}" for h in hn))
    if gh:
        sections.append("TOP GITHUB REPOS:\n" + "\n".join(f"- {g}" for g in gh))
    if arxiv:
        sections.append("ARXIV PAPERS:\n" + "\n".join(f"- {a}" for a in arxiv))
    if news:
        sections.append(
            "RECENT NEWS:\n" + "\n".join(f"- {n['title']} ({n.get('source', '')})" for n in news[:5])
        )
    if wiki:
        sections.append("REFERENCE FACTS:\n" + "\n".join(f"- {w['title']}" for w in wiki[:3]))

    compare_targets = build_cross_platform_compare_urls(clean_q) if domain_kind == "comparison" else []
    if compare_targets:
        sections.append(
            "DIRECT COMPARISON PORTALS:\n" + "\n".join(f"- {name}: {url}" for name, url in compare_targets)
        )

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
        title=f"Deep Research ({domain_kind}): {clean_q}",
        content=compiled,
        metadata={"query": clean_q, "domain_kind": domain_kind, "pages_read": len(pages), "news_count": len(news)},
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
        "domain_kind": domain_kind,
        "pages_read": len(pages),
        "news_count": len(news),
        "tables_found": len(all_tables),
        "compare_targets": compare_targets,
        "compiled_text": compiled,
    }
