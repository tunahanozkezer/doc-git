"""Generate a realistic demo DocGit workspace with .docx, .xlsx, .pdf, and .pptx documents.

Creates:
- A local working repository with 3 historical commits plus uncommitted working-tree edits
- A real local bare Git remote (`demo-remote.git`) connected as `origin`
- A simulated collaborator commit already pushed to `origin/main` (on a separate clone) OR
  configurable incoming update so users can immediately test `fetch`, diffing incoming
  remote changes, `pull`, and `push`!
"""

from __future__ import annotations

import io
import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any

from docgit.git_engine import DocGitRepo


def _force_rmtree(path: Path) -> None:
    def _handle_readonly(func: Any, p: str, _exc: Any) -> None:
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass

    if path.exists():
        shutil.rmtree(path, onexc=_handle_readonly)


def _make_chart_png(title: str, bars: list[tuple[str, int, tuple[int, int, int]]]) -> bytes:
    """Generate a crisp chart image (PNG) to embed inside demo .docx and .pdf documents."""
    from PIL import Image, ImageDraw

    w, h = 640, 260
    img = Image.new("RGB", (w, h), (248, 250, 252))
    draw = ImageDraw.Draw(img)
    # Border & title bar
    draw.rectangle((0, 0, w - 1, h - 1), outline=(203, 213, 225), width=2)
    draw.rectangle((0, 0, w - 1, 42), fill=(30, 41, 59))
    draw.text((18, 13), title, fill=(255, 255, 255))

    max_val = max((v for _, v, _ in bars), default=1)
    bar_h = 26
    start_y = 64
    gap = 42
    for idx, (label, val, color) in enumerate(bars):
        y = start_y + idx * gap
        draw.text((18, y + 6), label, fill=(51, 65, 85))
        bar_x0 = 195
        bar_max_w = 340
        bar_w = max(8, int((val / max_val) * bar_max_w))
        draw.rounded_rectangle((bar_x0, y, bar_x0 + bar_w, y + bar_h), radius=5, fill=color)
        draw.text((bar_x0 + bar_w + 10, y + 6), f"${val:,}", fill=(15, 23, 42))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _style_docx_table(table: Any, header_hex: str = "1E293B", zebra_hex: str = "F1F5F9") -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import RGBColor

    table.style = "Table Grid"
    for r_idx, row in enumerate(table.rows):
        for cell in row.cells:
            if r_idx == 0:
                shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{header_hex}"/>')
                cell._tc.get_or_add_tcPr().append(shading)
                for p in cell.paragraphs:
                    for run in p.runs:
                        run.bold = True
                        run.font.color.rgb = RGBColor(255, 255, 255)
            elif r_idx % 2 == 0:
                shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{zebra_hex}"/>')
                cell._tc.get_or_add_tcPr().append(shading)


