"""Office Creators & Document Analyzer:
1. `document.create_docx` (`python-docx`): Researched, executive Word report in `~/Downloads/*.docx`
2. `spreadsheet.create_xlsx` (`openpyxl`): Formatted Excel workbook with auto-fitted columns & SUM formulas in `~/Downloads/*.xlsx`
3. `pdf.extract_text` (`pypdf`): Spotlight/path PDF locator + multi-page text extractor saved to Blackboard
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

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor as DocxRGB
import httpx
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from pypdf import PdfReader

from ..blackboard import GLOBAL_BLACKBOARD, BlackboardStore
from .presentations import _slugify, _strip_markdown, fetch_multi_source_research

log = logging.getLogger(__name__)


def _launch_file(out_path: Path, open_file: bool) -> None:
    if not open_file or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(out_path)])
        elif sys.platform == "win32":
            os.startfile(str(out_path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(out_path)])
    except Exception as e:
        log.warning("could not open generated file %s: %s", out_path, e)


def _call_fast_json_llm(prompt: str, system_role: str, timeout: float = 12.0) -> Optional[dict[str, Any]]:
    from ..planner.free_providers import configured_free_cloud_endpoints

    for ep in configured_free_cloud_endpoints():
        if ep.provider_id not in {"groq", "cerebras", "openrouter", "mistral", "github"}:
            continue
        try:
            headers = {"Authorization": f"Bearer {ep.api_key}", **ep.extra_headers}
            payload: dict[str, Any] = {
                "model": ep.model,
                "messages": [
                    {"role": "system", "content": system_role},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.25,
                "response_format": {"type": "json_object"},
            }
            r = httpx.post(f"{ep.base_url}/chat/completions", headers=headers, json=payload, timeout=timeout)
            if r.status_code == 200:
                raw = (r.json()["choices"][0]["message"]["content"] or "").strip()
                raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
        except Exception as e:
            log.debug("json synthesis via %s failed: %s", ep.provider_id, str(e)[:120])

    gemini_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if gemini_key:
        try:
            from google import genai

            client = genai.Client(api_key=gemini_key, http_options={"timeout": 11000, "retry_options": {"attempts": 1}})
            inter = client.interactions.create(
                model="gemini-3.5-flash-lite",
                input=f"{system_role}\n\n{prompt}",
                response_format={"type": "text", "mime_type": "application/json"},
                store=False,
            )
            parsed = json.loads((inter.output_text or "").strip())
            if isinstance(parsed, dict):
                return parsed
        except Exception as e:
            log.debug("json synthesis via gemini failed: %s", str(e)[:120])
    return None


# --- 1. Executive Word Report (.docx) ----------------------------------------


def _fallback_doc_spec(topic: str, snippets: list[dict[str, str]], bb_context: str) -> dict[str, Any]:
    clean_t = _strip_markdown(topic).title() or "Executive Report"
    bullets = [_strip_markdown(s["title"]) for s in snippets[:5] if s.get("title")]
    if not bullets and bb_context:
        bullets = [ln.strip("-• ")[:180] for ln in bb_context.splitlines() if len(ln.strip()) > 20][:5]
    if not bullets:
        bullets = [
            f"Rapid operational adoption and investment momentum across {clean_t}.",
            "Shift toward measurable ROI, efficiency, and production-grade reliability.",
            "Clear opportunity for near-term pilot deployment and workflow standardization.",
        ]
    return {
        "title": clean_t,
        "subtitle": "Researched Analytical Brief & Action Plan",
        "executive_summary": (
            f"This report synthesizes current developments, primary drivers, and actionable recommendations "
            f"regarding {clean_t}."
        ),
        "sections": [
            {
                "heading": "1. Key Developments & Market Signals",
                "paragraph": f"Recent evidence highlights accelerating activity around {clean_t}:",
                "bullets": bullets[:4],
            },
            {
                "heading": "2. Strategic Recommendations",
                "paragraph": "Organizations should focus on practical execution milestones over the next quarter:",
                "bullets": [
                    "Establish baseline metrics for quality, latency, and unit economics.",
                    "Prioritize high-leverage workflows with clear human-in-the-loop verification.",
                    "Document repeatable playbooks to compound team productivity.",
                ],
            },
        ],
        "summary_table": [
            ["Dimension", "Current Signal", "Recommended Action"],
            ["Momentum", bullets[0][:70], "Track weekly & benchmark"],
            ["Execution", "Shifting to production", "Run focused 30-day pilot"],
        ],
    }


def create_and_open_docx(
    topic: str,
    *,
    output_dir: Optional[Path] = None,
    open_file: bool = True,
    blackboard: Optional[BlackboardStore] = None,
) -> tuple[Path, str]:
    """Research `topic` (using Blackboard context when available) and generate a styled `.docx` report."""
    clean_topic = (topic or "Executive Brief").strip()
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
    rel = bb.find_relevant(clean_topic, kinds={"research", "pdf_extract"})
    bb_context = rel.content[:3500] if rel else ""
    snippets = fetch_multi_source_research(clean_topic, max_items=6)

    evidence = "\n".join(f"- {s['title']}" for s in snippets)
    if bb_context:
        evidence = f"BLACKBOARD CONTEXT ({rel.title if rel else ''}):\n{bb_context}\n\nWEB SIGNALS:\n{evidence}"

    prompt = (
        f"Write a polished executive Word report on: {clean_topic}\n\n"
        f"EVIDENCE:\n{evidence or '(Use verified domain knowledge.)'}\n\n"
        "Return ONLY valid JSON with this structure:\n"
        '{"title": str, "subtitle": str, "executive_summary": str, '
        '"sections": [{"heading": str, "paragraph": str, "bullets": [str]}], '
        '"summary_table": [["Column1", "Column2", "Column3"], ["row1c1", "row1c2", "row1c3"]]}\n'
        "Include 3 sections and a 4-row summary_table. Strip all markdown (`**`, `#`)."
    )
    spec = _call_fast_json_llm(prompt, "You are an executive analyst returning strict JSON only.") or _fallback_doc_spec(
        clean_topic, snippets, bb_context
    )

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.85)
        sec.bottom_margin = Inches(0.85)
        sec.left_margin = Inches(0.95)
        sec.right_margin = Inches(0.95)

    title_str = _strip_markdown(str(spec.get("title") or clean_topic.title()))[:90]
    sub_str = _strip_markdown(str(spec.get("subtitle") or "Researched Executive Document"))[:120]

    p_kicker = doc.add_paragraph()
    rk = p_kicker.add_run(f"DOT RESEARCH REPORT  •  {datetime.now(timezone.utc).strftime('%B %d, %Y').upper()}")
    rk.font.size = Pt(9.5)
    rk.font.bold = True
    rk.font.color.rgb = DocxRGB(0x1D, 0x4E, 0xD8)

    p_title = doc.add_paragraph()
    rt = p_title.add_run(title_str)
    rt.font.size = Pt(24)
    rt.font.bold = True
    rt.font.color.rgb = DocxRGB(0x0F, 0x17, 0x2A)

    p_sub = doc.add_paragraph()
    rs = p_sub.add_run(sub_str)
    rs.font.size = Pt(12.5)
    rs.font.color.rgb = DocxRGB(0x47, 0x55, 0x69)

    exec_sum = _strip_markdown(str(spec.get("executive_summary") or ""))
    if exec_sum:
        h_sum = doc.add_heading("Executive Summary", level=2)
        for r in h_sum.runs:
            r.font.color.rgb = DocxRGB(0x1D, 0x4E, 0xD8)
        p_es = doc.add_paragraph(exec_sum)
        p_es.paragraph_format.space_after = Pt(10)

    for sec_data in (spec.get("sections") or [])[:6]:
        if not isinstance(sec_data, dict):
            continue
        h = doc.add_heading(_strip_markdown(str(sec_data.get("heading") or "Section")), level=2)
        for r in h.runs:
            r.font.color.rgb = DocxRGB(0x0F, 0x17, 0x2A)
        para_txt = _strip_markdown(str(sec_data.get("paragraph") or ""))
        if para_txt:
            doc.add_paragraph(para_txt)
        for b in (sec_data.get("bullets") or [])[:6]:
            bt = _strip_markdown(str(b))
            if bt:
                doc.add_paragraph(bt, style="List Bullet")

    tbl_rows = [r for r in (spec.get("summary_table") or []) if isinstance(r, list) and len(r) >= 2]
    if len(tbl_rows) >= 2:
        doc.add_heading("Summary Matrix", level=2)
        cols = len(tbl_rows[0])
        table = doc.add_table(rows=len(tbl_rows), cols=cols)
        table.style = "Table Grid"
        for r_idx, row in enumerate(tbl_rows):
            for c_idx in range(cols):
                val = _strip_markdown(str(row[c_idx])) if c_idx < len(row) else ""
                cell = table.cell(r_idx, c_idx)
                cell.text = val
                for p in cell.paragraphs:
                    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    for run in p.runs:
                        run.font.size = Pt(10)
                        if r_idx == 0:
                            run.font.bold = True

    downloads = output_dir or (Path.home() / "Downloads")
    downloads.mkdir(parents=True, exist_ok=True)
    slug = _slugify(title_str)
    out_path = downloads / f"{slug}.docx"
    if out_path.exists():
        out_path = downloads / f"{slug}-{datetime.now(timezone.utc).strftime('%H%M%S')}.docx"

    doc.save(str(out_path))
    bb.put(
        kind="file",
        title=f"Word Report: {title_str}",
        content=exec_sum or title_str,
        metadata={"path": str(out_path), "format": "docx"},
    )
    _launch_file(out_path, open_file)
    return out_path, title_str


# --- 2. Formatted Excel Spreadsheet (.xlsx) ----------------------------------


def _try_number(val: Any) -> Any:
    if isinstance(val, (int, float)):
        return val
    s = str(val or "").strip()
    clean = s.replace(",", "").replace("$", "").replace("₹", "")
    if re.fullmatch(r"-?\d+", clean):
        return int(clean)
    if re.fullmatch(r"-?\d+\.\d+", clean):
        return float(clean)
    return s


def create_and_open_xlsx(
    topic: str,
    *,
    rows_override: Optional[list[list[Any]]] = None,
    output_dir: Optional[Path] = None,
    open_file: bool = True,
    blackboard: Optional[BlackboardStore] = None,
) -> tuple[Path, int, str]:
    """Build a styled `.xlsx` spreadsheet from Blackboard tables, LLM synthesis, or explicit rows."""
    clean_topic = (topic or "Data Sheet").strip()
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD

    headers: list[str] = []
    data_rows: list[list[Any]] = []
    sheet_title = _strip_markdown(clean_topic).title()[:31] or "Summary"

    if rows_override and len(rows_override) >= 2:
        headers = [str(c) for c in rows_override[0]]
        data_rows = [list(r) for r in rows_override[1:]]
    else:
        tbl_entry = bb.find_relevant(clean_topic, kinds={"table"})
        if tbl_entry and isinstance(tbl_entry.metadata.get("rows"), list) and len(tbl_entry.metadata["rows"]) >= 2:
            raw_rows = tbl_entry.metadata["rows"]
            headers = [str(c) for c in raw_rows[0]]
            data_rows = [list(r) for r in raw_rows[1:]]
        else:
            rel = bb.find_relevant(clean_topic, kinds={"research", "pdf_extract"})
            snippets = fetch_multi_source_research(clean_topic, max_items=6)
            evidence = "\n".join(f"- {s['title']} ({s.get('source', '')})" for s in snippets)
            if rel:
                evidence = f"BLACKBOARD ({rel.title}):\n{rel.content[:2500]}\n\n{evidence}"
            prompt = (
                f"Create a structured, useful Excel spreadsheet dataset for: {clean_topic}\n\n"
                f"CONTEXT:\n{evidence or '(Use verified domain data.)'}\n\n"
                "Return ONLY valid JSON:\n"
                '{"title": "Workbook Title", "headers": ["Col1", "Col2", "NumericMetric", "Notes"], '
                '"rows": [["Item 1", "Category", 120, "Detail"], ["Item 2", "Category", 240, "Detail"]]}\n'
                "Include 4-6 columns and 5-10 realistic data rows (use plain numbers without symbols in numeric columns so Excel SUM works)."
            )
            spec = _call_fast_json_llm(prompt, "You are a financial & data analyst returning strict JSON only.")
            if spec and isinstance(spec.get("headers"), list) and isinstance(spec.get("rows"), list) and spec["rows"]:
                sheet_title = _strip_markdown(str(spec.get("title") or clean_topic))[:60]
                headers = [_strip_markdown(str(h)) for h in spec["headers"]]
                data_rows = [list(r) for r in spec["rows"] if isinstance(r, list)]
            else:
                headers = ["Rank", "Headline / Signal", "Source", "Priority Score"]
                data_rows = [
                    [idx + 1, _strip_markdown(s["title"])[:110], s.get("source") or "Web", (6 - min(idx, 5)) * 20]
                    for idx, s in enumerate(snippets[:5])
                ] or [
                    [1, f"{clean_topic} — Core Benchmark", "Research", 95],
                    [2, f"{clean_topic} — Adoption Forecast", "Analysis", 85],
                ]

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = re.sub(r"[\[\]:*?/\\]", "", sheet_title)[:31] or "Sheet1"

    hdr_fill = PatternFill("solid", fgColor="0F172A")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    total_fill = PatternFill("solid", fgColor="EFF6FF")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=11, color="0F172A")
    total_font = Font(name="Calibri", size=11, bold=True, color="1D4ED8")
    thin_side = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ncols = max(1, len(headers))
    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c_idx, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.border = border
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"

    numeric_cols: dict[int, int] = {}
    for r_offset, row in enumerate(data_rows, start=2):
        for c_idx in range(1, ncols + 1):
            raw_v = row[c_idx - 1] if c_idx - 1 < len(row) else ""
            val = _try_number(raw_v)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and c_idx > 1:
                numeric_cols[c_idx] = numeric_cols.get(c_idx, 0) + 1
            cell = ws.cell(row=r_offset, column=c_idx, value=val)
            cell.font = body_font
            if r_offset % 2 == 1:
                cell.fill = zebra_fill
            cell.border = border
            cell.alignment = Alignment(horizontal="right" if isinstance(val, (int, float)) else "left", vertical="center")

    # Add automatic SUM row if any non-ID column is predominantly numeric
    last_data_row = 1 + len(data_rows)
    if len(data_rows) >= 2 and any(cnt >= max(2, len(data_rows) // 2) for cnt in numeric_cols.values()):
        tot_row = last_data_row + 1
        first_cell = ws.cell(row=tot_row, column=1, value="Total")
        first_cell.font = total_font
        first_cell.fill = total_fill
        first_cell.border = border
        for c_idx in range(2, ncols + 1):
            cell = ws.cell(row=tot_row, column=c_idx)
            cell.fill = total_fill
            cell.font = total_font
            cell.border = border
            if numeric_cols.get(c_idx, 0) >= max(2, len(data_rows) // 2):
                col_let = get_column_letter(c_idx)
                cell.value = f"=SUM({col_let}2:{col_let}{last_data_row})"
                cell.alignment = Alignment(horizontal="right", vertical="center")

    # Auto-fit column widths
    for c_idx in range(1, ncols + 1):
        col_let = get_column_letter(c_idx)
        max_len = max(
            (len(str(ws.cell(row=r, column=c_idx).value or "")) for r in range(1, last_data_row + 1)),
            default=12,
        )
        ws.column_dimensions[col_let].width = max(12, min(max_len + 4, 52))

    downloads = output_dir or (Path.home() / "Downloads")
    downloads.mkdir(parents=True, exist_ok=True)
    slug = _slugify(sheet_title)
    out_path = downloads / f"{slug}.xlsx"
    if out_path.exists():
        out_path = downloads / f"{slug}-{datetime.now(timezone.utc).strftime('%H%M%S')}.xlsx"

    wb.save(str(out_path))
    bb.put(
        kind="file",
        title=f"Excel Sheet: {sheet_title}",
        content=f"Headers: {', '.join(headers)} ({len(data_rows)} rows)",
        metadata={"path": str(out_path), "format": "xlsx", "rows": len(data_rows)},
    )
    _launch_file(out_path, open_file)
    return out_path, len(data_rows), sheet_title


# --- 3. PDF Locator & Text Extractor (`pypdf`) -------------------------------


def _resolve_pdf_path(path_or_query: str) -> Path:
    raw = (path_or_query or "").strip().strip("'\"")
    if not raw:
        raise ValueError("pdf.extract_text requires file_path or search query")
    cand = Path(raw).expanduser()
    if cand.is_file() and cand.suffix.lower() == ".pdf":
        return cand.resolve()

    q = raw.lower().replace(".pdf", "").strip()
    roots = [Path.home() / "Downloads", Path.home() / "Desktop", Path.home() / "Documents"]
    matches: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for p in root.glob("*.pdf"):
            if not q or q in p.stem.lower():
                matches.append(p)
    if not matches and sys.platform == "darwin" and q:
        r = subprocess.run(
            ["mdfind", f"kMDItemFSName == '*{q}*.pdf'cd"],
            capture_output=True, text=True, timeout=3.5, check=False,
        )
        for ln in r.stdout.splitlines():
            p = Path(ln.strip())
            if p.is_file() and p.suffix.lower() == ".pdf":
                matches.append(p)
    if not matches:
        raise FileNotFoundError(f"No PDF found matching {path_or_query!r}")
    matches.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    return matches[0].resolve()


def extract_pdf_document(
    path_or_query: str,
    *,
    max_pages: int = 25,
    blackboard: Optional[BlackboardStore] = None,
) -> dict[str, Any]:
    """Locate a PDF, extract clean text across up to `max_pages`, and publish to Blackboard."""
    pdf_path = _resolve_pdf_path(path_or_query)
    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)
    chunks: list[str] = []
    for idx, page in enumerate(reader.pages[:max_pages], start=1):
        txt = " ".join((page.extract_text() or "").split()).strip()
        if txt:
            chunks.append(f"[Page {idx}] {txt}")
    combined = "\n\n".join(chunks)[:11_500]
    bb = blackboard if blackboard is not None else GLOBAL_BLACKBOARD
    bb.put(
        kind="pdf_extract",
        title=f"PDF: {pdf_path.name}",
        content=combined or "(Scanned/image-only PDF — no embedded text layer)",
        metadata={"path": str(pdf_path), "pages": total_pages},
    )
    return {
        "path": str(pdf_path),
        "name": pdf_path.name,
        "pages": total_pages,
        "text": combined,
        "preview": combined[:420],
    }
