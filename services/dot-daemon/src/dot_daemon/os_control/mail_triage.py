"""Headless Email & Inbox Triage (Apple Mail + active Gmail tab).

Reads recent/unread inbox messages without stealing GUI focus, prioritizes
urgent/actionable threads, generates concise summaries + batch reply drafts,
and saves the full triage brief to Dot's Shared Blackboard.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
import re
import subprocess
import sys
from typing import Any, Optional

from ..blackboard import GLOBAL_BLACKBOARD, BlackboardStore

_URGENT_RE = re.compile(
    r"\b(urgent|asap|deadline|action\s+required|interview|offer|otp|verification|"
    r"invoice|payment\s+due|flight|train|pnr|ticket|exam|admit\s+card|tax|irs)\b",
    re.IGNORECASE,
)
_PROMO_RE = re.compile(
    r"\b(unsubscribe|newsletter|sale|discount|%\s*off|promo|marketing|webinar|digest)\b",
    re.IGNORECASE,
)
_REPLY_NEEDED_RE = re.compile(
    r"\b(please\s+(?:confirm|reply|send|review|share|let\s+me\s+know)|can\s+you|"
    r"could\s+you|rsvp|schedule|interview|follow[\s-]up|question|\?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MailItem:
    source: str  # "apple_mail" | "gmail"
    sender: str
    subject: str
    date: str
    unread: bool
    snippet: str
    priority: str = "fyi"  # "urgent" | "action" | "fyi" | "promo"
    suggested_reply: str = ""


def classify_mail_priority(sender: str, subject: str, snippet: str, unread: bool) -> tuple[str, bool]:
    """Return `(priority, needs_reply)` for one email item."""
    blob = f"{subject} {snippet}"
    if _URGENT_RE.search(blob):
        return "urgent", True
    if _PROMO_RE.search(blob) or "noreply" in sender.lower() or "no-reply" in sender.lower():
        return "promo", False
    if _REPLY_NEEDED_RE.search(blob):
        return "action", True
    return ("action" if unread else "fyi"), unread


def synthesize_reply_draft(sender: str, subject: str, snippet: str, instruction: str = "") -> str:
    """Create a crisp human-toned reply draft without making external network calls."""
    first_name = re.sub(r"[<\"].*", "", sender or "").strip().split(" ")[0].strip(" ,:") or "there"
    subj_low = (subject or "").lower()
    if instruction.strip():
        return f"Hi {first_name},\n\n{instruction.strip()}\n\nBest,\nAditya"
    if any(k in subj_low or k in (snippet or "").lower() for k in ("interview", "schedule", "call", "meeting")):
        return f"Hi {first_name},\n\nThanks for reaching out regarding {subject or 'the schedule'}. I'm available — please let me know the time slot that works best for you.\n\nBest regards"
    if any(k in subj_low for k in ("invoice", "payment", "receipt", "fee")):
        return f"Hi {first_name},\n\nThanks for sending this over. I've received {subject or 'the details'} and will review and follow up shortly.\n\nBest regards"
    return f"Hi {first_name},\n\nThanks for your email regarding {subject or 'this'}. Received — I will review and get back to you shortly.\n\nBest regards"


def parse_apple_mail_output(raw: str) -> list[dict[str, Any]]:
    """Parse tab/record-delimited AppleScript inbox dump safely."""
    items: list[dict[str, Any]] = []
    for rec in (raw or "").split("\x1e"):
        rec = rec.strip()
        if not rec:
            continue
        parts = rec.split("\x1f")
        if len(parts) < 4:
            continue
        sender, subject, date_str, read_flag = parts[0], parts[1], parts[2], parts[3]
        snippet = parts[4] if len(parts) > 4 else ""
        items.append({
            "source": "apple_mail",
            "sender": sender.strip()[:90],
            "subject": subject.strip()[:140] or "(no subject)",
            "date": date_str.strip()[:48],
            "unread": read_flag.strip().lower() in {"false", "unread", "0"},
            "snippet": re.sub(r"\s+", " ", snippet).strip()[:220],
        })
    return items


def read_apple_mail_inbox(*, limit: int = 10, unread_only: bool = False) -> list[dict[str, Any]]:
    """Read inbox summaries from Apple Mail headlessly on macOS."""
    if sys.platform != "darwin" or os.environ.get("PYTEST_CURRENT_TEST"):
        return []
    cap = max(1, min(int(limit or 10), 25))
    check = subprocess.run(
        ["osascript", "-e", 'if application "Mail" is running then return "1"\nreturn "0"'],
        capture_output=True, text=True, timeout=3, check=False,
    )
    if check.stdout.strip() != "1":
        return []
    script = (
        'tell application "Mail"\n'
        "  if (count of accounts) = 0 then return \"\"\n"
        "  set outList to {}\n"
        "  set rs to ASCII character 30\n"
        "  set fs to ASCII character 31\n"
        "  set msgs to messages of inbox\n"
        "  set totalCount to count of msgs\n"
        f"  set maxPick to {cap}\n"
        "  set picked to 0\n"
        "  repeat with i from 1 to totalCount\n"
        "    if picked >= maxPick then exit repeat\n"
        "    set m to item i of msgs\n"
        "    set isRead to read status of m\n"
        + ("    if isRead is false then\n" if unread_only else "")
        + '    set sn to ""\n'
        "    try\n"
        "      set cTxt to content of m\n"
        "      if (length of cTxt) > 180 then set cTxt to text 1 thru 180 of cTxt\n"
        "      set sn to cTxt\n"
        "    end try\n"
        "    set rowTxt to (sender of m as string) & fs & (subject of m as string) & fs & (date received of m as string) & fs & (isRead as string) & fs & sn\n"
        "    set end of outList to rowTxt\n"
        "    set picked to picked + 1\n"
        + ("    end if\n" if unread_only else "")
        + "  end repeat\n"
        "  set AppleScript's text item delimiters to rs\n"
        "  return outList as string\n"
        "end tell"
    )
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8, check=False)
    if r.returncode != 0:
        return []
    return parse_apple_mail_output(r.stdout)


def create_apple_mail_draft(to_addr: str, subject: str, body: str) -> bool:
    """Save an unsent Draft in Apple Mail (Tier 1 safe; never sends)."""
    if sys.platform != "darwin" or os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    esc = lambda s: (s or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", "\\n")
    subj_s = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    script = (
        'tell application "Mail"\n'
        f'  set msg to make new outgoing message with properties {{subject:"{esc(subj_s)}", content:"{esc(body)}", visible:false}}\n'
        "  tell msg\n"
        + (f'    make new to recipient at end of to recipients with properties {{address:"{esc(to_addr)}"}}\n' if "@" in to_addr else "")
        + "    save\n"
        "  end tell\n"
        "end tell"
    )
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=6, check=False)
    return r.returncode == 0


_GMAIL_READ_JS = r"""(function(){
  if (!location.hostname.includes('mail.google.com')) return '[]';
  var rows = Array.from(document.querySelectorAll('tr.zA')).slice(0, 15);
  var out = rows.map(function(tr){
    var unread = tr.classList.contains('zE');
    var senderEl = tr.querySelector('.yW span[email], .yW .yP, .yW .zF');
    var subjEl = tr.querySelector('.bog, .y6 span');
    var snipEl = tr.querySelector('.y2');
    var dateEl = tr.querySelector('.xW span[title], .xW');
    return {
      source: 'gmail',
      sender: (senderEl ? (senderEl.getAttribute('name') || senderEl.innerText || senderEl.getAttribute('email') || '') : '').trim().slice(0, 90),
      subject: (subjEl ? subjEl.innerText : '').trim().slice(0, 140),
      snippet: (snipEl ? snipEl.innerText.replace(/^\s*-\s*/, '') : '').trim().slice(0, 220),
      date: (dateEl ? (dateEl.getAttribute('title') || dateEl.innerText || '') : '').trim().slice(0, 48),
      unread: !!unread
    };
  }).filter(function(x){ return x.subject || x.sender; });
  return JSON.stringify(out);
})()"""


def parse_gmail_ax_row_texts(bits: list[str]) -> Optional[dict[str, Any]]:
    """Parse normalized text fragments collected from a Gmail WebKit/Chromium `AXRow`."""
    cleaned = [re.sub(r"[\u200b\xa0]+", " ", b).strip() for b in bits if b and b.strip()]
    if not cleaned:
        return None
    sender = cleaned[0][:90]
    rest = list(cleaned[1:])
    # Skip thread count integer badge right after sender (e.g. '2')
    if rest and rest[0].isdigit() and len(rest[0]) <= 3:
        rest = rest[1:]
    if not rest:
        return None

    date_str = ""
    if rest and (
        re.search(r"^(?:\d{1,2}:\d{2}\s*[APMapm]{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2})$", rest[-1])
    ):
        date_str = rest.pop(-1)[:48]

    # Strip Attachment markers while keeping real subject/snippet
    filtered = [x for x in rest if x not in {"-", "Attachment:"} and not re.search(r"\.(?:jpg|jpeg|png|pdf|zip|xlsx|docx|csv)$", x, re.I)]
    if not filtered:
        return None

    # First item is often Gmail's combined 'Subject - Snippet'; second item (if present) is cleaner subject
    subject = filtered[0]
    snippet = ""
    if len(filtered) >= 2 and filtered[1] and (filtered[1] in filtered[0] or filtered[0].startswith(filtered[1][:24])):
        subject = filtered[1]
        if len(filtered) >= 3:
            snippet = " ".join(filtered[2:])
        elif " - " in filtered[0]:
            snippet = filtered[0].split(" - ", 1)[1]
    elif " - " in filtered[0]:
        subject, snippet = filtered[0].split(" - ", 1)
    elif len(filtered) >= 2:
        snippet = " ".join(filtered[1:])

    return {
        "source": "gmail",
        "sender": sender,
        "subject": subject.strip()[:140] or "(no subject)",
        "snippet": re.sub(r"\s+", " ", snippet).strip()[:220],
        "date": date_str,
        "unread": False,
    }


def read_gmail_browser_ax(*, limit: int = 12, account_hint: str = "") -> tuple[list[dict[str, Any]], str]:
    """Read visible Gmail rows directly via macOS AXUIElement across open browsers (works in Opera/Safari without JS!)."""
    if sys.platform != "darwin" or os.environ.get("PYTEST_CURRENT_TEST"):
        return [], ""
    try:
        import AppKit  # type: ignore
        import ApplicationServices as AS  # type: ignore
        from .macos import _ax_attr
    except Exception:
        return [], ""

    hint_low = (account_hint or "").strip().lower()
    email_m = re.search(r"[\w.+-]+@[\w.-]+\.\w+", hint_low)
    acct_needle = email_m.group(0) if email_m else ""
    browsers = ("Opera", "Google Chrome", "Safari", "Brave Browser", "Arc", "Microsoft Edge")
    running = {str(a.localizedName()): int(a.processIdentifier()) for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications() if a.localizedName()}

    candidates: list[tuple[int, str, Any, str]] = []
    for bname in browsers:
        pid = running.get(bname)
        if not pid:
            continue
        ax_app = AS.AXUIElementCreateApplication(pid)
        try:
            AS.AXUIElementSetAttributeValue(ax_app, "AXEnhancedUserInterface", True)
            AS.AXUIElementSetAttributeValue(ax_app, "AXManualAccessibility", True)
        except Exception:
            pass
        wins = list(_ax_attr(AS, ax_app, AS.kAXWindowsAttribute) or [])
        if not wins:
            for extra_attr in (AS.kAXFocusedWindowAttribute, AS.kAXMainWindowAttribute):
                w_extra = _ax_attr(AS, ax_app, extra_attr)
                if w_extra is not None:
                    wins.append(w_extra)
                    break
        for w in wins[:6]:
            w_title = str(_ax_attr(AS, w, AS.kAXTitleAttribute) or "")
            # Locate Gmail AXWebArea inside this window
            found_wa: list[tuple[Any, str, str]] = []

            def _find_wa(node: Any, d: int = 0) -> None:
                if d > 12 or found_wa:
                    return
                r = str(_ax_attr(AS, node, AS.kAXRoleAttribute) or "")
                if r == "AXWebArea":
                    wt = str(_ax_attr(AS, node, AS.kAXTitleAttribute) or w_title or "")
                    wu = str(_ax_attr(AS, node, "AXURL") or "")
                    if "mail.google.com" in wu.lower() or "mail" in wt.lower() or "@" in wt:
                        found_wa.append((node, wt, wu))
                    return
                for c in (_ax_attr(AS, node, AS.kAXChildrenAttribute) or [])[:60]:
                    _find_wa(c, d + 1)

            _find_wa(w)
            for wa, wt, wu in found_wa:
                score = 1
                if acct_needle and acct_needle in (wt + " " + wu).lower():
                    score += 10
                elif "bmu" in hint_low and "bmu" in (wt + " " + wu).lower():
                    score += 5
                candidates.append((score, wt, wa, bname))

    if not candidates:
        return [], ""
    candidates.sort(key=lambda t: t[0], reverse=True)
    _score, win_title, target_wa, _bname = candidates[0]

    cap = max(1, min(int(limit or 12), 25))
    out: list[dict[str, Any]] = []

    def _walk_rows(node: Any, d: int = 0) -> None:
        if d > 22 or len(out) >= cap:
            return
        r = str(_ax_attr(AS, node, AS.kAXRoleAttribute) or "")
        if r == "AXRow":
            bits: list[str] = []

            def _collect(n: Any, dd: int = 0) -> None:
                if dd > 6 or len(bits) >= 12:
                    return
                rr = str(_ax_attr(AS, n, AS.kAXRoleAttribute) or "")
                t = str(
                    _ax_attr(AS, n, AS.kAXTitleAttribute)
                    or _ax_attr(AS, n, AS.kAXDescriptionAttribute)
                    or _ax_attr(AS, n, AS.kAXValueAttribute)
                    or ""
                ).strip()
                if rr in {"AXStaticText", "AXLink", "AXCell"} and t and t not in bits:
                    bits.append(t[:140])
                for cc in (_ax_attr(AS, n, AS.kAXChildrenAttribute) or [])[:20]:
                    _collect(cc, dd + 1)

            _collect(node)
            parsed = parse_gmail_ax_row_texts(bits)
            if parsed:
                out.append(parsed)
            return
        for c in (_ax_attr(AS, node, AS.kAXChildrenAttribute) or [])[:120]:
            _walk_rows(c, d + 1)

    _walk_rows(target_wa)
    return out, win_title


def read_gmail_browser_tab(*, limit: int = 12, unread_only: bool = False, account_hint: str = "") -> tuple[list[dict[str, Any]], str]:
    """Inspect any open Gmail tab across browsers via AppleScript JS (Chrome/Safari) or macOS AXUIElement (Opera + all browsers)."""
    if sys.platform != "darwin" or os.environ.get("PYTEST_CURRENT_TEST"):
        return [], ""
    # AppleScript JS works in Chrome/Brave/Edge/Arc/Safari (skip Opera, whose sdef disables `execute javascript`)
    browsers = ("Google Chrome", "Brave Browser", "Microsoft Edge", "Arc", "Safari")
    for app_name in browsers:
        if app_name == "Safari":
            script = (
                'if application "Safari" is running then tell application "Safari"\n'
                "  repeat with w in windows\n"
                "    repeat with t in tabs of w\n"
                '      if (URL of t) contains "mail.google.com" then return do JavaScript '
                + json.dumps(_GMAIL_READ_JS)
                + " in t\n"
                "    end repeat\n"
                "  end repeat\n"
                'end tell\nreturn "[]"'
            )
        else:
            script = (
                f'if application "{app_name}" is running then tell application "{app_name}"\n'
                "  repeat with w in windows\n"
                "    repeat with t in tabs of w\n"
                '      if (URL of t) contains "mail.google.com" then return execute t javascript '
                + json.dumps(_GMAIL_READ_JS)
                + "\n"
                "    end repeat\n"
                "  end repeat\n"
                'end tell\nreturn "[]"'
            )
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=6, check=False)
        if r.returncode != 0 or not r.stdout.strip():
            continue
        try:
            parsed = json.loads(r.stdout.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list) and parsed:
            if unread_only:
                unread_hits = [m for m in parsed if m.get("unread")]
                if unread_hits:
                    return unread_hits[: max(1, min(limit, 25))], ""
            return parsed[: max(1, min(limit, 25))], ""

    # Universal AXUIElement fallback (works immediately in Opera + Safari without Developer JS!)
    return read_gmail_browser_ax(limit=limit, account_hint=account_hint)


def triage_inbox_messages(
    raw_items: list[dict[str, Any]],
    *,
    query: str = "",
    account_label: str = "",
    draft_replies: bool = True,
    reply_instruction: str = "",
    save_apple_drafts: bool = False,
    blackboard: Optional[BlackboardStore] = None,
) -> dict[str, Any]:
    """Rank, summarize, and draft replies for fetched emails, saving brief to Blackboard."""
    # Strip email addresses before extracting topic keywords (an address is an inbox selector, not a subject filter)
    q_no_email = re.sub(r"[\w.+-]+@[\w.-]+\.\w+", " ", (query or "").strip().lower())
    stop = {
        "unread", "inbox", "email", "emails", "mail", "mails", "triage", "summarize", "summary",
        "check", "draft", "replies", "reply", "all", "latest", "recent", "gmail", "apple",
        "important", "points", "university", "college", "work", "personal", "give", "show", "read",
    }
    topic_terms = [t for t in re.findall(r"[a-z0-9]{3,}", q_no_email) if t not in stop]

    selected_raw = list(raw_items)
    if topic_terms and raw_items:
        narrowed = [
            raw for raw in raw_items
            if any(t in f"{raw.get('sender','')} {raw.get('subject','')} {raw.get('snippet','')}".lower() for t in topic_terms)
        ]
        if narrowed:
            selected_raw = narrowed

    triaged: list[MailItem] = []
    for raw in selected_raw:
        sender = str(raw.get("sender") or "")
        subject = str(raw.get("subject") or "(no subject)")
        snippet = str(raw.get("snippet") or "")
        date_str = str(raw.get("date") or "")
        unread = bool(raw.get("unread", False))
        source = str(raw.get("source") or "mail")
        prio, needs_reply = classify_mail_priority(sender, subject, snippet, unread)
        reply = synthesize_reply_draft(sender, subject, snippet, reply_instruction) if (draft_replies and needs_reply) else ""
        if reply and save_apple_drafts and source == "apple_mail":
            m_addr = re.search(r"[\w.+-]+@[\w.-]+\.\w+", sender)
            create_apple_mail_draft(m_addr.group(0) if m_addr else sender, subject, reply)
        triaged.append(MailItem(
            source=source,
            sender=sender,
            subject=subject,
            date=date_str,
            unread=unread,
            snippet=snippet,
            priority=prio,
            suggested_reply=reply,
        ))

    rank = {"urgent": 0, "action": 1, "fyi": 2, "promo": 3}
    triaged.sort(key=lambda m: (rank.get(m.priority, 9), 0 if m.unread else 1))

    include_draft_lines = bool(reply_instruction.strip() or re.search(r"\b(draft|repl(?:y|ies))\b", query or "", re.I))
    acct_tag = f" — {account_label}" if account_label else ""
    lines = [f"### Inbox Triage ({len(triaged)} emails{acct_tag})"]
    draft_count = 0
    for idx, m in enumerate(triaged, start=1):
        badge = m.priority.upper() + (" • UNREAD" if m.unread else "")
        when = f" ({m.date})" if m.date else ""
        snip = f" — {m.snippet[:95]}" if m.snippet and m.snippet.lower() not in m.subject.lower() else ""
        lines.append(f"{idx}. [{badge}] **{m.subject}** ({m.sender}{when}){snip}")
        if m.suggested_reply and draft_count < 4:
            draft_count += 1
            if include_draft_lines:
                one_line = m.suggested_reply.replace("\n", " ")[:140]
                lines.append(f"   Draft: {one_line}")

    summary_text = "\n".join(lines) if triaged else "No matching unread/recent emails found in open Apple Mail or Gmail."
    bb = blackboard or GLOBAL_BLACKBOARD
    bb.put(
        key=f"mail-triage-{len(triaged)}",
        kind="mail_triage",
        title=f"Inbox Triage ({len(triaged)} emails, {draft_count} reply drafts)",
        content=summary_text,
        metadata={
            "count": len(triaged),
            "draft_count": draft_count,
            "items": [asdict(m) for m in triaged[:12]],
        },
    )
    return {
        "count": len(triaged),
        "unread_count": sum(1 for m in triaged if m.unread),
        "draft_count": draft_count,
        "summary_text": summary_text,
        "items": [asdict(m) for m in triaged],
    }


def run_mail_triage(
    *,
    platform: str = "auto",
    query: str = "",
    limit: int = 15,
    unread_only: bool = True,
    draft_replies: bool = True,
    reply_instruction: str = "",
    save_apple_drafts: bool = False,
    blackboard: Optional[BlackboardStore] = None,
) -> dict[str, Any]:
    """Fetch emails from Gmail tab / Apple Mail headlessly and return structured triage."""
    plat = (platform or "auto").strip().lower()
    raw: list[dict[str, Any]] = []
    sources_checked: list[str] = []
    account_label = ""

    if plat in {"auto", "gmail", "apple_mail", "mail"}:
        if plat in {"apple_mail", "mail"}:
            mail_items = read_apple_mail_inbox(limit=limit, unread_only=unread_only)
            sources_checked.append("apple_mail")
            raw.extend(mail_items)
            if unread_only and not raw:
                raw.extend(read_apple_mail_inbox(limit=limit, unread_only=False))
        # Also read open Gmail tab if requested or if Apple Mail had 0 messages
        if plat in {"auto", "gmail"} or not raw:
            gmail_items, acct = read_gmail_browser_tab(limit=limit, unread_only=unread_only, account_hint=query)
            sources_checked.append("gmail")
            if acct and not account_label:
                account_label = acct[:72]
            raw.extend(gmail_items)
            if unread_only and not gmail_items:
                g2, acct2 = read_gmail_browser_tab(limit=limit, unread_only=False, account_hint=query)
                raw.extend(g2)
                if acct2 and not account_label:
                    account_label = acct2[:72]
        if plat == "auto" and not raw:
            mail_items = read_apple_mail_inbox(limit=limit, unread_only=unread_only)
            sources_checked.append("apple_mail")
            raw.extend(mail_items)
            if unread_only and not mail_items:
                raw.extend(read_apple_mail_inbox(limit=limit, unread_only=False))

    res = triage_inbox_messages(
        raw,
        query=query,
        account_label=account_label,
        draft_replies=draft_replies,
        reply_instruction=reply_instruction,
        save_apple_drafts=save_apple_drafts,
        blackboard=blackboard,
    )
    res["sources_checked"] = sources_checked
    return res