def _make_docx_v1() -> bytes:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.core_properties.title = "Q4 Product Launch Plan"
    doc.core_properties.author = "Product Team"
    doc.add_heading("Q4 Product Launch Plan", level=1)
    doc.add_paragraph(
        "This document outlines the launch schedule, milestones, and deliverables for DocGit Enterprise v2.0."
    )
    doc.add_heading("1. Executive Summary", level=2)
    doc.add_paragraph(
        "Target launch date is November 15, 2026 across North America and Europe with an initial budget of $120,000."
    )
    doc.add_paragraph("Primary goal: onboard 50 enterprise pilot teams in the first 60 days.")

    # Embedded visual budget chart picture
    chart_bytes = _make_chart_png(
        "Q4 Launch Budget Allocation (v1 - $120,000)",
        [
            ("Cloud Infra", 35000, (79, 70, 229)),
            ("Security Audit", 18000, (14, 165, 233)),
            ("Marketing", 42000, (16, 185, 129)),
            ("Onboarding", 25000, (245, 158, 11)),
        ],
    )
    doc.add_picture(io.BytesIO(chart_bytes), width=Inches(5.6))

    doc.add_heading("2. Milestone Schedule", level=2)
    table = doc.add_table(rows=4, cols=3)
    headers = ["Milestone", "Owner", "Target Date"]
    rows_data = [
        ["Beta Freeze", "Engineering", "Oct 10, 2026"],
        ["Security Audit", "InfoSec", "Oct 24, 2026"],
        ["General Availability", "Product & Marketing", "Nov 15, 2026"],
    ]
    for c, h in enumerate(headers):
        table.rows[0].cells[c].text = h
    for r, row_vals in enumerate(rows_data, start=1):
        for c, val in enumerate(row_vals):
            table.rows[r].cells[c].text = val
    _style_docx_table(table)

    doc.add_heading("3. Risks & Mitigations", level=2)
    doc.add_paragraph("Risk 1: Delayed legal review for EU data residency compliance.")
    doc.add_paragraph("Risk 2: High support volume during initial enterprise migration.")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_docx_v2() -> bytes:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.core_properties.title = "Q4 Product Launch Plan (Rev 2)"
    doc.core_properties.author = "Product Team"
    doc.add_heading("Q4 Product Launch Plan", level=1)
    doc.add_paragraph(
        "This document outlines the updated launch schedule, milestones, and deliverables for DocGit Enterprise v2.0."
    )
    doc.add_heading("1. Executive Summary", level=2)
    doc.add_paragraph(
        "Target launch date is December 1, 2026 across North America, Europe, and APAC with a revised budget of $145,000."
    )
    doc.add_paragraph("Primary goal: onboard 75 enterprise pilot teams in the first 60 days.")

    chart_bytes = _make_chart_png(
        "Q4 Launch Budget Allocation (Rev 2 - $145,000)",
        [
            ("Cloud Infra", 44000, (79, 70, 229)),
            ("Security & SOC2", 22000, (14, 165, 233)),
            ("Marketing", 49000, (16, 185, 129)),
            ("Onboarding", 30000, (245, 158, 11)),
        ],
    )
    doc.add_picture(io.BytesIO(chart_bytes), width=Inches(5.6))

    doc.add_heading("2. Milestone Schedule", level=2)
    table = doc.add_table(rows=5, cols=3)
    headers = ["Milestone", "Owner", "Target Date"]
    rows_data = [
        ["Beta Freeze", "Engineering", "Oct 18, 2026"],
        ["Security & SOC2 Audit", "InfoSec", "Nov 05, 2026"],
        ["Partner Readiness Workshop", "Solutions", "Nov 20, 2026"],
        ["General Availability", "Product & Marketing", "Dec 01, 2026"],
    ]
    for c, h in enumerate(headers):
        table.rows[0].cells[c].text = h
    for r, row_vals in enumerate(rows_data, start=1):
        for c, val in enumerate(row_vals):
            table.rows[r].cells[c].text = val
    _style_docx_table(table)

    doc.add_heading("3. Risks & Mitigations", level=2)
    doc.add_paragraph("Risk 1: EU data residency legal sign-off completed; low residual risk.")
    doc.add_paragraph("Risk 2: High support volume during enterprise migration — added 3 dedicated onboarding engineers.")
    doc.add_paragraph("Risk 3: APAC cloud region capacity scaling before GA.")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_docx_working() -> bytes:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.core_properties.title = "Q4 Product Launch Plan (Working Draft)"
    doc.core_properties.author = "Product Team"
    doc.add_heading("Q4 Product Launch Plan", level=1)
    doc.add_paragraph(
        "This document outlines the final launch schedule, milestones, and deliverables for DocGit Enterprise v2.0."
    )
    doc.add_heading("1. Executive Summary", level=2)
    doc.add_paragraph(
        "Target launch date is December 1, 2026 across North America, Europe, and APAC with an approved budget of $152,500."
    )
    doc.add_paragraph("Primary goal: onboard 85 enterprise pilot teams in the first 90 days.")

    chart_bytes = _make_chart_png(
        "Q4 Launch Budget Allocation (Final - $152,500)",
        [
            ("Cloud Infra", 46500, (79, 70, 229)),
            ("Security & SOC2", 22000, (14, 165, 233)),
            ("Marketing", 49000, (16, 185, 129)),
            ("Onboarding", 35000, (245, 158, 11)),
        ],
    )
    doc.add_picture(io.BytesIO(chart_bytes), width=Inches(5.6))

    doc.add_heading("2. Milestone Schedule", level=2)
    table = doc.add_table(rows=5, cols=3)
    headers = ["Milestone", "Owner", "Target Date"]
    rows_data = [
        ["Beta Freeze", "Engineering", "Oct 18, 2026"],
        ["Security & SOC2 Audit", "InfoSec", "Nov 05, 2026"],
        ["Partner Readiness Workshop", "Solutions", "Nov 18, 2026"],
        ["General Availability", "Product & Marketing", "Dec 01, 2026"],
    ]
    for c, h in enumerate(headers):
        table.rows[0].cells[c].text = h
    for r, row_vals in enumerate(rows_data, start=1):
        for c, val in enumerate(row_vals):
            table.rows[r].cells[c].text = val
    _style_docx_table(table)

    doc.add_heading("3. Risks & Mitigations", level=2)
    doc.add_paragraph("Risk 1: EU data residency legal sign-off completed; low residual risk.")
    doc.add_paragraph("Risk 2: High support volume during enterprise migration — added 4 dedicated onboarding engineers.")
    doc.add_paragraph("Risk 3: APAC cloud region capacity scaling verified in load testing.")
    doc.add_heading("4. Post-Launch Review", level=2)
    doc.add_paragraph("Conduct retrospective 14 days post-launch and publish adoption scorecard.")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_xlsx_v1() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    rows = [
        ["Category", "Q3 Actual", "Q4 Forecast", "Owner", "Status"],
        ["Cloud Infrastructure", 28000, 35000, "DevOps", "Approved"],
        ["Security Audit", 15000, 18000, "InfoSec", "Pending"],
        ["Launch Marketing", 22000, 42000, "Marketing", "Approved"],
        ["Customer Onboarding", 12000, 25000, "Solutions", "Draft"],
        ["Total", 77000, 120000, "Finance", "Open"],
    ]
    for r in rows:
        ws.append(r)

    ws2 = wb.create_sheet("Headcount")
    for r in [
        ["Department", "Current", "Planned Q4"],
        ["Engineering", 14, 16],
        ["Product", 4, 4],
        ["Solutions", 5, 6],
    ]:
        ws2.append(r)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_xlsx_v2() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    rows = [
        ["Category", "Q3 Actual", "Q4 Forecast", "Owner", "Status"],
        ["Cloud Infrastructure", 28000, 44000, "DevOps", "Approved"],
        ["Security & SOC2 Audit", 15000, 22000, "InfoSec", "Approved"],
        ["Launch Marketing", 22000, 49000, "Marketing", "Approved"],
        ["Customer Onboarding", 12000, 30000, "Solutions", "Approved"],
        ["Total", 77000, 145000, "Finance", "Approved"],
    ]
    for r in rows:
        ws.append(r)

    ws2 = wb.create_sheet("Headcount")
    for r in [
        ["Department", "Current", "Planned Q4"],
        ["Engineering", 14, 18],
        ["Product", 4, 5],
        ["Solutions", 5, 9],
    ]:
        ws2.append(r)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_xlsx_working() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    rows = [
        ["Category", "Q3 Actual", "Q4 Forecast", "Owner", "Status"],
        ["Cloud Infrastructure", 28000, 46500, "DevOps", "Approved"],
        ["Security & SOC2 Audit", 15000, 22000, "InfoSec", "Completed"],
        ["Launch Marketing", 22000, 49000, "Marketing", "Approved"],
        ["Customer Onboarding", 12000, 35000, "Solutions", "Approved"],
        ["APAC Localization", 0, 7500, "Product", "Proposed"],
        ["Total", 77000, 160000, "Finance", "Review"],
    ]
    for r in rows:
        ws.append(r)

    ws2 = wb.create_sheet("Headcount")
    for r in [
        ["Department", "Current", "Planned Q4"],
        ["Engineering", 14, 18],
        ["Product", 4, 5],
        ["Solutions", 5, 10],
    ]:
        ws2.append(r)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_pdf(title: str, pages: list[list[str]]) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setTitle(title)
    c.setAuthor("DocGit Demo")
    for page_lines in pages:
        y = 740
        for idx, line in enumerate(page_lines):
            if idx == 0:
                c.setFont("Helvetica-Bold", 15)
            else:
                c.setFont("Helvetica", 11)
            c.drawString(56, y, line)
            y -= 24 if idx == 0 else 18
        c.showPage()
    c.save()
    return buf.getvalue()


