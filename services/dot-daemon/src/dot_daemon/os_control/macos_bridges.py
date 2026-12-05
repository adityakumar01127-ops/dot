"""Zero-Click Native macOS App Bridges (Calendar, Reminders, Notes, Contacts, Shortcuts).

Executes directly via AppleScript / `/usr/bin/shortcuts` in the background without
moving the Admin's cursor or stealing window focus.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import html
import logging
import subprocess
import sys
from typing import Optional

from ..blackboard import GLOBAL_BLACKBOARD, BlackboardStore

log = logging.getLogger(__name__)


def _osa_escape(val: str) -> str:
    return (val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", "\\n")


def _parse_local_datetime(iso_or_hint: Optional[str]) -> datetime:
    now = datetime.now()
    if not iso_or_hint or not iso_or_hint.strip():
        return (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    raw = iso_or_hint.strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except Exception:
        return (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)


def build_calendar_applescript(
    title: str,
    start_dt: datetime,
    duration_minutes: int = 60,
    notes: str = "",
) -> str:
    dur_sec = max(5, min(int(duration_minutes or 60), 720)) * 60
    t_esc = _osa_escape(title.strip() or "Meeting")
    n_esc = _osa_escape(notes.strip())
    return (
        'tell application "Calendar"\n'
        "  set targetCal to first calendar\n"
        "  set startDate to current date\n"
        f"  set year of startDate to {start_dt.year}\n"
        f"  set month of startDate to {start_dt.month}\n"
        f"  set day of startDate to {start_dt.day}\n"
        f"  set hours of startDate to {start_dt.hour}\n"
        f"  set minutes of startDate to {start_dt.minute}\n"
        "  set seconds of startDate to 0\n"
        f"  set endDate to startDate + {dur_sec}\n"
        "  tell targetCal\n"
        f'    make new event at end with properties {{summary:"{t_esc}", start date:startDate, end date:endDate, description:"{n_esc}"}}\n'
        "  end tell\n"
        '  return "scheduled"\n'
        "end tell"
    )


def create_calendar_event(
    title: str,
    *,
    start_iso: Optional[str] = None,
    duration_minutes: int = 60,
    notes: str = "",
) -> str:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("calendar.create_event requires title")
    dt = _parse_local_datetime(start_iso)
    script = build_calendar_applescript(clean_title, dt, duration_minutes=duration_minutes, notes=notes)
    if sys.platform != "darwin":
        raise NotImplementedError("calendar.create_event requires macOS Calendar")
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"Calendar bridge error: {(r.stderr or r.stdout).strip()[:180]}")
    return f"scheduled {clean_title!r} on {dt.strftime('%Y-%m-%d %H:%M')} ({duration_minutes}m)"


def create_reminder(title: str, *, notes: str = "") -> str:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("reminder.create requires title")
    if sys.platform != "darwin":
        raise NotImplementedError("reminder.create requires macOS Reminders")
    t_esc = _osa_escape(clean_title)
    n_esc = _osa_escape(notes.strip())
    script = (
        'tell application "Reminders"\n'
        "  tell default list\n"
        f'    make new reminder with properties {{name:"{t_esc}", body:"{n_esc}"}}\n'
        "  end tell\n"
        '  return "added"\n'
        "end tell"
    )
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"Reminders bridge error: {(r.stderr or r.stdout).strip()[:180]}")
    return f"added reminder {clean_title!r}"


def create_apple_note(
    title: str,
    body: str,
    *,
    blackboard: Optional[BlackboardStore] = None,
) -> str:
    clean_title = (title or "Dot Note").strip()[:120]
    clean_body = (body or "").strip()
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
    if not clean_body:
        rel = bb.latest(kind="research") or bb.latest(kind="pdf_extract")
        if rel:
            clean_body = rel.content[:4000]
    html_body = (
        f"<h1>{html.escape(clean_title)}</h1>"
        + "".join(f"<p>{html.escape(ln)}</p>" for ln in (clean_body or clean_title).splitlines() if ln.strip())
    )
    if sys.platform != "darwin":
        raise NotImplementedError("notes.create requires macOS Notes")
    h_esc = _osa_escape(html_body)
    script = (
        'tell application "Notes"\n'
        "  tell default account\n"
        f'    make new note at folder "Notes" with properties {{body:"{h_esc}"}}\n'
        "  end tell\n"
        '  return "created"\n'
        "end tell"
    )
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"Notes bridge error: {(r.stderr or r.stdout).strip()[:180]}")
    bb.put(kind="note", title=clean_title, content=clean_body[:2000] or clean_title)
    return f"saved Apple Note {clean_title!r}"


def search_contacts(
    query: str,
    *,
    blackboard: Optional[BlackboardStore] = None,
) -> str:
    clean_q = (query or "").strip()
    if not clean_q:
        raise ValueError("contacts.search requires query")
    if sys.platform != "darwin":
        raise NotImplementedError("contacts.search requires macOS Contacts")
    q_esc = _osa_escape(clean_q)
    script = (
        'tell application "Contacts"\n'
        f'  set matches to (every person whose name contains "{q_esc}")\n'
        "  set outLines to {}\n"
        "  repeat with p in matches\n"
        "    set pName to name of p\n"
        "    set pPhones to value of phones of p\n"
        "    set pEmails to value of emails of p\n"
        '    set end of outLines to (pName & " | phones: " & (pPhones as text) & " | emails: " & (pEmails as text))\n'
        "    if (count of outLines) >= 8 then exit repeat\n"
        "  end repeat\n"
        "  set AppleScript's text item delimiters to \"\\n\"\n"
        "  return outLines as text\n"
        "end tell"
    )
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"Contacts bridge error: {(r.stderr or r.stdout).strip()[:180]}")
    out = r.stdout.strip() or f"No contacts matching {clean_q!r}"
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
    bb.put(kind="contact", title=f"Contacts: {clean_q}", content=out)
    return out


def run_macos_shortcut(name: str, *, input_text: Optional[str] = None) -> str:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("shortcuts.run requires shortcut name")
    if sys.platform != "darwin":
        raise NotImplementedError("shortcuts.run requires macOS `/usr/bin/shortcuts`")
    cmd = ["/usr/bin/shortcuts", "run", clean_name]
    r = subprocess.run(
        cmd,
        input=input_text if input_text else None,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Shortcut {clean_name!r} failed: {(r.stderr or r.stdout).strip()[:180]}")
    out = (r.stdout or "").strip()
    return f"ran Shortcut {clean_name!r}" + (f": {out[:160]}" if out else "")
