"""Hybrid Semantic Browser DOM Bridge (~100-300 ms exact web control).

Transport priority:
1. Connected MV3 Browser Extension over `ws://127.0.0.1:8765/ws/browser` (cross-platform: macOS, Windows, Linux).
2. Zero-install macOS AppleScript JS bridge for `Safari`, `Google Chrome`, `Opera`, `Brave Browser`, `Arc`, `Microsoft Edge`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import sys
import uuid
from typing import Any, Optional

from .base import UIElement

log = logging.getLogger(__name__)

SUPPORTED_MACOS_BROWSERS: dict[str, str] = {
    "safari": "Safari",
    "google chrome": "Google Chrome",
    "chrome": "Google Chrome",
    "opera": "Opera",
    "brave browser": "Brave Browser",
    "brave": "Brave Browser",
    "arc": "Arc",
    "microsoft edge": "Microsoft Edge",
}

# Injected read-only DOM distiller: tags visible interactive controls with data-dot-id
_EXTRACT_DOM_JS = r"""
(function() {
  var sel = 'a[href],button,input,textarea,select,[role="button"],[role="link"],[role="tab"],[role="menuitem"],[contenteditable="true"]';
  var nodes = document.querySelectorAll(sel);
  var out = [];
  var seq = 1;
  var vw = window.innerWidth || 1280;
  var vh = window.innerHeight || 800;
  var sx = window.screenX || 0;
  var sy = (window.screenY || 0) + Math.max(0, (window.outerHeight || vh) - vh);
  for (var i = 0; i < nodes.length && out.length < 55; i++) {
    var el = nodes[i];
    var r = el.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) continue;
    if (r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) continue;
    var st = window.getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity || '1') < 0.05) continue;
    var tag = (el.tagName || '').toLowerCase();
    var type = ((el.getAttribute('type') || '') + '').toLowerCase();
    var isPw = (tag === 'input' && type === 'password');
    var label = (
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('title') ||
      (el.innerText || '')
    ).replace(/\s+/g, ' ').trim().slice(0, 80);
    if (!label && tag !== 'input' && tag !== 'textarea' && !el.isContentEditable) continue;
    var role = isPw ? 'password' : (tag === 'a' ? 'DOMLink' : (tag === 'input' || tag === 'textarea' || el.isContentEditable ? 'DOMInput' : 'DOMButton'));
    var val = (!isPw && typeof el.value === 'string' && el.value) ? el.value.slice(0, 50) : null;
    el.setAttribute('data-dot-id', String(seq));
    out.push({
      dom_id: seq,
      role: role,
      label: label || role,
      value: val,
      is_password: isPw,
      x: Math.round(sx + r.left + r.width / 2),
      y: Math.round(sy + r.top + r.height / 2),
      w: Math.round(r.width),
      h: Math.round(r.height)
    });
    seq++;
  }
  return JSON.stringify(out);
})()
""".strip()


def _build_act_js(dom_id: int, action: str, text: Optional[str], clear: bool, submit: bool) -> str:
    payload = json.dumps({
        "id": int(dom_id),
        "action": action,
        "text": text or "",
        "clear": bool(clear),
        "submit": bool(submit),
    })
    return (
        "(function(p){"
        "var el=document.querySelector('[data-dot-id=\"'+p.id+'\"]');"
        "if(!el)return 'ERR:element_not_found';"
        "el.scrollIntoView({block:'center',inline:'center'});"
        "el.focus();"
        "if(p.action==='click'){el.click();return 'clicked '+(el.innerText||el.getAttribute('aria-label')||el.tagName).trim().slice(0,60);}"
        "if(p.action==='type'){"
        "if(el.isContentEditable){if(p.clear)el.innerText='';el.innerText=(el.innerText||'')+p.text;el.dispatchEvent(new InputEvent('input',{bubbles:true,data:p.text}));}"
        "else{"
        "var proto=el.tagName==='TEXTAREA'?window.HTMLTextAreaElement.prototype:window.HTMLInputElement.prototype;"
        "var setter=Object.getOwnPropertyDescriptor(proto,'value');"
        "var nextVal=p.clear?p.text:((el.value||'')+p.text);"
        "if(setter&&setter.set)setter.set.call(el,nextVal);else el.value=nextVal;"
        "el.dispatchEvent(new Event('input',{bubbles:true}));"
        "el.dispatchEvent(new Event('change',{bubbles:true}));"
        "}"
        "if(p.submit){"
        "el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}));"
        "if(el.form&&el.form.requestSubmit)el.form.requestSubmit();"
        "}"
        "return 'typed '+p.text.length+' chars into DOM ['+p.id+']'+(p.submit?' + Enter':'');"
        "}"
        "return 'ERR:unknown_action';"
        f"}})({payload})"
    )


def is_browser_app(app_name: Optional[str]) -> bool:
    if not app_name:
        return False
    low = app_name.strip().lower()
    return low in SUPPORTED_MACOS_BROWSERS or any(b in low for b in ("chrome", "safari", "opera", "brave", "firefox", "edge", "arc"))


def _run_macos_browser_js(app_name: str, js_code: str, timeout: float = 2.5) -> Optional[str]:
    if sys.platform != "darwin":
        return None
    low = app_name.strip().lower()
    target_app = SUPPORTED_MACOS_BROWSERS.get(low)
    if not target_app:
        for k, v in SUPPORTED_MACOS_BROWSERS.items():
            if k in low:
                target_app = v
                break
    if not target_app:
        return None

    escaped = js_code.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    if target_app == "Safari":
        script = f'tell application "Safari" to do JavaScript "{escaped}" in front document'
    else:
        script = f'tell application "{target_app}" to execute active tab of front window javascript "{escaped}"'

    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout, check=False)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except Exception as e:
        log.debug("AppleScript JS unavailable in %s: %s", target_app, e)
    return None


class BrowserExtensionHub:
    """WebSocket bridge for the cross-platform Dot MV3 Browser Extension."""

    def __init__(self) -> None:
        self._clients: set[Any] = set()
        self._pending: dict[str, asyncio.Future[Any]] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    @property
    def has_connected_extension(self) -> bool:
        return len(self._clients) > 0

    def register(self, ws: Any, loop: asyncio.AbstractEventLoop) -> None:
        self._clients.add(ws)
        self._loop = loop

    def unregister(self, ws: Any) -> None:
        self._clients.discard(ws)

    def handle_incoming(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except Exception:
            return
        req_id = msg.get("id")
        if req_id and req_id in self._pending:
            fut = self._pending.pop(req_id)
            if not fut.done():
                fut.set_result(msg.get("result"))

    async def request_async(self, method: str, params: dict[str, Any], timeout: float = 1.8) -> Optional[Any]:
        if not self._clients:
            return None
        ws = next(iter(self._clients))
        req_id = uuid.uuid4().hex[:10]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout=timeout)
        except Exception:
            self._pending.pop(req_id, None)
            return None

    def request_from_worker_thread(self, method: str, params: dict[str, Any], timeout: float = 1.8) -> Optional[Any]:
        if not self._clients or self._loop is None or not self._loop.is_running():
            return None
        try:
            fut = asyncio.run_coroutine_threadsafe(self.request_async(method, params, timeout=timeout), self._loop)
            return fut.result(timeout=timeout + 0.3)
        except Exception:
            return None


BROWSER_HUB = BrowserExtensionHub()


def parse_dom_nodes(raw_json: str, start_id: int = 1) -> list[UIElement]:
    try:
        items = json.loads(raw_json)
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    out: list[UIElement] = []
    for idx, item in enumerate(items, start=start_id):
        if not isinstance(item, dict):
            continue
        out.append(
            UIElement(
                id=idx,
                role=str(item.get("role") or "DOMButton"),
                label=str(item.get("label") or "Element")[:80],
                x=int(item.get("x") or 0),
                y=int(item.get("y") or 0),
                width=max(8, int(item.get("w") or 24)),
                height=max(8, int(item.get("h") or 24)),
                value=str(item["value"])[:50] if item.get("value") else None,
                source="dom",
                dom_id=int(item.get("dom_id") or (idx - start_id + 1)),
                is_password=bool(item.get("is_password", False)),
            )
        )
    return out


def extract_browser_dom_elements(app_name: Optional[str], start_id: int = 1) -> list[UIElement]:
    """Extract live interactive DOM controls via connected MV3 extension or macOS AppleScript JS."""
    if not is_browser_app(app_name):
        return []

    # 1. Cross-platform MV3 WebSocket Extension (fastest, works on Windows/Linux/macOS)
    ext_res = BROWSER_HUB.request_from_worker_thread("dom.extract", {})
    if isinstance(ext_res, str) and ext_res.startswith("["):
        els = parse_dom_nodes(ext_res, start_id=start_id)
        if els:
            return els

    # 2. Zero-install macOS AppleScript JS bridge
    if app_name:
        js_out = _run_macos_browser_js(app_name, _EXTRACT_DOM_JS)
        if js_out and js_out.startswith("["):
            return parse_dom_nodes(js_out, start_id=start_id)
    return []


def switch_browser_tab(app_name: Optional[str], tab_query: str) -> Optional[str]:
    """Activate an open browser tab whose title or URL matches `tab_query` (macOS AppleScript)."""
    if sys.platform != "darwin":
        return None
    q_words = [w for w in re.split(r"[^a-z0-9]+", tab_query.lower()) if len(w) >= 2 and w not in {"tab", "page", "open", "go", "to"}]
    if not q_words:
        return None

    candidates: list[str] = []
    if app_name:
        low = app_name.strip().lower()
        for k, v in SUPPORTED_MACOS_BROWSERS.items():
            if k in low and v not in candidates:
                candidates.append(v)
    for fallback_app in ("Opera", "Google Chrome", "Safari", "Brave Browser", "Arc"):
        if fallback_app not in candidates:
            candidates.append(fallback_app)

    # Probe frontmost matching browser first (or running browsers)
    q_json = json.dumps(q_words)
    for b_app in candidates:
        if b_app == "Safari":
            script = (
                f'if application "Safari" is running then\n'
                f'  tell application "Safari"\n'
                f'    repeat with w in windows\n'
                f'      repeat with i from 1 to (count of tabs of w)\n'
                f'        set t to tab i of w\n'
                f'        set hay to ((name of t as text) & " " & (URL of t as text))\n'
                f'        if {" and ".join(f"(hay contains {json.dumps(w)})" for w in q_words)} then\n'
                f'          set current tab of w to t\n'
                f'          set index of w to 1\n'
                f'          activate\n'
                f'          return "switched to Safari tab: " & (name of t as text)\n'
                f'        end if\n'
                f'      end repeat\n'
                f'    end repeat\n'
                f'  end tell\n'
                f'end if'
            )
        else:
            script = (
                f'if application "{b_app}" is running then\n'
                f'  tell application "{b_app}"\n'
                f'    repeat with w in windows\n'
                f'      repeat with i from 1 to (count of tabs of w)\n'
                f'        set t to tab i of w\n'
                f'        set hay to ((title of t as text) & " " & (URL of t as text))\n'
                f'        if {" and ".join(f"(hay contains {json.dumps(w)})" for w in q_words)} then\n'
                f'          set active tab index of w to i\n'
                f'          set index of w to 1\n'
                f'          activate\n'
                f'          return "switched to {b_app} tab: " & (title of t as text)\n'
                f'        end if\n'
                f'      end repeat\n'
                f'    end repeat\n'
                f'  end tell\n'
                f'end if'
            )
        try:
            r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=2.5, check=False)
            if r.returncode == 0 and r.stdout.strip():
                _ = q_json
                return r.stdout.strip()[:120]
        except Exception:
            continue
    return None


def perform_browser_dom_action(
    app_name: Optional[str],
    *,
    dom_id: int,
    action: str,
    text: Optional[str] = None,
    clear: bool = False,
    submit: bool = False,
) -> str:
    """Execute a direct semantic click or input fill on `[data-dot-id=dom_id]`."""
    js = _build_act_js(dom_id=dom_id, action=action, text=text, clear=clear, submit=submit)

    ext_res = BROWSER_HUB.request_from_worker_thread("dom.eval", {"code": js})
    if isinstance(ext_res, str) and ext_res and not ext_res.startswith("ERR:"):
        return ext_res

    if app_name:
        out = _run_macos_browser_js(app_name, js)
        if out and not out.startswith("ERR:"):
            return out
        if out and out.startswith("ERR:"):
            raise RuntimeError(f"DOM action failed ({out})")
    raise RuntimeError("Browser DOM bridge unavailable for active tab")