def _make_pdf_v1() -> bytes:
    return _make_pdf(
        "Enterprise SLA Agreement",
        [
            [
                "Enterprise Service Level Agreement (v1.0)",
                "Effective Date: October 1, 2026",
                "1. Availability Guarantee: 99.9% monthly uptime for all production clusters.",
                "2. Support Response: Priority 1 incidents acknowledged within 60 minutes.",
                "3. Data Retention: Version history retained for 365 days by default.",
            ],
            [
                "Appendix A - Pricing Tiers",
                "Standard Plan: $25 per seat / month (up to 50 GB document storage).",
                "Enterprise Plan: $60 per seat / month (up to 500 GB document storage).",
                "Billing Cycle: Annual invoicing with Net 30 payment terms.",
            ],
        ],
    )


def _make_pdf_v2() -> bytes:
    return _make_pdf(
        "Enterprise SLA Agreement",
        [
            [
                "Enterprise Service Level Agreement (v2.0)",
                "Effective Date: December 1, 2026",
                "1. Availability Guarantee: 99.95% monthly uptime for all production clusters.",
                "2. Support Response: Priority 1 incidents acknowledged within 15 minutes (24/7).",
                "3. Data Retention: Version history retained for 7 years with audit trail export.",
                "4. Regional Residency: Dedicated EU, US, and APAC storage zones available.",
            ],
            [
                "Appendix A - Pricing Tiers",
                "Standard Plan: $29 per seat / month (up to 100 GB document storage).",
                "Enterprise Plan: $65 per seat / month (unlimited document storage + SSO).",
                "Billing Cycle: Annual invoicing with Net 45 payment terms for Enterprise.",
            ],
        ],
    )


