"""Structured Form Autofill backed by Encrypted `~/.dot/vault.enc` Personal Facts.

Deterministically matches open web/native form fields (college, job, passport,
tax, KYC, or travel forms) against encrypted Vault personal facts and fills them
in one fast step—while NEVER touching password/OTP/CVV fields and escalating to
Tier 2 CONFIRM when sensitive government/tax IDs match.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Any, Optional

from .base import UIElement

_SENSITIVE_FIELD_RE = re.compile(
    r"\b(pan(?:_number|_no)?|passport(?:_number|_no)?|aadhaar|aadhar|ssn|social\s+security|"
    r"tax\s*id|tin\b|itin|ein|bank|account\s*no|routing|iban)\b",
    re.IGNORECASE,
)
_FORBIDDEN_FIELD_RE = re.compile(
    r"\b(password|passcode|otp|one[\s-]time|cvv|cvc|security\s*code|secret)\b",
    re.IGNORECASE,
)

# Canonical fact key -> matching lowercase field label/placeholder/name synonyms
FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "full_name": ("full name", "fullname", "applicant name", "candidate name", "student name", "passenger name", "your name", "name"),
    "first_name": ("first name", "firstname", "given name", "fname"),
    "middle_name": ("middle name", "middlename", "mname"),
    "last_name": ("last name", "lastname", "surname", "family name", "lname"),
    "email": ("email", "e mail", "e mail address", "email address", "email id", "mail id"),
    "phone": ("phone", "phone number", "mobile", "mobile number", "contact number", "telephone", "tel", "whatsapp"),
    "dob": ("date of birth", "dob", "d.o.b", "birth date", "birthday"),
    "gender": ("gender", "sex"),
    "father_name": ("father name", "father's name", "fathers name", "guardian name"),
    "mother_name": ("mother name", "mother's name", "mothers name"),
    "address": ("address", "street address", "residential address", "permanent address", "present address", "address line 1"),
    "city": ("city", "town", "district", "home city"),
    "state": ("state", "province", "region"),
    "pincode": ("pincode", "pin code", "postal code", "zip", "zip code"),
    "country": ("country", "nation"),
    "nationality": ("nationality", "citizenship"),
    "college": ("college", "university", "institution", "institute", "school"),
    "degree": ("degree", "qualification", "course", "program"),
    "graduation_year": ("graduation year", "passing year", "passout year", "year of passing"),
    "cgpa": ("cgpa", "gpa", "percentage", "marks"),
    "linkedin_url": ("linkedin", "linkedin url", "linkedin profile"),
    "github_url": ("github", "github url", "github profile"),
    "pan_number": ("pan", "pan number", "pan card", "permanent account number"),
    "passport_number": ("passport", "passport number", "passport no"),
    "aadhaar_last4": ("aadhaar", "aadhar"),
    "home_station": ("home station", "boarding station", "origin station"),
}


def expand_personal_facts(raw_facts: dict[str, str]) -> dict[str, str]:
    """Normalize vault facts and auto-derive `first_name` / `last_name` from `full_name` when missing."""
    norm: dict[str, str] = {}
    for k, v in (raw_facts or {}).items():
        ck = re.sub(r"[^a-z0-9]+", "_", (k or "").strip().lower()).strip("_")
        cv = str(v or "").strip()
        if ck and cv:
            norm[ck] = cv
    if "full_name" in norm:
        parts = [p for p in norm["full_name"].split() if p]
        if parts and "first_name" not in norm:
            norm["first_name"] = parts[0]
        if len(parts) >= 2 and "last_name" not in norm:
            norm["last_name"] = parts[-1]
        if len(parts) >= 3 and "middle_name" not in norm:
            norm["middle_name"] = " ".join(parts[1:-1])
    return norm


def has_sensitive_autofill_facts(facts: dict[str, str], target_hint: str = "") -> bool:
    """Return True if Vault contains or targets sensitive ID/tax fields (triggers Tier 2 CONFIRM)."""
    if target_hint and _SENSITIVE_FIELD_RE.search(target_hint):
        return True
    for k in facts:
        if _SENSITIVE_FIELD_RE.search(k):
            return True
    return False


def match_fact_for_field_label(field_label: str, facts: dict[str, str]) -> Optional[tuple[str, str]]:
    """Return `(matched_key, value)` for a form field label/placeholder, or `None` if unsafe/unmatched."""
    lbl_raw = (field_label or "").strip()
    if not lbl_raw or _FORBIDDEN_FIELD_RE.search(lbl_raw):
        return None
    norm_lbl = re.sub(r"[^a-z0-9]+", " ", lbl_raw.lower()).strip()
    norm_lbl_snake = norm_lbl.replace(" ", "_")

    expanded = expand_personal_facts(facts)
    if not expanded:
        return None

    # 1. Exact canonical key match (`phone` <-> `phone`, `graduation_year` <-> `graduation year`)
    if norm_lbl_snake in expanded:
        return norm_lbl_snake, expanded[norm_lbl_snake]

    # 2. Synonym table match (longer phrases first to avoid `"name"` stealing `"father's name"`)
    candidates: list[tuple[int, str, str]] = []
    for fact_key, aliases in FIELD_SYNONYMS.items():
        val = expanded.get(fact_key)
        if not val:
            continue
        for alias in aliases:
            if alias == norm_lbl:
                candidates.append((100 + len(alias), fact_key, val))
            elif len(alias) >= 4 and re.search(rf"\b{re.escape(alias)}\b", norm_lbl):
                candidates.append((40 + len(alias), fact_key, val))

    # 3. Direct substring fallback for custom vault keys (e.g., `roll_number`, `home_city`)
    if not candidates:
        for fk, fv in expanded.items():
            fk_words = fk.replace("_", " ")
            if len(fk_words) >= 4 and fk_words in norm_lbl:
                candidates.append((30 + len(fk_words), fk, fv))

    if not candidates:
        return None
    candidates.sort(key=lambda t: t[0], reverse=True)
    return candidates[0][1], candidates[0][2]


def build_dom_autofill_js(facts: dict[str, str], *, overwrite: bool = False) -> str:
    """Build self-contained JS that fills visible empty form inputs using Vault facts cleanly."""
    expanded = expand_personal_facts(facts)
    # Remove any password/secret-named keys before injecting into page JS
    safe_facts = {k: v for k, v in expanded.items() if not _FORBIDDEN_FIELD_RE.search(k)}
    payload = json.dumps({
        "facts": safe_facts,
        "synonyms": {k: list(v) for k, v in FIELD_SYNONYMS.items()},
        "overwrite": bool(overwrite),
    })
    return (
        f"(function(cfg){{"
        "var filled=[];var skipped=[];"
        "function norm(s){return (s||'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();}"
        "function labelOf(el){"
        "  var parts=[];"
        "  if(el.id){var l=document.querySelector('label[for=\"'+CSS.escape(el.id)+'\"]');if(l)parts.push(l.innerText);}"
        "  var wrap=el.closest('label');if(wrap)parts.push(wrap.innerText);"
        "  parts.push(el.getAttribute('aria-label')||'',el.getAttribute('placeholder')||'',el.name||'',el.id||'');"
        "  if(!parts.join('').trim()&&el.previousElementSibling)parts.push(el.previousElementSibling.innerText||'');"
        "  return norm(parts.join(' '));"
        "}"
        "function matchFact(lbl){"
        "  if(!lbl||/\\b(password|passcode|otp|cvv|cvc|security code|secret)\\b/.test(lbl))return null;"
        "  var snake=lbl.replace(/\\s+/g,'_');"
        "  if(cfg.facts[snake])return [snake,cfg.facts[snake]];"
        "  var best=null;var bestScore=0;"
        "  for(var k in cfg.synonyms){"
        "    var val=cfg.facts[k];if(!val)continue;"
        "    var als=cfg.synonyms[k];"
        "    for(var i=0;i<als.length;i++){"
        "      var a=als[i];"
        "      if(a===lbl){var sc=100+a.length;if(sc>bestScore){bestScore=sc;best=[k,val];}}"
        "      else if(a.length>=4&&lbl.indexOf(a)!==-1){var sc2=40+a.length;if(sc2>bestScore){bestScore=sc2;best=[k,val];}}"
        "    }"
        "  }"
        "  if(!best){"
        "    for(var fk in cfg.facts){"
        "      var fw=fk.replace(/_/g,' ');"
        "      if(fw.length>=4&&lbl.indexOf(fw)!==-1)return [fk,cfg.facts[fk]];"
        "    }"
        "  }"
        "  return best;"
        "}"
        "var inputs=document.querySelectorAll('input,textarea,select');"
        "for(var j=0;j<inputs.length;j++){"
        "  var el=inputs[j];"
        "  var t=(el.type||'text').toLowerCase();"
        "  if(['hidden','submit','button','reset','file','password','checkbox','radio'].indexOf(t)!==-1)continue;"
        "  var r=el.getBoundingClientRect();if(r.width<20||r.height<12)continue;"
        "  var lbl=labelOf(el);"
        "  var m=matchFact(lbl);"
        "  if(!m)continue;"
        "  if(!cfg.overwrite&&(el.value||'').trim()){skipped.push(m[0]);continue;}"
        "  if(el.tagName==='SELECT'){"
        "    var opts=Array.from(el.options);"
        "    var hit=opts.find(function(o){return norm(o.text).indexOf(norm(m[1]))!==-1||norm(o.value)===norm(m[1]);});"
        "    if(hit){el.value=hit.value;el.dispatchEvent(new Event('change',{bubbles:true}));filled.push(m[0]);}"
        "    continue;"
        "  }"
        "  var proto=el.tagName==='TEXTAREA'?window.HTMLTextAreaElement.prototype:window.HTMLInputElement.prototype;"
        "  var setter=Object.getOwnPropertyDescriptor(proto,'value');"
        "  if(setter&&setter.set)setter.set.call(el,m[1]);else el.value=m[1];"
        "  el.dispatchEvent(new Event('input',{bubbles:true}));"
        "  el.dispatchEvent(new Event('change',{bubbles:true}));"
        "  filled.push(m[0]);"
        "}"
        "return JSON.stringify({filled:filled,skipped:skipped});"
        f"}})({payload})"
    )


def try_browser_dom_autofill(app_name: Optional[str], facts: dict[str, str], *, overwrite: bool = False) -> Optional[dict[str, Any]]:
    """Run batch DOM autofill on the active browser tab; return None if JS bridge is unavailable."""
    from .browser_bridge import SUPPORTED_MACOS_BROWSERS, is_browser_app

    if sys.platform != "darwin" or os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    if not is_browser_app(app_name):
        return None
    low = (app_name or "").strip().lower()
    target_app = SUPPORTED_MACOS_BROWSERS.get(low)
    if not target_app:
        for k, v in SUPPORTED_MACOS_BROWSERS.items():
            if k in low:
                target_app = v
                break
    if not target_app:
        return None

    js = build_dom_autofill_js(facts, overwrite=overwrite)
    if target_app == "Safari":
        script = f'tell application "Safari" to do JavaScript {json.dumps(js)} in current tab of front window'
    else:
        script = f'tell application "{target_app}" to execute active tab of front window javascript {json.dumps(js)}'
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=6, check=False)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    try:
        parsed = json.loads(r.stdout.strip())
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        return None
    return None


def match_ax_elements_to_facts(
    elements: list[UIElement],
    facts: dict[str, str],
    *,
    overwrite: bool = False,
) -> list[tuple[UIElement, str, str]]:
    """Pair native AX / DOM input elements with matching `(element, fact_key, value)` tuples."""
    pairs: list[tuple[UIElement, str, str]] = []
    for el in elements:
        if el.role in {"AXSecureTextField", "password", "PasswordBox", "secure_text"}:
            continue
        if el.role not in {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "DOMInput"}:
            continue
        if (el.label or "").strip().lower() == "smart search field":
            continue
        if not overwrite and el.value and el.value.strip():
            continue
        matched = match_fact_for_field_label(el.label, facts)
        if matched is not None:
            pairs.append((el, matched[0], matched[1]))
    return pairs
