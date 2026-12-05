"""Windows adapter (Public Beta): foreground window via ctypes, app/URL/web launch, clipboard."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess
import time
import urllib.parse

from ..safety.tiers import ActionSpec
from .base import ScreenState, UINode, WindowInfo


class WindowsAdapter:  # pragma: no cover - exercised only on Windows
    name = "windows"

    def permissions(self) -> dict[str, bool]:
        return {"accessibility": True}

    def active_window(self) -> WindowInfo:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return WindowInfo(app_name=None, pid=int(pid.value), title=buf.value or None)

    def inspect_tree(self, max_depth: int = 3) -> UINode:
        return UINode(role="Window", title=self.active_window().title)

    def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
        from .browser_bridge import BROWSER_HUB, parse_dom_nodes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        sw = int(user32.GetSystemMetrics(0)) or 1920
        sh = int(user32.GetSystemMetrics(1)) or 1080
        win = self.active_window()
        els = []
        if BROWSER_HUB.has_connected_extension:
            raw = BROWSER_HUB.request_from_worker_thread("dom.extract", {})
            if isinstance(raw, str) and raw.startswith("["):
                els = parse_dom_nodes(raw, start_id=1)
        return ScreenState(window=win, screen_width=sw, screen_height=sh, elements=els)

    def perform(self, action: ActionSpec) -> str:
        if action.args.get("dry_run"):
            return f"dry-run ok: {action.kind}"
        k = action.kind
        a = action.args
        if k == "window.active":
            return str(self.active_window().title)
        if k == "url.open":
            url = str(a.get("url", "")).strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("url.open requires http(s) URL")
            os.startfile(url)  # type: ignore[attr-defined]
            return f"opened {url}"
        if k == "web.search":
            site = str(a.get("site", "youtube")).strip().lower()
            query = str(a.get("query", "")).strip()
            if not query:
                raise ValueError("web.search requires query")
            q = urllib.parse.quote_plus(query)
            url = f"https://www.google.com/search?q={q}" if "google" in site else f"https://www.youtube.com/results?search_query={q}"
            os.startfile(url)  # type: ignore[attr-defined]
            return f"searched {query!r} on {site}"
        if k == "media.play":
            from .media import resolve_youtube_watch_url

            query = str(a.get("query", "")).strip()
            if not query:
                raise ValueError("media.play requires query")
            watch_url, title = resolve_youtube_watch_url(query, sort_recent=bool(a.get("sort_recent", False)))
            os.startfile(watch_url)  # type: ignore[attr-defined]
            return f"playing {title!r} ({watch_url})" if title else f"opened {watch_url}"
        if k == "content.research_draft":
            from .research import fetch_recent_topic_snippets, synthesize_platform_draft

            topic = str(a.get("query", "")).strip()
            if not topic:
                raise ValueError("content.research_draft requires query/topic")
            platform = str(a.get("platform", "linkedin")).strip().lower()
            draft = synthesize_platform_draft(topic, platform=platform, snippets=fetch_recent_topic_snippets(topic))
            subprocess.run(["clip"], input=draft, text=True, timeout=3, check=False)
            return f"drafted {len(draft)} chars for {platform} & copied to clipboard"
        if k == "presentation.create":
            from .presentations import create_and_open_presentation

            topic = str(a.get("query") or a.get("topic") or "").strip()
            if not topic:
                raise ValueError("presentation.create requires topic")
            out_path, total, title = create_and_open_presentation(topic, slide_count=int(a.get("slide_count") or 4))
            return f"created & opened {total}-slide PPT {title!r} at {out_path}"
        if k == "document.create_docx":
            from .documents import create_and_open_docx

            out_path, title = create_and_open_docx(str(a.get("query") or a.get("topic") or ""))
            return f"created & opened Word report {title!r} at {out_path}"
        if k == "spreadsheet.create_xlsx":
            from .documents import create_and_open_xlsx

            out_path, nrows, title = create_and_open_xlsx(str(a.get("query") or a.get("topic") or ""))
            return f"created & opened Excel sheet {title!r} ({nrows} rows) at {out_path}"
        if k == "pdf.extract_text":
            from .documents import extract_pdf_document

            info = extract_pdf_document(str(a.get("path") or a.get("query") or ""))
            return f"extracted {info['pages']} pages from {info['name']}: {info['preview']}"
        if k == "web.deep_research":
            from .web_engine import parallel_web_research

            res = parallel_web_research(str(a.get("query") or ""))
            return f"researched {res['query']!r} ({res['pages_read']} pages)"
        if k == "web.extract_page":
            from .web_engine import extract_url_content

            res = extract_url_content(str(a.get("url") or ""))
            return f"extracted {res['title']!r}: {res['text'][:240]}"
        if k == "social.compose":
            platform = str(a.get("platform", "linkedin")).strip().lower()
            url = "https://x.com/compose/post" if platform in {"x", "twitter"} else "https://www.linkedin.com/feed/?shareActive=true"
            os.startfile(url)  # type: ignore[attr-defined]
            return f"opened {platform} composer (paste with Ctrl+V and review before posting)"
        if k == "app.open":
            app = str(a.get("app", "")).strip()
            if not app:
                raise ValueError("app.open requires a plain application name")
            subprocess.Popen(["cmd", "/c", "start", "", app], shell=False)
            return f"opened {app}"
        if k in {"browser.dom_click", "click"} and a.get("dom_id") is not None:
            from .browser_bridge import perform_browser_dom_action

            return perform_browser_dom_action("chrome", dom_id=int(a["dom_id"]), action="click")
        if k in {"browser.dom_type", "type.text"} and a.get("dom_id") is not None:
            from .browser_bridge import perform_browser_dom_action

            txt = action.text if action.text is not None else str(a.get("text", ""))
            return perform_browser_dom_action(
                "chrome", dom_id=int(a["dom_id"]), action="type",
                text=txt, clear=bool(a.get("clear", False)), submit=bool(a.get("submit", False)),
            )
        if k == "wait":
            secs = max(0.1, min(float(a.get("seconds", 1.0)), 5.0))
            time.sleep(secs)
            return f"waited {secs:.1f}s"
        raise NotImplementedError(f"{k} is in progress for Windows beta (full UIA input coming soon)")