def _make_pptx(version_label: str, bullets: list[str], revenue_target: str) -> bytes:
    from pptx import Presentation

    prs = Presentation()
    slide1 = prs.slides.add_slide(prs.slide_layouts[0])
    slide1.shapes.title.text = f"Q4 Launch Deck — {version_label}"
    slide1.placeholders[1].text = f"DocGit Enterprise Release | Target ARR: {revenue_target}"

    slide2 = prs.slides.add_slide(prs.slide_layouts[1])
    slide2.shapes.title.text = "Key Launch Highlights"
    tf = slide2.placeholders[1].text_frame
    tf.text = bullets[0]
    for b in bullets[1:]:
        p = tf.add_paragraph()
        p.text = b

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def create_demo_workspace(target_dir: str | Path, overwrite: bool = False) -> dict[str, Any]:
    """Create a ready-to-use demo repository and a connected local bare remote."""
    base = Path(target_dir).resolve()
    repo_dir = base / "launch-docs"
    remote_dir = base / "launch-docs-remote.git"

    if base.exists() and overwrite:
        _force_rmtree(base)
    elif repo_dir.exists() and (repo_dir / ".git" / "HEAD").exists():
        return {
            "repo_path": str(repo_dir),
            "remote_path": str(remote_dir),
            "already_existed": True,
        }

    base.mkdir(parents=True, exist_ok=True)
    repo = DocGitRepo(repo_dir)
    repo.init(author_name="Alice Chen", author_email="alice@docgit.local")

    # Configure related document groups
    repo.save_groups(
        [
            {
                "id": "q4-launch-package",
                "name": "Q4 Launch Package",
                "description": "Core launch plan, budget spreadsheet, and executive deck",
                "files": [
                    "Q4_Launch_Plan.docx",
                    "Q4_Budget_Forecast.xlsx",
                    "Executive_Launch_Deck.pptx",
                ],
            },
            {
                "id": "legal-compliance",
                "name": "Legal & SLA Docs",
                "description": "Customer-facing enterprise SLA and release notes",
                "files": [
                    "Enterprise_SLA.pdf",
                    "Release_Notes.md",
                ],
            },
        ]
    )

    # Commit 1: Initial documents
    (repo_dir / "Q4_Launch_Plan.docx").write_bytes(_make_docx_v1())
    (repo_dir / "Q4_Budget_Forecast.xlsx").write_bytes(_make_xlsx_v1())
    (repo_dir / "Enterprise_SLA.pdf").write_bytes(_make_pdf_v1())
    (repo_dir / "Executive_Launch_Deck.pptx").write_bytes(
        _make_pptx(
            "Draft v1",
            [
                "Side-by-side and inline diffing for Word, PDF, and Excel",
                "Real Git remote push & fetch support",
                "Target 50 pilot customers in Q4",
            ],
            "$1.2M",
        )
    )
    (repo_dir / "Release_Notes.md").write_text(
        "# DocGit Enterprise v2.0 Release Notes\n\n"
        "## Highlights\n"
        "- Document diffing for .docx, .pdf, and .xlsx\n"
        "- Git push and fetch support\n",
        encoding="utf-8",
    )
    repo.stage()
    repo.commit("Initial Q4 launch documents, budget, and SLA v1.0")

    # Attach bare remote and push Commit 1
    repo.create_local_bare_remote(name="origin", bare_path=remote_dir)
    repo.push("origin", "main")

    # Commit 2: Revised plan, budget, and deck
    (repo_dir / "Q4_Launch_Plan.docx").write_bytes(_make_docx_v2())
    (repo_dir / "Q4_Budget_Forecast.xlsx").write_bytes(_make_xlsx_v2())
    (repo_dir / "Executive_Launch_Deck.pptx").write_bytes(
        _make_pptx(
            "Rev 2 (Board Approved)",
            [
                "Side-by-side and inline diffing for Word, PDF, Excel, and PowerPoint",
                "Cell-by-cell spreadsheet grid diffs with sheet tabs",
                "Real Git remote push, fetch, and incoming change preview",
                "Target 75 enterprise pilot customers across NA, EU, and APAC",
            ],
            "$1.8M",
        )
    )
    repo.stage()
    repo.commit("Revise Q4 budget ($145k), expand launch to APAC, update board deck")
    repo.push("origin", "main")

    # Simulate a collaborator pushing an SLA update to origin/main so Fetch immediately shows incoming changes!
    with tempfile.TemporaryDirectory() as tmp:
        collab_dir = Path(tmp) / "collab"
        collab = DocGitRepo(collab_dir)
        collab.clone_from(str(remote_dir))
        collab._run_git(["config", "user.name", "Marcus Rivera (Legal)"])
        collab._run_git(["config", "user.email", "marcus@docgit.local"])
        (collab_dir / "Enterprise_SLA.pdf").write_bytes(_make_pdf_v2())
        (collab_dir / "Release_Notes.md").write_text(
            "# DocGit Enterprise v2.0 Release Notes\n\n"
            "## Highlights\n"
            "- Side-by-side & inline document diffing for .docx, .pdf, .xlsx, .pptx, .odt, .ods\n"
            "- Spreadsheet grid diff mode with cell-level highlights\n"
            "- Git push, fetch, and incoming remote diff preview\n"
            "- Updated 99.95% uptime SLA and 7-year audit retention\n",
            encoding="utf-8",
        )
        collab.stage()
        collab.commit("Legal update: SLA v2.0 (99.95% uptime, 15m P1 response) & release notes")
        collab.push("origin", "main", set_upstream=False)

    # Leave uncommitted local edits in working tree so the user immediately sees live diffs!
    (repo_dir / "Q4_Launch_Plan.docx").write_bytes(_make_docx_working())
    (repo_dir / "Q4_Budget_Forecast.xlsx").write_bytes(_make_xlsx_working())

    return {
        "repo_path": str(repo_dir),
        "remote_path": str(remote_dir),
        "already_existed": False,
    }
