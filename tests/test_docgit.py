"""Comprehensive automated tests for DocGit extractors, diff engine, Git sync, CLI, and FastAPI API."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from docgit.demo import (
    _make_docx_v1,
    _make_docx_v2,
    _make_pdf_v1,
    _make_pdf_v2,
    _make_pptx,
    _make_xlsx_v1,
    _make_xlsx_v2,
    create_demo_workspace,
)
from docgit.diff_engine import diff_raw_bytes
from docgit.extractors import extract_document
from docgit.git_engine import DocGitRepo
from docgit.server import create_app


def _make_sample_odt(paragraph: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "content.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<office:document-content '
                'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                "<office:body><office:text>"
                "<text:h>ODT Heading</text:h>"
                f"<text:p>{paragraph}</text:p>"
                "</office:text></office:body></office:document-content>"
            ),
        )
    return buf.getvalue()


def test_extractors_and_diff_all_major_formats():
    # 1. Word (.docx)
    d1 = _make_docx_v1()
    d2 = _make_docx_v2()
    docx_diff = diff_raw_bytes(d1, d2, "plan.docx", "v1", "v2")
    assert docx_diff["category"] == "word"
    assert not docx_diff["is_identical"]
    assert docx_diff["stats"]["total_changes"] > 0
    assert any(r["status"] == "modified" for r in docx_diff["side_by_side"])
    assert any(r["status"] == "modified" for r in docx_diff["inline"])
    # Word-level spans exist on modified lines
    mod_row = next(r for r in docx_diff["inline"] if r["status"] == "modified")
    span_kinds = {sp["kind"] for sp in mod_row["spans"]}
    assert "add" in span_kinds or "del" in span_kinds

    # 2. PDF (.pdf)
    p1 = _make_pdf_v1()
    p2 = _make_pdf_v2()
    pdf_diff = diff_raw_bytes(p1, p2, "sla.pdf", "v1", "v2")
    assert pdf_diff["category"] == "pdf"
    assert pdf_diff["compare_metadata"]["pages"] == 2
    assert len(pdf_diff["sections"]) == 2
    assert not pdf_diff["is_identical"]

    # 3. Excel (.xlsx) with cell-by-cell spreadsheet grid diff
    x1 = _make_xlsx_v1()
    x2 = _make_xlsx_v2()
    xlsx_diff = diff_raw_bytes(x1, x2, "budget.xlsx", "v1", "v2")
    assert xlsx_diff["category"] == "spreadsheet"
    assert xlsx_diff["sheet_diffs"] is not None
    assert len(xlsx_diff["sheet_diffs"]) == 2
    budget_sheet = next(s for s in xlsx_diff["sheet_diffs"] if s["name"] == "Budget")
    assert budget_sheet["status"] == "modified"
    assert budget_sheet["stats"]["modified_cells"] > 0

    # 4. PowerPoint (.pptx)
    s1 = _make_pptx("Draft 1", ["Alpha", "Beta"], "$1.0M")
    s2 = _make_pptx("Draft 2", ["Alpha", "Gamma"], "$1.5M")
    pptx_diff = diff_raw_bytes(s1, s2, "deck.pptx", "v1", "v2")
    assert pptx_diff["category"] == "presentation"
    assert pptx_diff["compare_metadata"]["slides"] == 2
    assert not pptx_diff["is_identical"]

    # 5. OpenDocument Text (.odt)
    o1 = _make_sample_odt("Original contract clause.")
    o2 = _make_sample_odt("Updated contract clause with SLA.")
    odt_diff = diff_raw_bytes(o1, o2, "contract.odt", "v1", "v2")
    assert odt_diff["category"] == "word"
    assert not odt_diff["is_identical"]

    # 6. CSV spreadsheet diff
    csv1 = b"Name,Amount\nHosting,100\nSupport,50\n"
    csv2 = b"Name,Amount\nHosting,125\nSupport,50\nTraining,40\n"
    csv_diff = diff_raw_bytes(csv1, csv2, "costs.csv", "v1", "v2")
    assert csv_diff["category"] == "spreadsheet"
    assert csv_diff["sheet_diffs"] is not None
    assert csv_diff["sheet_diffs"][0]["stats"]["modified_cells"] == 1
    assert csv_diff["sheet_diffs"][0]["stats"]["added_cells"] == 2

    # 7. Identical document check
    same = diff_raw_bytes(d1, d1, "plan.docx", "v1", "v1")
    assert same["is_identical"] is True
    assert same["stats"]["total_changes"] == 0


def test_git_push_fetch_pull_and_incoming_diff(tmp_path: Path):
    info = create_demo_workspace(tmp_path / "demo", overwrite=True)
    repo = DocGitRepo(info["repo_path"])

    # Local repo has uncommitted edits to docx and xlsx
    st = repo.get_status()
    assert st["is_git_repo"] is True
    changed_paths = {c["path"] for c in st["changes"] if not c["is_meta"]}
    assert "Q4_Launch_Plan.docx" in changed_paths
    assert "Q4_Budget_Forecast.xlsx" in changed_paths

    # Fetch from origin should detect the collaborator's SLA v2.0 commit!
    fetch_res = repo.fetch("origin")
    assert len(fetch_res["incoming_commits"]) == 1
    incoming_paths = {f["path"] for f in fetch_res["incoming_files"]}
    assert "Enterprise_SLA.pdf" in incoming_paths
    assert "Release_Notes.md" in incoming_paths

    # Diff HEAD vs origin/main for Enterprise_SLA.pdf BEFORE pulling!
    base_pdf = repo.read_file_at_ref("Enterprise_SLA.pdf", "HEAD")
    remote_pdf = repo.read_file_at_ref("Enterprise_SLA.pdf", "origin/main")
    assert base_pdf is not None and remote_pdf is not None
    pdf_diff = diff_raw_bytes(base_pdf, remote_pdf, "Enterprise_SLA.pdf", "HEAD", "origin/main")
    assert not pdf_diff["is_identical"]
    assert pdf_diff["stats"]["total_changes"] > 0

    # Commit local edits, pull remote (non-conflicting), and push back to origin!
    repo.stage()
    repo.commit("Finalize Q4 launch plan and budget forecast")
    pull_res = repo.pull("origin", "main")
    assert pull_res["remote"] == "origin"

    push_res = repo.push("origin", "main")
    assert push_res["remote"] == "origin"
    assert repo.get_upstream_info()["ahead"] == 0
    assert repo.get_upstream_info()["behind"] == 0


def test_fastapi_endpoints_end_to_end(tmp_path: Path):
    demo_dir = tmp_path / "api-demo"
    info = create_demo_workspace(demo_dir, overwrite=True)
    app = create_app(repo_path=info["repo_path"])
    client = TestClient(app)

    # Health
    r = client.get("/api/health")
    assert r.status_code == 200
    assert ".docx" in r.json()["supported_extensions"]
    assert ".pdf" in r.json()["supported_extensions"]
    assert ".xlsx" in r.json()["supported_extensions"]

    # Repo status
    r = client.get("/api/repo")
    assert r.status_code == 200
    repo_json = r.json()
    assert repo_json["is_git_repo"] is True
    assert len(repo_json["groups"]) == 2

    # Diff endpoint (HEAD vs WORKING)
    r = client.get("/api/diff", params={"path": "Q4_Budget_Forecast.xlsx", "base": "HEAD", "compare": "WORKING"})
    assert r.status_code == 200
    diff_json = r.json()
    assert diff_json["sheet_diffs"] is not None
    assert not diff_json["is_identical"]

    # Upload a new document via multipart endpoint
    r = client.post(
        "/api/upload",
        files=[("files", ("notes.txt", b"Line 1\nLine 2\n", "text/plain"))],
        data={"subdir": ""},
    )
    assert r.status_code == 200
    assert r.json()["uploaded"][0]["path"] == "notes.txt"

    # Fetch via API
    r = client.post("/api/fetch", json={"remote": "origin"})
    assert r.status_code == 200
    assert len(r.json()["result"]["incoming_commits"]) == 1

    # Download historical version via API
    r = client.get("/api/download", params={"path": "Enterprise_SLA.pdf", "ref": "origin/main"})
    assert r.status_code == 200
    assert r.content.startswith(b"%PDF")

    # Restore file via API
    r = client.post("/api/restore", json={"path": "Q4_Launch_Plan.docx", "ref": "HEAD"})
    assert r.status_code == 200
    assert r.json()["restored"]["restored_from"] == "HEAD"


def test_extract_document_handles_rtf_and_binary():
    rtf = rb"{\rtf1\ansi Hello \b World\b0\par Second line}"
    doc = extract_document(rtf, "memo.rtf")
    assert doc.category == "word"
    assert any("Hello" in line for line in doc.lines)

    bin_doc = extract_document(b"\x00\x01\x02\xff\xfe", "archive.bin")
    assert bin_doc.is_binary_only is True


def test_visual_pdf_diff_and_rich_html_docx_diff():
    from docgit.rich_html import compute_rich_html_diff
    from docgit.visual_renderer import compute_visual_diff, get_cached_visual_image

    # 1. Visual PDF page diff (PyMuPDF + Pillow highlight boxes + inline redline overlay)
    p1 = _make_pdf_v1()
    p2 = _make_pdf_v2()
    vis = compute_visual_diff(p1, p2, "Enterprise_SLA.pdf", "v1", "v2", dpi=96)
    assert vis["available"] is True
    assert vis["total_pages"] == 2
    assert vis["changed_pages"] == 2
    assert vis["pages"][0]["region_count"] > 0
    cache_key = vis["cache_key"]
    assert get_cached_visual_image(cache_key, "p1_base_diff.png") is not None
    assert get_cached_visual_image(cache_key, "p1_compare_diff.png") is not None
    assert get_cached_visual_image(cache_key, "p1_overlay.png") is not None

    # 2. Rich Formatted HTML diff for .docx preserving styled tables & embedded pictures!
    d1 = _make_docx_v1()
    d2 = _make_docx_v2()
    rich = compute_rich_html_diff(d1, d2, "Q4_Launch_Plan.docx")
    assert rich["available"] is True
    kinds = {b["kind"] for b in rich["blocks"]}
    assert "table" in kinds
    assert "image" in kinds
    img_block = next(b for b in rich["blocks"] if b["kind"] == "image")
    assert "data:image/png;base64," in img_block["inline_html"]
    tbl_block = next(b for b in rich["blocks"] if b["kind"] == "table")
    assert "<table" in tbl_block["inline_html"]
    assert "dg-add" in tbl_block["inline_html"] or "dg-del" in tbl_block["inline_html"]


def test_multi_project_registry_and_switching(tmp_path: Path):
    p1 = tmp_path / "project-alpha"
    p2 = tmp_path / "project-beta"
    r1 = DocGitRepo(p1)
    r1.init()
    (p1 / "alpha.txt").write_text("Alpha doc v1\n", encoding="utf-8")
    r1.stage()
    r1.commit("Add alpha doc")

    reg_file = tmp_path / "projects.json"
    app = create_app(repo_path=p1, registry_file=reg_file)
    client = TestClient(app)

    # Initial project auto-registered
    res = client.get("/api/projects")
    assert res.status_code == 200
    projs = res.json()["projects"]
    assert len(projs) == 1
    assert projs[0]["active"] is True
    assert projs[0]["name"] == "project-alpha"

    # Open & initialize second project with custom display name
    res = client.post(
        "/api/repo/open",
        json={"path": str(p2), "init_if_needed": True, "name": "Beta Legal Docs"},
    )
    assert res.status_code == 200
    assert res.json()["is_git_repo"] is True

    # Both projects should now appear in registry, Beta active
    projs = client.get("/api/projects").json()["projects"]
    assert len(projs) == 2
    by_name = {p["name"]: p for p in projs}
    assert by_name["Beta Legal Docs"]["active"] is True
    assert by_name["project-alpha"]["active"] is False

    # Switch back to Alpha by ID
    alpha_id = by_name["project-alpha"]["id"]
    sw = client.post("/api/projects/switch", json={"id": alpha_id})
    assert sw.status_code == 200
    assert sw.json()["repo"]["name"] == "project-alpha"
    assert any(f["path"] == "alpha.txt" for f in sw.json()["repo"]["files"])

    # Remove Beta from registry
    beta_id = by_name["Beta Legal Docs"]["id"]
    rem = client.delete(f"/api/projects/{beta_id}")
    assert rem.status_code == 200
    assert len(rem.json()["projects"]) == 1


def test_ignores_office_temp_lock_files(tmp_path: Path):
    repo_dir = tmp_path / "office-locks"
    repo = DocGitRepo(repo_dir)
    repo.init()

    # Create a real doc plus Office temp lock files (~$*, .~lock.*#, *.tmp)
    (repo_dir / "Budget.xlsx").write_bytes(_make_xlsx_v1())
    (repo_dir / "~$Budget.xlsx").write_bytes(b"lock")
    (repo_dir / "~$Report.docx").write_bytes(b"lock")
    (repo_dir / ".~lock.Report.docx#").write_bytes(b"lock")
    (repo_dir / "draft.tmp").write_bytes(b"tmp")

    st = repo.get_status()
    change_paths = {c["path"] for c in st["changes"] if not c["is_meta"]}
    file_paths = {f["path"] for f in st["files"]}
    assert "Budget.xlsx" in change_paths
    assert "~$Budget.xlsx" not in change_paths
    assert "~$Report.docx" not in change_paths
    assert ".~lock.Report.docx#" not in change_paths
    assert "draft.tmp" not in change_paths
    assert "~$Budget.xlsx" not in file_paths

    # Even git stage(None) must not stage ~$ lock files
    repo.stage(None)
    repo.commit("Add Budget only")
    tracked = set(repo._git_text(["ls-files"]).splitlines())
    assert "Budget.xlsx" in tracked
    assert "~$Budget.xlsx" not in tracked
    assert "~$Report.docx" not in tracked



