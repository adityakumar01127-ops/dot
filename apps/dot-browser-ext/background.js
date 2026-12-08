// Dot Browser DOM Bridge — Local-only MV3 Service Worker (127.0.0.1:8765)
const WS_URL = "ws://127.0.0.1:8765/ws/browser";
let ws = null;

const EXTRACT_FN = () => {
  const sel = [
    '[role="alert"]',
    ".ui-toast-detail",
    ".alert-danger",
    '[role="option"]',
    'li[class*="autocomplete"]',
    'li[class*="option"]',
    ".ui-autocomplete-list-item",
    '[role="gridcell"]',
    ".ui-datepicker td a",
    "a[href]",
    "button",
    "input",
    "textarea",
    "select",
    '[role="button"]',
    '[role="link"]',
    '[role="combobox"]',
    '[role="tab"]',
    '[role="menuitem"]',
    '[contenteditable="true"]',
  ].join(",");
  const nodes = document.querySelectorAll(sel);
  const raw = [];
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 800;
  const sx = window.screenX || 0;
  const sy = (window.screenY || 0) + Math.max(0, (window.outerHeight || vh) - vh);
  const modalSel = '[role="dialog"],[aria-modal="true"],.modal.show,.ui-dialog,.p-dialog,.cdk-overlay-pane';
  for (let i = 0; i < nodes.length && raw.length < 75; i++) {
    const el = nodes[i];
    const r = el.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) continue;
    if (r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) continue;
    const st = window.getComputedStyle(el);
    if (st.visibility === "hidden" || st.display === "none" || parseFloat(st.opacity || "1") < 0.05) continue;
    const cx = Math.min(vw - 2, Math.max(2, Math.round(r.left + r.width / 2)));
    const cy = Math.min(vh - 2, Math.max(2, Math.round(r.top + r.height / 2)));
    const topHit = document.elementFromPoint(cx, cy);
    if (topHit && topHit !== el && !el.contains(topHit) && !topHit.contains(el)) {
      const hitModal = topHit.closest ? topHit.closest(modalSel + ",.ui-widget-overlay,.modal-backdrop,.p-dialog-mask") : null;
      const myModal = el.closest ? el.closest(modalSel) : null;
      if (hitModal && hitModal !== myModal) continue;
    }
    const tag = (el.tagName || "").toLowerCase();
    const roleAttr = (el.getAttribute("role") || "").toLowerCase();
    const cls = typeof el.className === "string" ? el.className.toLowerCase() : "";
    const type = (el.getAttribute("type") || "").toLowerCase();
    const isPw = tag === "input" && type === "password";
    const label = (
      el.getAttribute("aria-label") ||
      el.getAttribute("placeholder") ||
      el.getAttribute("title") ||
      el.innerText ||
      ""
    )
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 80);
    if (!label && tag !== "input" && tag !== "textarea" && !el.isContentEditable) continue;
    const isAlert = roleAttr === "alert" || cls.indexOf("toast") !== -1 || cls.indexOf("alert-danger") !== -1;
    const isOption = roleAttr === "option" || cls.indexOf("autocomplete") !== -1;
    const inModal = Boolean(el.closest && el.closest(modalSel));
    const role = isPw
      ? "password"
      : isAlert
        ? "DOMAlert"
        : isOption
          ? "DOMOption"
          : tag === "a"
            ? "DOMLink"
            : tag === "input" || tag === "textarea" || el.isContentEditable
              ? "DOMInput"
              : "DOMButton";
    const val = !isPw && typeof el.value === "string" && el.value ? el.value.slice(0, 50) : null;
    const prio = isAlert || isOption || inModal ? 0 : 1;
    raw.push({
      el,
      prio,
      role,
      label: label || role,
      value: val,
      is_password: isPw,
      x: Math.round(sx + cx),
      y: Math.round(sy + cy),
      w: Math.round(r.width),
      h: Math.round(r.height),
    });
  }
  raw.sort((a, b) => a.prio - b.prio);
  const out = [];
  for (let j = 0; j < raw.length && out.length < 55; j++) {
    const it = raw[j];
    const id = j + 1;
    it.el.setAttribute("data-dot-id", String(id));
    out.push({
      dom_id: id,
      role: it.role,
      label: it.label,
      value: it.value,
      is_password: it.is_password,
      x: it.x,
      y: it.y,
      w: it.w,
      h: it.h,
    });
  }
  return JSON.stringify(out);
};

async function runInActiveTab(func, args = []) {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab || !tab.id || (tab.url && tab.url.startsWith("chrome://"))) return null;
  const results = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func, args });
  return results && results[0] ? results[0].result : null;
}

function connect() {
  try {
    ws = new WebSocket(WS_URL);
  } catch {
    setTimeout(connect, 3000);
    return;
  }
  ws.onmessage = async (ev) => {
    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch {
      return;
    }
    let result = null;
    try {
      if (msg.method === "dom.extract") {
        result = await runInActiveTab(EXTRACT_FN);
      } else if (msg.method === "dom.eval" && msg.params && msg.params.code) {
        result = await runInActiveTab((code) => {
          // Executed strictly from 127.0.0.1:8765 local daemon
          return (0, eval)(code);
        }, [msg.params.code]);
      }
    } catch (err) {
      result = `ERR:${String(err)}`;
    }
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result }));
    }
  };
  ws.onclose = () => setTimeout(connect, 3000);
  ws.onerror = () => ws.close();
}

connect();
