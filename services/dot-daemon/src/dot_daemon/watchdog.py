"""Recurring Daemon Watchdogs (Price Alerts, Page Checks, Scheduled Agent Runs).

Persisted encrypted inside `~/.dot/vault.enc` (`VaultData.watchdogs`) and ticked
inside Dot's FastAPI daemon lifespan loop without any manual trigger.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import os
import re
import secrets
import subprocess
import sys
from typing import Any, Awaitable, Callable, Optional

import httpx

from .blackboard import GLOBAL_BLACKBOARD, BlackboardStore
from .security.vault import AdminVault
from .trace import log_trace

log = logging.getLogger(__name__)

_CRYPTO_SYMBOLS: dict[str, str] = {
    "bitcoin": "BTC",
    "btc": "BTC",
    "ethereum": "ETH",
    "eth": "ETH",
    "solana": "SOL",
    "sol": "SOL",
    "dogecoin": "DOGE",
    "doge": "DOGE",
    "ripple": "XRP",
    "xrp": "XRP",
}
_STOCK_SYMBOLS: dict[str, str] = {
    "apple": "AAPL",
    "aapl": "AAPL",
    "nvidia": "NVDA",
    "nvda": "NVDA",
    "tesla": "TSLA",
    "tsla": "TSLA",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "googl": "GOOGL",
    "microsoft": "MSFT",
    "msft": "MSFT",
    "amazon": "AMZN",
    "amzn": "AMZN",
    "meta": "META",
    "nifty": "^NSEI",
    "nifty50": "^NSEI",
    "sensex": "^BSESN",
    "reliance": "RELIANCE.NS",
    "tcs": "TCS.NS",
    "infy": "INFY.NS",
    "gold": "GC=F",
}

_INTERVAL_RE = re.compile(
    r"\bevery\s+(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)\b",
    re.IGNORECASE,
)
_BELOW_RE = re.compile(
    r"\b(?:drops?\s+below|falls?\s+below|below|under|<|<=)\s*[$₹]?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|m)?\b",
    re.IGNORECASE,
)
_ABOVE_RE = re.compile(
    r"\b(?:rises?\s+above|goes?\s+above|above|over|>|>=)\s*[$₹]?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|m)?\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"(https?://\S+)", re.IGNORECASE)


def _scale_number(num_str: str, suffix: Optional[str]) -> float:
    val = float(num_str.replace(",", ""))
    suf = (suffix or "").lower()
    if suf == "k":
        val *= 1_000.0
    elif suf == "m":
        val *= 1_000_000.0
    return val


def parse_watchdog_goal(goal: str, *, default_interval_s: int = 900) -> dict[str, Any]:
    """Parse natural watchdog request into `{kind, label, check_goal, target, condition_op, threshold, interval_seconds}`."""
    raw = (goal or "").strip()
    low = raw.lower()

    interval_s = max(60, int(default_interval_s or 900))
    m_int = _INTERVAL_RE.search(raw)
    if m_int:
        qty = int(m_int.group(1))
        unit = m_int.group(2).lower()
        if unit.startswith("s"):
            interval_s = max(15, qty)
        elif unit.startswith("m"):
            interval_s = max(60, qty * 60)
        elif unit.startswith("h"):
            interval_s = max(60, qty * 3600)
    elif "hourly" in low or "every hour" in low:
        interval_s = 3600

    # Strip schedule phrase from inner check goal so agent runs do not recursively schedule another watchdog
    check_goal = _INTERVAL_RE.sub("", raw)
    check_goal = re.sub(r"\b(?:set\s+(?:up\s+)?a\s+watchdog|watch|monitor)\s*(?:to|for)?\s*", "", check_goal, flags=re.IGNORECASE)
    check_goal = re.sub(r"\s{2,}", " ", check_goal).strip(" ,.-") or raw

    condition_op = "always"
    threshold: Optional[float] = None
    m_b = _BELOW_RE.search(raw)
    m_a = _ABOVE_RE.search(raw)
    if m_b:
        condition_op = "below"
        threshold = _scale_number(m_b.group(1), m_b.group(2))
    elif m_a:
        condition_op = "above"
        threshold = _scale_number(m_a.group(1), m_a.group(2))

    # Detect fast price asset symbol (BTC, ETH, NVDA, RELIANCE, etc.)
    asset_target = ""
    for kw, sym in {**_CRYPTO_SYMBOLS, **_STOCK_SYMBOLS}.items():
        if re.search(rf"\b{re.escape(kw)}\b", low):
            asset_target = sym
            break
    if not asset_target:
        m_tk = re.search(r"\b([A-Z]{2,6})\b(?:\s+stock|\s+price|\s+shares)", raw)
        if m_tk:
            asset_target = m_tk.group(1)

    m_url = _URL_RE.search(raw)
    if asset_target and (threshold is not None or "price" in low):
        kind = "price_alert"
        target = asset_target
        op_desc = f"{'<' if condition_op == 'below' else '>'} {threshold:g}" if threshold is not None else "price check"
        label = f"{target} {op_desc}"
    elif m_url:
        kind = "web_check"
        target = m_url.group(1).rstrip(".,)")
        condition_op = "contains"
        label = target[:48]
    else:
        kind = "agent_goal"
        target = "ConfirmTkt" if "confirmtkt" in low else ("IRCTC" if "irctc" in low else "")
        label = check_goal[:52]

    return {
        "kind": kind,
        "label": label[:64],
        "goal": raw[:240],
        "check_goal": check_goal[:240],
        "target": target[:160],
        "condition_op": condition_op,
        "threshold": threshold,
        "interval_seconds": min(interval_s, 86400),
    }


async def fetch_asset_price(symbol: str, *, client: Optional[httpx.AsyncClient] = None) -> tuple[Optional[float], str]:
    """Fetch live USD/INR spot price via Coinbase (crypto) or Yahoo Finance chart JSON."""
    sym = (symbol or "").strip().upper()
    if not sym:
        return None, ""
    sym_mapped = _CRYPTO_SYMBOLS.get(sym.lower()) or _STOCK_SYMBOLS.get(sym.lower()) or sym

    own_client = client is None
    hc = client or httpx.AsyncClient(timeout=5.5, follow_redirects=True, headers={"User-Agent": "DotOSAgent/0.4"})
    try:
        if sym_mapped in set(_CRYPTO_SYMBOLS.values()):
            r = await hc.get(f"https://api.coinbase.com/v2/prices/{sym_mapped}-USD/spot")
            if r.status_code == 200:
                amt = float(r.json()["data"]["amount"])
                return amt, "USD"
        # Yahoo Finance v8 chart API (works without API key for stocks, ETFs, .NS, crypto, indices)
        yf_sym = f"{sym_mapped}-USD" if sym_mapped in set(_CRYPTO_SYMBOLS.values()) else sym_mapped
        r = await hc.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{yf_sym}", params={"interval": "1m", "range": "1d"})
        if r.status_code == 200:
            meta = r.json()["chart"]["result"][0]["meta"]
            price = float(meta["regularMarketPrice"])
            curr = str(meta.get("currency") or "USD")
            return price, curr
    except Exception as e:
        log.debug("asset price lookup failed for %s: %s", sym_mapped, e)
    finally:
        if own_client:
            await hc.aclose()
    return None, ""


class WatchdogManager:
    """Evaluates scheduled recurring watchdogs on Dot's daemon loop."""

    def __init__(
        self,
        vault: AdminVault,
        scheduler: Any,
        *,
        runtime: Any = None,
        blackboard: Optional[BlackboardStore] = None,
        poll_interval_s: float = 5.0,
        price_fetcher: Optional[Callable[[str], Awaitable[tuple[Optional[float], str]]]] = None,
    ) -> None:
        self.vault = vault
        self.scheduler = scheduler
        self.rt = runtime
        self.bb = blackboard or GLOBAL_BLACKBOARD
        self.poll_interval_s = max(0.05, float(poll_interval_s))
        self._price_fetcher = price_fetcher or fetch_asset_price
        self._running = False
        self._in_flight: set[str] = set()

    def list_watchdogs(self) -> list[dict[str, Any]]:
        return self.vault.get_watchdogs()

    def add_watchdog(
        self,
        goal: str,
        *,
        label: Optional[str] = None,
        interval_minutes: Optional[int] = None,
        kind: Optional[str] = None,
        target: Optional[str] = None,
        condition_op: Optional[str] = None,
        threshold: Optional[float] = None,
        match_text: Optional[str] = None,
    ) -> dict[str, Any]:
        parsed = parse_watchdog_goal(goal)
        if interval_minutes is not None:
            parsed["interval_seconds"] = max(15, min(int(interval_minutes) * 60, 86400))
        if kind:
            parsed["kind"] = kind.strip()
        if target:
            parsed["target"] = target.strip()[:160]
        if condition_op:
            parsed["condition_op"] = condition_op.strip()
        if threshold is not None:
            parsed["threshold"] = float(threshold)
        if label and label.strip():
            parsed["label"] = label.strip()[:64]
        now = datetime.now(timezone.utc)
        entry = {
            "id": f"wd-{secrets.token_hex(4)}",
            "enabled": True,
            "match_text": (match_text or "").strip()[:120],
            "created_at": now.isoformat(),
            "last_run_at": None,
            "next_run_at": (now + timedelta(seconds=parsed["interval_seconds"])).isoformat(),
            "last_result": "scheduled",
            "last_value": None,
            "run_count": 0,
            "triggered_count": 0,
            "was_triggered": False,
            **parsed,
        }
        saved = self.vault.upsert_watchdog(entry)
        log_trace("watchdog_created", id=saved["id"], kind=saved["kind"], interval_s=saved["interval_seconds"], label=saved["label"])
        return saved

    def remove_watchdog(self, watchdog_id: str) -> bool:
        return self.vault.delete_watchdog(watchdog_id)

    async def evaluate_one(self, w: dict[str, Any]) -> dict[str, Any]:
        """Execute a single watchdog check and return `{triggered, summary, value}`."""
        kind = str(w.get("kind") or "agent_goal")
        triggered = False
        summary = ""
        value_out: Any = None

        if kind == "price_alert":
            sym = str(w.get("target") or "")
            price, curr = await self._price_fetcher(sym)
            if price is None:
                summary = f"{sym}: price unavailable"
            else:
                value_out = round(price, 4)
                op = str(w.get("condition_op") or "always")
                thresh = w.get("threshold")
                summary = f"{sym} = {price:,.2f} {curr}".strip()
                if thresh is not None:
                    tval = float(thresh)
                    if op == "below" and price <= tval:
                        triggered = True
                        summary = f"ALERT: {sym} dropped to {price:,.2f} {curr} (<= {tval:,.2f})"
                    elif op == "above" and price >= tval:
                        triggered = True
                        summary = f"ALERT: {sym} rose to {price:,.2f} {curr} (>= {tval:,.2f})"
        elif kind == "web_check":
            from .os_control.web_engine import extract_url_content

            url = str(w.get("target") or "")
            res = await asyncio.to_thread(extract_url_content, url, 3500)
            txt = str(res.get("text") or "")
            needle = str(w.get("match_text") or w.get("check_goal") or "").strip().lower()
            value_out = len(txt)
            if needle and needle in txt.lower():
                triggered = True
                summary = f"ALERT: {w.get('label') or url} matched {needle!r}"
            else:
                summary = f"Checked {url[:48]} ({len(txt)} chars, no match yet)"
        else:
            # Recurring OS/browser/research goal dispatched via TaskScheduler
            if self.scheduler is not None:
                check_goal = str(w.get("check_goal") or w.get("goal") or "").strip()
                rec = self.scheduler.submit(check_goal, input_source="watchdog")
                summary = f"Dispatched {rec.id} [{rec.mode}]: {check_goal[:80]}"
            else:
                summary = "No scheduler attached"

        now = datetime.now(timezone.utc)
        interval_s = max(15, int(w.get("interval_seconds") or 900))
        updated = dict(w)
        updated["last_run_at"] = now.isoformat()
        updated["next_run_at"] = (now + timedelta(seconds=interval_s)).isoformat()
        updated["last_result"] = summary[:200]
        updated["last_value"] = value_out
        updated["run_count"] = int(w.get("run_count") or 0) + 1
        was_trig = bool(w.get("was_triggered", False))
        if triggered:
            updated["triggered_count"] = int(w.get("triggered_count") or 0) + 1
        updated["was_triggered"] = triggered
        self.vault.upsert_watchdog(updated)

        log_trace("watchdog_tick", id=updated["id"], triggered=triggered, summary=summary)
        if triggered and not was_trig:
            await self._notify_alert(updated, summary)
        return {"triggered": triggered, "summary": summary, "value": value_out, "watchdog": updated}

    async def _notify_alert(self, w: dict[str, Any], summary: str) -> None:
        self.bb.put(
            key=f"watchdog-{w['id']}",
            kind="watchdog_alert",
            title=f"Watchdog Alert: {w.get('label', w['id'])}",
            content=summary,
            metadata={"watchdog_id": w["id"], "target": w.get("target")},
        )
        if sys.platform == "darwin" and not os.environ.get("PYTEST_CURRENT_TEST"):
            esc = summary.replace('"', '\\"')[:160]
            ttl = str(w.get("label") or "Dot Watchdog Alert").replace('"', '\\"')[:60]
            try:
                subprocess.run(
                    ["osascript", "-e", f'display notification "{esc}" with title "{ttl}"'],
                    capture_output=True, timeout=3, check=False,
                )
            except Exception:
                pass
        if self.rt is not None:
            try:
                if getattr(self.rt, "hud", None) is not None and self.rt.hud.state == "DORMANT":
                    await self.rt.set_state(
                        "INTERACT",
                        label="Watchdog Alert",
                        message=summary[:480],
                        choices=["Dismiss"],
                        attention=True,
                    )
                if getattr(self.rt, "tts", None) is not None:
                    await self.rt.tts.speak(summary[:140])
            except Exception:
                pass

    async def run_due_once(self) -> int:
        now = datetime.now(timezone.utc)
        due = 0
        for w in self.list_watchdogs():
            if not w.get("enabled", True):
                continue
            wid = str(w.get("id") or "")
            if not wid or wid in self._in_flight:
                continue
            nxt_raw = w.get("next_run_at")
            if nxt_raw:
                try:
                    nxt = datetime.fromisoformat(str(nxt_raw).replace("Z", "+00:00"))
                    if nxt > now:
                        continue
                except Exception:
                    pass
            self._in_flight.add(wid)
            try:
                await self.evaluate_one(w)
                due += 1
            finally:
                self._in_flight.discard(wid)
        return due

    async def trigger_now(self, watchdog_id: str) -> Optional[dict[str, Any]]:
        for w in self.list_watchdogs():
            if w.get("id") == watchdog_id:
                return await self.evaluate_one(w)
        return None

    async def run_forever(self) -> None:
        self._running = True
        try:
            while self._running:
                try:
                    await self.run_due_once()
                except Exception as e:
                    log.debug("watchdog loop error: %s", e)
                await asyncio.sleep(self.poll_interval_s)
        except asyncio.CancelledError:
            self._running = False
            raise
