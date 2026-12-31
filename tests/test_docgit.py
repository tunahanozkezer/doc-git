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


def test_partial_revert_xlsx_cell_and_row_and_csv():
    from docgit.demo import _make_xlsx_working
    from docgit.partial_revert import revert_document_change

    base_xlsx = _make_xlsx_v2()
    work_xlsx = _make_xlsx_working()

    # In Budget sheet:
    # Row 2 Col C changed from 44000 -> 46500
    # Row 3 Col E changed from "Approved" -> "Completed"
    before = diff_raw_bytes(base_xlsx, work_xlsx, "Q4_Budget_Forecast.xlsx", "HEAD", "WORKING")
    assert before["can_partial_revert"] is True
    budget_before = next(s for s in before["sheet_diffs"] if s["name"] == "Budget")
    assert budget_before["rows"][1]["cells"][2]["old_value"] == "44000"
    assert budget_before["rows"][1]["cells"][2]["new_value"] == "46500"
    assert budget_before["rows"][2]["cells"][4]["old_value"] == "Approved"
    assert budget_before["rows"][2]["cells"][4]["new_value"] == "Completed"

    # Revert ONLY cell C2 in Budget sheet!
    reverted_bytes, summary = revert_document_change(
        base_xlsx,
        work_xlsx,
        "Q4_Budget_Forecast.xlsx",
        {"kind": "sheet_cell", "sheet": "Budget", "row": 2, "col": "C"},
    )
    assert "C2" in summary
    after = diff_raw_bytes(base_xlsx, reverted_bytes, "Q4_Budget_Forecast.xlsx", "HEAD", "WORKING")
    budget_after = next(s for s in after["sheet_diffs"] if s["name"] == "Budget")
    # Cell C2 is now reverted back to 44000 (equal)
    assert budget_after["rows"][1]["cells"][2]["status"] == "equal"
    assert budget_after["rows"][1]["cells"][2]["new_value"] == "44000"
    # Other cell edits remain untouched!
    assert budget_after["rows"][2]["cells"][4]["status"] == "modified"
    assert budget_after["rows"][2]["cells"][4]["new_value"] == "Completed"

    # Revert entire row 4 in Headcount sheet (Solutions 9 -> 10)
    reverted_row_bytes, row_summary = revert_document_change(
        base_xlsx,
        reverted_bytes,
        "Q4_Budget_Forecast.xlsx",
        {"kind": "sheet_row", "sheet": "Headcount", "row": 4},
    )
    assert "row 4" in row_summary
    after_row = diff_raw_bytes(base_xlsx, reverted_row_bytes, "Q4_Budget_Forecast.xlsx", "HEAD", "WORKING")
    hc_after = next(s for s in after_row["sheet_diffs"] if s["name"] == "Headcount")
    assert hc_after["status"] == "equal"
    # Budget row 3 col E still untouched
    budget_after2 = next(s for s in after_row["sheet_diffs"] if s["name"] == "Budget")
    assert budget_after2["rows"][2]["cells"][4]["new_value"] == "Completed"

    # CSV single-cell revert
    csv_base = b"Item,Cost,Owner\nCloud,100,Ops\nSupport,50,CS\n"
    csv_work = b"Item,Cost,Owner\nCloud,150,Ops\nSupport,75,Sales\n"
    csv_rev, _ = revert_document_change(
        csv_base,
        csv_work,
        "costs.csv",
        {"kind": "sheet_cell", "sheet": "costs", "row": 2, "col": "B"},
    )
    assert b"Cloud,100,Ops" in csv_rev
    assert b"Support,75,Sales" in csv_rev


def test_partial_revert_docx_blocks_images_and_table_cells():
    from docgit.demo import _make_docx_working
    from docgit.partial_revert import revert_document_change
    from docgit.rich_html import compute_rich_html_diff

    base_docx = _make_docx_v2()
    work_docx = _make_docx_working()

    rich = compute_rich_html_diff(base_docx, work_docx, "Q4_Launch_Plan.docx")
    assert rich["available"] is True

    # 1. Revert a single modified table cell (Partner Readiness Workshop date: Nov 18 -> Nov 20)
    tbl_block = next(b for b in rich["blocks"] if b["kind"] == "table" and b["status"] == "modified")
    assert tbl_block.get("table_diff") is not None
    mod_cell = None
    for row in tbl_block["table_diff"]["rows"]:
        for cell in row["cells"]:
            if cell["status"] == "modified" and cell.get("revert_target"):
                mod_cell = cell
                break
        if mod_cell:
            break
    assert mod_cell is not None
    assert "Nov 20, 2026" in mod_cell["old_text"]
    assert "Nov 18, 2026" in mod_cell["new_text"]

    after_cell_bytes, _ = revert_document_change(
        base_docx,
        work_docx,
        "Q4_Launch_Plan.docx",
        mod_cell["revert_target"],
    )
    rich_after_cell = compute_rich_html_diff(base_docx, after_cell_bytes, "Q4_Launch_Plan.docx")
    # Table should now be equal!
    tbl_after = next(b for b in rich_after_cell["blocks"] if b["kind"] == "table")
    assert tbl_after["status"] == "equal"
    # Other paragraph edits (e.g. $152,500) must still be present!
    doc_after_cell = extract_document(after_cell_bytes, "Q4_Launch_Plan.docx")
    assert any("$152,500" in line for line in doc_after_cell.lines)

    # 2. Revert an added paragraph (Post-Launch Review body)
    added_para = next(b for b in rich_after_cell["blocks"] if b["status"] == "add" and b["kind"] == "paragraph")
    after_add_rev, _ = revert_document_change(
        base_docx,
        after_cell_bytes,
        "Q4_Launch_Plan.docx",
        added_para["revert_target"],
    )
    doc_after_add = extract_document(after_add_rev, "Q4_Launch_Plan.docx")
    assert not any("retrospective 14 days" in line for line in doc_after_add.lines)
    assert any("$152,500" in line for line in doc_after_add.lines)

    # 3. Revert a modified embedded image (verifies image relationship migration!)
    rich_before_img = compute_rich_html_diff(base_docx, after_add_rev, "Q4_Launch_Plan.docx")
    img_block = next(b for b in rich_before_img["blocks"] if b["kind"] == "image" and b["status"] == "modified")
    after_img_rev, _ = revert_document_change(
        base_docx,
        after_add_rev,
        "Q4_Launch_Plan.docx",
        img_block["revert_target"],
    )
    rich_after_img = compute_rich_html_diff(base_docx, after_img_rev, "Q4_Launch_Plan.docx")
    img_after = next(b for b in rich_after_img["blocks"] if b["kind"] == "image")
    assert img_after["status"] == "equal"


def test_partial_revert_text_and_pptx():
    from docgit.partial_revert import revert_document_change

    # 1. Text line & hunk revert
    base_md = b"# Notes\r\nAlpha\r\nBeta\r\nGamma\r\n"
    work_md = b"# Notes\r\nAlpha edited\r\nBeta\r\nGamma edited\r\nDelta added\r\n"
    diff_md = diff_raw_bytes(base_md, work_md, "notes.md", "HEAD", "WORKING")
    first_mod = next(r for r in diff_md["inline"] if r["status"] == "modified")
    rev_md, _ = revert_document_change(base_md, work_md, "notes.md", first_mod["revert_target"])
    assert rev_md == b"# Notes\r\nAlpha\r\nBeta\r\nGamma edited\r\nDelta added\r\n"

    # 2. PowerPoint slide title & bullet revert
    p1 = _make_pptx("Draft 1", ["Alpha", "Beta"], "$1.0M")
    p2 = _make_pptx("Draft 2", ["Alpha", "Gamma"], "$1.5M")
    diff_pptx = diff_raw_bytes(p1, p2, "deck.pptx", "HEAD", "WORKING")
    mod_bullet = next(
        r for r in diff_pptx["inline"] if r["status"] == "modified" and r.get("revert_target") and r["revert_target"]["item_kind"] == "shape_para" and "Gamma" in r["text"]
    )
    rev_pptx, _ = revert_document_change(p1, p2, "deck.pptx", mod_bullet["revert_target"])
    doc_rev = extract_document(rev_pptx, "deck.pptx")
    assert any("Beta" in line for line in doc_rev.lines)
    assert any("Draft 2" in line for line in doc_rev.lines)


def test_amend_commit_and_force_push_and_revert_api(tmp_path: Path):
    repo_dir = tmp_path / "repo"
    bare_dir = tmp_path / "remote.git"
    repo = DocGitRepo(repo_dir)
    repo.init()
    repo.create_local_bare_remote("origin", bare_dir)

    (repo_dir / "budget.xlsx").write_bytes(_make_xlsx_v1())
    (repo_dir / "notes.md").write_text("Line 1\nLine 2\n", encoding="utf-8")
    repo.stage()
    c1 = repo.commit("Initial budget and notes")
    repo.push("origin", "main")

    # Modify notes and amend the commit with a new message
    (repo_dir / "notes.md").write_text("Line 1\nLine 2 updated\n", encoding="utf-8")
    c1_amended = repo.commit("Initial budget and updated notes", stage_all=True, amend=True)
    assert c1_amended["amended"] is True
    assert c1_amended["hash"] != c1["hash"]
    assert len(repo.get_log()) == 1

    # Normal push should fail because history diverged after amend
    import pytest
    from docgit.git_engine import GitError

    with pytest.raises(GitError):
        repo.push("origin", "main")

    # Force push with lease should succeed!
    fp_res = repo.push("origin", "main", force_with_lease=True)
    assert fp_res["force_with_lease"] is True
    assert repo.get_upstream_info()["ahead"] == 0

    # Test API endpoints: /api/commit (amend), /api/push (force), /api/revert-change
    app = create_app(repo_path=repo_dir, registry_file=tmp_path / "projects.json")
    client = TestClient(app)

    # Modify budget.xlsx in working tree
    (repo_dir / "budget.xlsx").write_bytes(_make_xlsx_v2())
    rev_resp = client.post(
        "/api/revert-change",
        json={
            "path": "budget.xlsx",
            "base": "HEAD",
            "target": {"kind": "sheet_cell", "sheet": "Budget", "row": 2, "col": "C"},
        },
    )
    assert rev_resp.status_code == 200
    assert "C2" in rev_resp.json()["reverted"]["summary"]

    # Verify via /api/diff that C2 is equal (35000) while C3 is still modified (18000 -> 22000)
    d_resp = client.get("/api/diff", params={"path": "budget.xlsx", "base": "HEAD", "compare": "WORKING"})
    assert d_resp.status_code == 200
    budget_sheet = next(s for s in d_resp.json()["sheet_diffs"] if s["name"] == "Budget")
    assert budget_sheet["rows"][1]["cells"][2]["status"] == "equal"
    assert budget_sheet["rows"][2]["cells"][2]["status"] == "modified"

    # Amend via API (message-only edit after staging budget)
    amend_resp = client.post(
        "/api/commit",
        json={"message": "Amended via API", "stage_all": True, "amend": True},
    )
    assert amend_resp.status_code == 200
    assert amend_resp.json()["commit"]["amended"] is True
    assert amend_resp.json()["commit"]["message"] == "Amended via API"

    # Force push (--force) via API
    push_resp = client.post("/api/push", json={"remote": "origin", "force": True})
    assert push_resp.status_code == 200
    assert push_resp.json()["result"]["force"] is True


def test_visual_discard_pdf_regions_and_pages(tmp_path: Path):
    from docgit.demo import _make_pdf
    from docgit.partial_revert import revert_document_change
    from docgit.visual_renderer import compute_visual_diff

    p1 = _make_pdf_v1()
    p2 = _make_pdf_v2()

    vis = compute_visual_diff(p1, p2, "Enterprise_SLA.pdf", "HEAD", "WORKING", dpi=96)
    assert vis["available"] is True
    assert vis["can_visual_discard"] is True
    assert len(vis["pages"]) == 2
    assert len(vis["pages"][0]["regions"]) >= 2
    assert vis["pages"][0]["page_revert_target"]["kind"] == "pdf_page"

    # 1. Discard ONLY the first visual region on Page 1
    first_region = vis["pages"][0]["regions"][0]
    assert first_region["revert_target"]["kind"] == "pdf_region"
    assert 0 <= first_region["x_pct"] <= 100
    assert 0 < first_region["w_pct"] <= 100

    after_r0, summary = revert_document_change(p1, p2, "Enterprise_SLA.pdf", first_region["revert_target"])
    assert "Page 1" in summary
    vis_after_r0 = compute_visual_diff(p1, after_r0, "Enterprise_SLA.pdf", "HEAD", "WORKING", dpi=96)
    assert len(vis_after_r0["pages"][0]["regions"]) == len(vis["pages"][0]["regions"]) - 1
    # Page 2 must still be modified
    assert vis_after_r0["pages"][1]["status"] == "modified"

    # 2. Discard ALL remaining visual changes on Page 2 via page_revert_target
    after_p2, p2_summary = revert_document_change(
        p1, after_r0, "Enterprise_SLA.pdf", vis_after_r0["pages"][1]["page_revert_target"]
    )
    assert "Page 2" in p2_summary
    vis_after_p2 = compute_visual_diff(p1, after_p2, "Enterprise_SLA.pdf", "HEAD", "WORKING", dpi=96)
    assert vis_after_p2["pages"][1]["status"] == "equal"
    assert vis_after_p2["pages"][0]["status"] == "modified"

    # 3. Added page removal & deleted page restoration
    pdf_2p = _make_pdf("Spec", [["Page 1 body"], ["Page 2 body"]])
    pdf_3p = _make_pdf("Spec", [["Page 1 body"], ["Page 2 body"], ["Page 3 added"]])
    vis_add = compute_visual_diff(pdf_2p, pdf_3p, "Spec.pdf", "HEAD", "WORKING", dpi=96)
    assert vis_add["pages"][2]["status"] == "added"
    removed_add, _ = revert_document_change(pdf_2p, pdf_3p, "Spec.pdf", vis_add["pages"][2]["page_revert_target"])
    vis_removed = compute_visual_diff(pdf_2p, removed_add, "Spec.pdf", "HEAD", "WORKING", dpi=96)
    assert vis_removed["total_pages"] == 2
    assert vis_removed["changed_pages"] == 0

    vis_del = compute_visual_diff(pdf_3p, pdf_2p, "Spec.pdf", "HEAD", "WORKING", dpi=96)
    assert vis_del["pages"][2]["status"] == "deleted"
    restored_del, _ = revert_document_change(pdf_3p, pdf_2p, "Spec.pdf", vis_del["pages"][2]["page_revert_target"])
    vis_restored = compute_visual_diff(pdf_3p, restored_del, "Spec.pdf", "HEAD", "WORKING", dpi=96)
    assert vis_restored["total_pages"] == 3
    assert vis_restored["changed_pages"] == 0

    # 4. End-to-end API flow: /api/visual/diff -> /api/revert-change -> /api/visual/diff
    repo_dir = tmp_path / "pdf-visual-repo"
    repo = DocGitRepo(repo_dir)
    repo.init()
    (repo_dir / "Enterprise_SLA.pdf").write_bytes(p1)
    repo.stage()
    repo.commit("Initial SLA v1")
    (repo_dir / "Enterprise_SLA.pdf").write_bytes(p2)

    app = create_app(repo_path=repo_dir, registry_file=tmp_path / "projects.json")
    client = TestClient(app)

    v_resp = client.get("/api/visual/diff", params={"path": "Enterprise_SLA.pdf", "base": "HEAD", "compare": "WORKING", "dpi": 96})
    assert v_resp.status_code == 200
    v_data = v_resp.json()
    assert v_data["can_visual_discard"] is True
    target_region = v_data["pages"][0]["regions"][0]["revert_target"]

    rev_resp = client.post(
        "/api/revert-change",
        json={"path": "Enterprise_SLA.pdf", "base": "HEAD", "target": target_region},
    )
    assert rev_resp.status_code == 200

    v_after = client.get("/api/visual/diff", params={"path": "Enterprise_SLA.pdf", "base": "HEAD", "compare": "WORKING", "dpi": 96}).json()
    assert len(v_after["pages"][0]["regions"]) == len(v_data["pages"][0]["regions"]) - 1


def test_visual_target_resolver_docx_xlsx_pptx_and_batch_revert():
    from docgit.demo import _make_docx_working, _make_xlsx_working
    from docgit.partial_revert import revert_document_change
    from docgit.visual_targets import VisualTargetResolver

    # 1. Word (.docx): table cell, modified paragraph, and multi-block batch revert
    d_base = _make_docx_v2()
    d_work = _make_docx_working()
    docx_res = VisualTargetResolver(d_base, d_work, "Q4_Launch_Plan.docx")
    assert docx_res.supported is True

    cell_matches = docx_res._match_docx_box_candidates(
        "Nov 20, 2026",
        "Nov 18, 2026",
        "Partner Readiness Workshop Solutions Nov 20, 2026",
        "Partner Readiness Workshop Solutions Nov 18, 2026",
    )
    assert len(cell_matches) == 1
    assert cell_matches[0]["revert_target"]["kind"] == "docx_table_cell"

    added_matches = docx_res._match_docx_box_candidates(
        "",
        "4. Post-Launch Review Conduct retrospective 14 days post-launch and publish adoption scorecard.",
        "",
        "4. Post-Launch Review Conduct retrospective 14 days post-launch and publish adoption scorecard.",
    )
    assert len(added_matches) == 2
    batch_target = {
        "kind": "batch",
        "targets": [cell_matches[0]["revert_target"], *[m["revert_target"] for m in added_matches]],
        "label": "Discarded visual changes on Page 1",
    }
    d_reverted, d_sum = revert_document_change(d_base, d_work, "Q4_Launch_Plan.docx", batch_target)
    assert d_sum == "Discarded visual changes on Page 1"
    d_extracted = extract_document(d_reverted, "Q4_Launch_Plan.docx")
    assert not any("Post-Launch Review" in line for line in d_extracted.lines)
    assert not any("retrospective 14 days" in line for line in d_extracted.lines)
    assert any("Nov 20, 2026" in line for line in d_extracted.lines)
    # Unselected edit ($152,500) must remain intact
    assert any("$152,500" in line for line in d_extracted.lines)

    # 2. Excel (.xlsx): single cell + added row batch revert
    x_base = _make_xlsx_v2()
    x_work = _make_xlsx_working()
    xlsx_res = VisualTargetResolver(x_base, x_work, "Q4_Budget_Forecast.xlsx")
    assert xlsx_res.supported is True
    cell_targets, cell_label, cell_kind = xlsx_res._match_xlsx_box(
        xlsx_res._xlsx_sheets,
        "44000",
        "46500",
        "Cloud Infrastructure 28000 44000 DevOps Approved",
        "Cloud Infrastructure 28000 46500 DevOps Approved",
        0,
    )
    assert cell_kind == "sheet_cell"
    assert cell_targets[0] == {"kind": "sheet_cell", "sheet": "Budget", "row": 2, "col": "C"}
    assert "Budget!C2" in cell_label

    # 3. PowerPoint (.pptx): batch revert on slide items
    s1 = _make_pptx("Draft 1", ["Alpha", "Beta"], "$1.0M")
    s2 = _make_pptx("Draft 2", ["Alpha", "Gamma"], "$1.5M")
    pptx_res = VisualTargetResolver(s1, s2, "deck.pptx")
    slide0_targets = [c["revert_target"] for c in pptx_res._pptx_items_by_slide[0]]
    assert len(slide0_targets) >= 2
    s_rev, _ = revert_document_change(
        s1,
        s2,
        "deck.pptx",
        {"kind": "batch", "targets": slide0_targets, "label": "Discarded Slide 1"},
    )
    s_extracted = extract_document(s_rev, "deck.pptx")
    assert any("Draft 1" in line for line in s_extracted.lines)
    assert any("$1.0M" in line for line in s_extracted.lines)
    # Slide 2 ("Gamma") must remain untouched!
    assert any("Gamma" in line for line in s_extracted.lines)


def test_commit_branch_tree_and_checkout_commit(tmp_path: Path):
    repo_dir = tmp_path / "tree-repo"
    repo = DocGitRepo(repo_dir)
    repo.init()

    (repo_dir / "doc.md").write_text("v1 initial\n", encoding="utf-8")
    repo.stage()
    c1 = repo.commit("Initial v1")

    (repo_dir / "doc.md").write_text("v2 main\n", encoding="utf-8")
    repo.stage()
    c2 = repo.commit("Update on main")

    # Create a side branch from c1 (branching tree!)
    repo.checkout_ref(c1["hash"])
    repo.create_branch("feature/alt", checkout=True)
    (repo_dir / "doc.md").write_text("v2 feature\n", encoding="utf-8")
    repo.stage()
    c3 = repo.commit("Update on feature branch")

    # Return to main
    repo.checkout_branch("main")

    app = create_app(repo_path=repo_dir, registry_file=tmp_path / "projects.json")
    client = TestClient(app)

    # All-branches commit log includes c1, c2 (main), and c3 (feature/alt)
    res = client.get("/api/commits", params={"all_branches": "true"})
    assert res.status_code == 200
    data = res.json()
    hashes = {c["hash"] for c in data["commits"]}
    assert {c1["hash"], c2["hash"], c3["hash"]}.issubset(hashes)
    assert data["head_hash"] == c2["hash"]
    assert data["is_detached"] is False
    c2_item = next(c for c in data["commits"] if c["hash"] == c2["hash"])
    assert c2_item["is_head"] is True

    # Double-click checkout of historical commit c1 via /api/checkout
    co = client.post("/api/checkout", json={"target": c1["hash"]})
    assert co.status_code == 200
    co_data = co.json()
    assert co_data["checkout"]["is_detached"] is True
    assert co_data["checkout"]["head_hash"] == c1["hash"]
    assert co_data["repo"]["is_detached"] is True
    assert (repo_dir / "doc.md").read_text(encoding="utf-8") == "v1 initial\n"

    # All-branches log STILL shows all 3 commits while detached at c1!
    res_det = client.get("/api/commits", params={"all_branches": "true"}).json()
    assert {c1["hash"], c2["hash"], c3["hash"]}.issubset({c["hash"] for c in res_det["commits"]})
    assert next(c for c in res_det["commits"] if c["hash"] == c1["hash"])["is_head"] is True

    # Checkout feature/alt branch
    co_feat = client.post("/api/checkout", json={"target": "feature/alt"})
    assert co_feat.status_code == 200
    assert co_feat.json()["checkout"]["is_detached"] is False
    assert co_feat.json()["checkout"]["branch"] == "feature/alt"
    assert (repo_dir / "doc.md").read_text(encoding="utf-8") == "v2 feature\n"

    # Dirty working tree safety: refuse checkout that would overwrite uncommitted doc changes
    (repo_dir / "doc.md").write_text("uncommitted work\n", encoding="utf-8")
    co_dirty = client.post("/api/checkout", json={"target": "main"})
    assert co_dirty.status_code == 400
    assert (repo_dir / "doc.md").read_text(encoding="utf-8") == "uncommitted work\n"


def test_ui_disables_browser_translate(tmp_path: Path):
    import json
    from docgit.desktop import _disable_profile_translate

    root = Path(__file__).resolve().parent.parent
    html_paths = [root / "frontend" / "index.html"]
    built_index = root / "docgit" / "static" / "index.html"
    if built_index.is_file():
        html_paths.append(built_index)
    for html_path in html_paths:
        html_text = html_path.read_text(encoding="utf-8")
        assert 'translate="no"' in html_text
        assert 'class="notranslate"' in html_text
        assert '<meta name="google" content="notranslate" />' in html_text

    # Fresh profile directory
    profile_dir = tmp_path / "edge-profile"
    _disable_profile_translate(profile_dir)
    prefs_file = profile_dir / "Default" / "Preferences"
    assert prefs_file.is_file()
    data = json.loads(prefs_file.read_text(encoding="utf-8"))
    assert data["translate"]["enabled"] is False

    # Existing preferences preserved while overriding translate.enabled
    prefs_file.write_text(
        json.dumps({"browser": {"show_home_button": False}, "translate": {"enabled": True}}),
        encoding="utf-8",
    )
    _disable_profile_translate(profile_dir)
    updated = json.loads(prefs_file.read_text(encoding="utf-8"))
    assert updated["browser"]["show_home_button"] is False
    assert updated["translate"]["enabled"] is False


def test_visual_renderer_batch_parallel_dedup_and_prewarm(tmp_path: Path, monkeypatch):
    import time
    import pymupdf
    from docgit import visual_renderer as vr

    # Isolate render cache to tmp_path so tests never pollute system temp cache
    monkeypatch.setattr(vr, "RENDER_CACHE_ROOT", tmp_path / "render-cache")

    def _make_multipage_pdf(lines_per_page: list[str]) -> bytes:
        doc = pymupdf.open()
        for text in lines_per_page:
            page = doc.new_page(width=400, height=300)
            page.insert_text((40, 80), text, fontsize=18)
        data = doc.tobytes()
        doc.close()
        return data

    # 1. Multi-page parallel diff + unchanged page PNG deduplication
    base_pdf = _make_multipage_pdf(["Page 1 Same", "Page 2 Old Value", "Page 3 Same", "Page 4 Old"])
    comp_pdf = _make_multipage_pdf(["Page 1 Same", "Page 2 New Value", "Page 3 Same", "Page 4 New"])

    res = vr.compute_visual_diff(base_pdf, comp_pdf, "report.pdf", dpi=96)
    assert res["available"] is True
    assert res["total_pages"] == 4
    assert res["changed_pages"] == 2
    assert [p["status"] for p in res["pages"]] == ["equal", "modified", "equal", "modified"]

    # Unchanged pages reuse 1 PNG URL for all 5 slots (no 5x redundant PNG writes)
    p1_urls = res["pages"][0]["urls"]
    assert len(set(p1_urls.values())) == 1
    p3_urls = res["pages"][2]["urls"]
    assert len(set(p3_urls.values())) == 1

    # Changed pages have distinct clean/diff/overlay PNGs
    p2_urls = res["pages"][1]["urls"]
    assert len(set(p2_urls.values())) == 5
    diff_dir = vr.RENDER_CACHE_ROOT / "diffs" / res["cache_key"]
    assert (diff_dir / "p1_base.png").exists()
    assert not (diff_dir / "p1_overlay.png").exists()
    assert (diff_dir / "p2_overlay.png").exists()

    # 2. Batch MS Office COM export deduplicates identical inputs & launches Excel only once
    com_calls: list[tuple[str, int]] = []

    def _fake_mso_batch(jobs, kind):
        com_calls.append((kind, len(jobs)))
        succeeded = {}
        for inp, out in jobs:
            out.write_bytes(base_pdf)
            succeeded[inp] = out
        return succeeded, ""

    monkeypatch.setattr(vr, "find_libreoffice", lambda: None)
    monkeypatch.setattr(vr, "find_ms_office", lambda: {"word": None, "excel": "C:\\EXCEL.EXE", "powerpoint": None})
    monkeypatch.setattr(vr, "_convert_batch_via_ms_office", _fake_mso_batch)

    b1 = b"excel-version-1"
    b2 = b"excel-version-2"
    batch_out = vr.convert_batch_to_pdf_bytes([(b1, "a.xlsx"), (b2, "a.xlsx"), (b1, "copy.xlsx")])
    assert len(com_calls) == 1
    assert com_calls[0] == ("excel", 2)  # 2 unique SHAs in 1 single COM session!
    assert all(pdf == base_pdf and eng == "ms_office (excel)" and err is None for pdf, eng, err in batch_out)

    # Second call hits disk cache with 0 COM launches
    batch_cached = vr.convert_batch_to_pdf_bytes([(b1, "a.xlsx"), (b2, "a.xlsx")])
    assert len(com_calls) == 1
    assert all(pdf == base_pdf for pdf, _eng, _err in batch_cached)

    # 3. Background VisualPrewarmer caches changed PDFs automatically
    repo_dir = tmp_path / "prewarm-repo"
    repo = DocGitRepo(repo_dir)
    repo.init()
    (repo_dir / "spec.pdf").write_bytes(base_pdf)
    repo.stage()
    repo.commit("Initial PDF")
    (repo_dir / "spec.pdf").write_bytes(comp_pdf)

    st = repo.get_status()
    assert not vr.is_visual_diff_cached(base_pdf, comp_pdf, "spec.pdf", dpi=120)
    prewarmer = vr.VisualPrewarmer()
    try:
        prewarmer.schedule(repo, st["changes"])
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if vr.is_visual_diff_cached(base_pdf, comp_pdf, "spec.pdf", dpi=120):
                break
            time.sleep(0.1)
        assert vr.is_visual_diff_cached(base_pdf, comp_pdf, "spec.pdf", dpi=120)
    finally:
        prewarmer.stop()


def test_partial_stage_unstage_word_line_cell_and_docx(tmp_path: Path):
    import io
    import openpyxl

    repo_dir = tmp_path / "partial-stage-repo"
    repo = DocGitRepo(repo_dir)
    repo.init()

    # 1. Seed text file + Excel workbook
    txt_file = repo_dir / "notes.md"
    txt_file.write_text("Alpha beta gamma\nLine two original\nLine three original\n", encoding="utf-8")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["A1"] = "Item"
    ws["B1"] = "Cost"
    ws["A2"] = "Cloud"
    ws["B2"] = 100
    ws["A3"] = "Support"
    ws["B3"] = 50
    xlsx_file = repo_dir / "budget.xlsx"
    wb.save(xlsx_file)
    wb.close()

    repo.stage()
    repo.commit("Initial documents")

    # Modify two words on line 1 AND line 2 of notes.md
    txt_file.write_text("ALPHA beta GAMMA\nLine two updated\nLine three original\n", encoding="utf-8")

    # Modify two cells (B2 and B3) in budget.xlsx
    wb2 = openpyxl.load_workbook(xlsx_file)
    wb2["Budget"]["B2"] = 250
    wb2["Budget"]["B3"] = 99
    wb2.save(xlsx_file)
    wb2.close()

    app = create_app(repo_path=repo_dir, registry_file=tmp_path / "projects.json")
    client = TestClient(app)

    # --- A. Word-level partial stage & unstage on notes.md ---
    diff_res = client.get("/api/diff", params={"path": "notes.md", "base": "HEAD", "compare": "WORKING"}).json()
    row0 = diff_res["side_by_side"][0]
    add_spans = [sp for sp in row0["right_spans"] if sp["kind"] == "add" and "op_index" in sp]
    assert len(add_spans) == 2  # "ALPHA" and "GAMMA"
    first_word_op = add_spans[0]["op_index"]

    stg_word = client.post(
        "/api/stage-change",
        json={
            "path": "notes.md",
            "target": {"kind": "text_word", "left_line": 1, "right_line": 1, "op_index": first_word_op},
        },
    )
    assert stg_word.status_code == 200
    notes_ch = next(c for c in stg_word.json()["repo"]["changes"] if c["path"] == "notes.md")
    assert notes_ch["staged"] is True
    assert notes_ch["unstaged"] is True
    assert notes_ch["staged_status"] == "modified"
    assert notes_ch["unstaged_status"] == "modified"

    # Index now has ONLY "ALPHA" staged, while "GAMMA" and line 2 remain unstaged!
    staged_text = repo.read_file_at_ref("notes.md", "STAGED").decode("utf-8")
    assert staged_text.splitlines()[0] == "ALPHA beta gamma"
    assert staged_text.splitlines()[1] == "Line two original"

    # Unstage just that word from STAGED -> STAGED matches HEAD again!
    staged_diff = client.get("/api/diff", params={"path": "notes.md", "base": "HEAD", "compare": "STAGED"}).json()
    staged_op = next(sp["op_index"] for sp in staged_diff["side_by_side"][0]["right_spans"] if sp["kind"] == "add")
    unstg_word = client.post(
        "/api/unstage-change",
        json={
            "path": "notes.md",
            "target": {"kind": "text_word", "left_line": 1, "right_line": 1, "op_index": staged_op},
        },
    )
    assert unstg_word.status_code == 200
    notes_ch2 = next(c for c in unstg_word.json()["repo"]["changes"] if c["path"] == "notes.md")
    assert notes_ch2["staged"] is False
    assert notes_ch2["unstaged"] is True

    # --- B. Line-level partial stage on an untracked file ---
    untracked = repo_dir / "draft.txt"
    untracked.write_text("First line\nSecond line\n", encoding="utf-8")
    u_diff = client.get("/api/diff", params={"path": "draft.txt", "base": "EMPTY", "compare": "WORKING"}).json()
    line1_target = u_diff["side_by_side"][0]["revert_target"]
    stg_line = client.post("/api/stage-change", json={"path": "draft.txt", "target": line1_target})
    assert stg_line.status_code == 200
    draft_ch = next(c for c in stg_line.json()["repo"]["changes"] if c["path"] == "draft.txt")
    assert draft_ch["staged"] is True
    assert draft_ch["unstaged"] is True
    assert draft_ch["staged_status"] == "added"
    assert repo.read_file_at_ref("draft.txt", "STAGED").decode("utf-8").strip() == "First line"

    # --- C. Excel cell-level partial stage + commit staged only ---
    stg_cell = client.post(
        "/api/stage-change",
        json={"path": "budget.xlsx", "target": {"kind": "sheet_cell", "sheet": "Budget", "row": 2, "col": "B"}},
    )
    assert stg_cell.status_code == 200
    xlsx_ch = next(c for c in stg_cell.json()["repo"]["changes"] if c["path"] == "budget.xlsx")
    assert xlsx_ch["staged"] is True
    assert xlsx_ch["unstaged"] is True

    # Verify STAGED workbook has B2=250 (staged) and B3=50 (still base!)
    staged_wb = openpyxl.load_workbook(io.BytesIO(repo.read_file_at_ref("budget.xlsx", "STAGED")))
    assert staged_wb["Budget"]["B2"].value == 250
    assert staged_wb["Budget"]["B3"].value == 50
    staged_wb.close()

    # Commit ONLY staged changes (stage_all=False)
    commit_res = client.post("/api/commit", json={"message": "Stage only B2 and line 1", "stage_all": False})
    assert commit_res.status_code == 200

    # After commit: HEAD has B2=250, B3=50, while WORKING still has B3=99 as unstaged!
    head_wb = openpyxl.load_workbook(io.BytesIO(repo.read_file_at_ref("budget.xlsx", "HEAD")))
    assert head_wb["Budget"]["B2"].value == 250
    assert head_wb["Budget"]["B3"].value == 50
    head_wb.close()

    remaining_xlsx = next(c for c in commit_res.json()["repo"]["changes"] if c["path"] == "budget.xlsx")
    assert remaining_xlsx["staged"] is False
    assert remaining_xlsx["unstaged"] is True


def test_docx_word_level_stage_does_not_stage_other_edits_in_same_paragraph(tmp_path: Path):
    import io
    from docx import Document
    from docgit.visual_targets import VisualTargetResolver

    def _make_plan_docx(goal_text: str) -> bytes:
        doc = Document()
        doc.add_heading("Q4 Product Launch Plan", level=1)
        p = doc.add_paragraph()
        r1 = p.add_run("Primary goal: ")
        r1.bold = True
        p.add_run(goal_text)
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()

    base_docx = _make_plan_docx("onboard 75 enterprise pilot teams in the first 60 days.")
    work_docx = _make_plan_docx("onboard $8 enterprise pilot teams in the first 90 days.")

    # 1. VisualTargetResolver narrows a visual box around "$8" to ONLY that docx_word opcode!
    resolver = VisualTargetResolver(base_docx, work_docx, "Q4_Launch_Plan.docx")
    para_cand = next(c for c in resolver._docx_text_cands if "enterprise pilot teams" in c["new_text"])
    narrowed = resolver._narrow_docx_candidate_to_word(para_cand, "onboard 75", "onboard $8")
    assert narrowed["revert_target"]["kind"] == "docx_word"
    assert len(narrowed["revert_target"]["op_indices"]) == 1
    assert "$8" in narrowed["label"]
    assert "90" not in narrowed["label"]

    # 2. Staging that visual region via /api/stage-change stages ONLY "$8", leaving "90" unstaged!
    repo_dir = tmp_path / "docx-word-repo"
    repo = DocGitRepo(repo_dir)
    repo.init()
    plan_path = repo_dir / "Q4_Launch_Plan.docx"
    plan_path.write_bytes(base_docx)
    repo.stage()
    repo.commit("Base launch plan")
    plan_path.write_bytes(work_docx)

    app = create_app(repo_path=repo_dir, registry_file=tmp_path / "projects.json")
    client = TestClient(app)

    stg_res = client.post(
        "/api/stage-change",
        json={"path": "Q4_Launch_Plan.docx", "target": narrowed["revert_target"]},
    )
    assert stg_res.status_code == 200
    ch = next(c for c in stg_res.json()["repo"]["changes"] if c["path"] == "Q4_Launch_Plan.docx")
    assert ch["staged"] is True
    assert ch["unstaged"] is True

    # Verify STAGED docx has "$8" AND still has "60 days" (NOT "90 days") AND preserves bold run!
    staged_doc = Document(io.BytesIO(repo.read_file_at_ref("Q4_Launch_Plan.docx", "STAGED")))
    staged_para = staged_doc.paragraphs[1]
    assert staged_para.text == "Primary goal: onboard $8 enterprise pilot teams in the first 60 days."
    assert staged_para.runs[0].bold is True

    # Verify WORKING docx still untouched
    work_doc = Document(io.BytesIO(plan_path.read_bytes()))
    assert work_doc.paragraphs[1].text == "Primary goal: onboard $8 enterprise pilot teams in the first 90 days."

    # 3. Unstaging "$8" from STAGED restores STAGED back to HEAD byte-for-byte (NO phantom staged entry!)
    unstg_res = client.post(
        "/api/unstage-change",
        json={"path": "Q4_Launch_Plan.docx", "target": narrowed["revert_target"]},
    )
    assert unstg_res.status_code == 200
    assert unstg_res.headers.get("cache-control", "").startswith("no-store")
    ch_after_unstg = next(c for c in unstg_res.json()["repo"]["changes"] if c["path"] == "Q4_Launch_Plan.docx")
    assert ch_after_unstg["staged"] is False
    assert ch_after_unstg["unstaged"] is True
    staged_doc2 = Document(io.BytesIO(repo.read_file_at_ref("Q4_Launch_Plan.docx", "STAGED")))
    assert staged_doc2.paragraphs[1].text == "Primary goal: onboard 75 enterprise pilot teams in the first 60 days."

    # 4. Staging BOTH edits leaves zero phantom unstaged entry!
    stg_all_res = client.post(
        "/api/stage-change",
        json={"path": "Q4_Launch_Plan.docx", "target": para_cand["revert_target"]},
    )
    assert stg_all_res.status_code == 200
    ch_after_stg_all = next(c for c in stg_all_res.json()["repo"]["changes"] if c["path"] == "Q4_Launch_Plan.docx")
    assert ch_after_stg_all["staged"] is True
    assert ch_after_stg_all["unstaged"] is False


def test_visual_layout_shift_aware_table_diff():
    """Expanding a table row vertically must NOT flag all shifted unchanged rows below it."""
    import pymupdf

    from docgit.visual_renderer import compute_visual_diff

    def _build_table_pdf(
        row_heights: list[float],
        rows_text: list[list[str]],
        cell_fills: dict[tuple[int, int], tuple[float, float, float]] | None = None,
    ) -> bytes:
        doc = pymupdf.open()
        page = doc.new_page(width=620, height=700)
        col_xs = [40.0, 120.0, 260.0, 360.0, 580.0]
        y = 50.0
        for r_idx, (rh, cells) in enumerate(zip(row_heights, rows_text)):
            y_next = y + rh
            for c_idx, txt in enumerate(cells):
                rect = pymupdf.Rect(col_xs[c_idx], y, col_xs[c_idx + 1], y_next)
                fill = (cell_fills or {}).get((r_idx, c_idx))
                page.draw_rect(rect, color=(0, 0, 0), fill=fill, width=0.8)
                if txt:
                    page.insert_textbox(
                        pymupdf.Rect(rect.x0 + 4, rect.y0 + 3, rect.x1 - 4, rect.y1 - 2),
                        txt,
                        fontsize=9,
                    )
            y = y_next
        out = doc.tobytes()
        doc.close()
        return out

    base_rows = [
        ["ID", "Item", "Status", "Notes"],
        ["PLD-001", "Alpha", "DONE", "Initial"],
        ["PLD-002", "Beta", "DOING", ""],
        ["PLD-003", "Gamma", "DONE", "Unchanged note"],
        ["PLD-004", "Delta", "TO DO", "Unchanged note 4"],
        ["PLD-005", "Epsilon", "DONE", "Unchanged note 5"],
        ["PLD-006", "Zeta", "DOING", "Old note 6"],
        ["PLD-007", "Eta", "TO DO", "Unchanged note 7"],
    ]
    comp_rows = [list(r) for r in base_rows]
    # Expand Row 2 (PLD-002) with multi-line Notes, shifting Rows 3..7 down by +50pt,
    # and edit ONLY Row 6 (PLD-006) Notes!
    comp_rows[2][3] = "Line 1 added update\nLine 2 extra details\nLine 3 more details"
    comp_rows[6][3] = "Updated note 6"

    base_heights = [24.0] * len(base_rows)
    comp_heights = [24.0, 24.0, 74.0, 24.0, 24.0, 24.0, 24.0, 24.0]

    base_fills = {(1, 2): (0.7, 0.9, 0.7), (2, 2): (1.0, 0.9, 0.6)}
    comp_fills = {(1, 2): (0.7, 0.9, 0.7), (2, 2): (1.0, 0.9, 0.6)}

    p_base = _build_table_pdf(base_heights, base_rows, base_fills)
    p_comp = _build_table_pdf(comp_heights, comp_rows, comp_fills)

    vis = compute_visual_diff(p_base, p_comp, "Action_List.pdf", "HEAD", "WORKING", dpi=96)
    assert vis["available"] is True
    assert vis["changed_pages"] == 1
    page = vis["pages"][0]
    assert page["status"] == "modified"
    # Exactly 2 changed cells (Row 2 Notes + Row 6 Notes), NOT the entire shifted table!
    assert page["region_count"] == 2
    assert page["changed_percent"] < 10.0

    r_top, r_bot = page["regions"][0], page["regions"][1]
    assert r_top["side"] == "both"
    assert r_bot["side"] == "both"
    # Vertical alignment spacer inserted below expanded Row 2 aligns Row 6 horizontally side-by-side!
    assert page["spacer_count"] >= 1
    assert abs(r_bot["y_pct"] - r_bot["base_y_pct"]) < 0.5
    # Neither region should span the full table width (only the Notes column!)
    assert r_top["w_pct"] < 40.0
    assert r_bot["w_pct"] < 40.0

    # Also verify fill-color-only change on a shifted cell is still detected!
    comp_fills_color = {(1, 2): (0.7, 0.9, 0.7), (2, 2): (1.0, 0.9, 0.6), (4, 2): (0.9, 0.6, 0.6)}
    p_comp_color = _build_table_pdf(comp_heights, comp_rows, comp_fills_color)
    vis_color = compute_visual_diff(p_base, p_comp_color, "Action_List.pdf", "HEAD", "WORKING", dpi=96)
    assert vis_color["pages"][0]["region_count"] == 3


def test_standalone_quick_compare_without_git(tmp_path: Path):
    """Quick Compare compares two uploaded documents completely outside Git version control."""
    # 1. Works even in an empty folder with NO .git repository!
    empty_dir = tmp_path / "not-a-git-repo"
    empty_dir.mkdir()
    app = create_app(repo_path=empty_dir, registry_file=tmp_path / "projects.json")
    client = TestClient(app)

    # Compare Excel v1 vs v2
    r = client.post(
        "/api/compare/session",
        files={
            "base_file": ("Budget_v1.xlsx", _make_xlsx_v1(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            "compare_file": ("Budget_v2.xlsx", _make_xlsx_v2(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        },
    )
    assert r.status_code == 200
    data = r.json()
    sid = data["session_id"]
    assert data["base_name"] == "Budget_v1.xlsx"
    assert data["compare_name"] == "Budget_v2.xlsx"
    assert data["diff"]["is_identical"] is False
    assert data["diff"]["can_partial_revert"] is False
    assert data["diff"]["sheet_diffs"] is not None

    # Swapped diff works without re-uploading
    r_swap = client.get(f"/api/compare/diff/{sid}", params={"swapped": "true"})
    assert r_swap.status_code == 200
    assert r_swap.json()["base_label"] == "Budget_v2.xlsx"
    assert r_swap.json()["compare_label"] == "Budget_v1.xlsx"

    # Delete session cleans up memory
    r_del = client.delete(f"/api/compare/session/{sid}")
    assert r_del.status_code == 200 and r_del.json()["deleted"] is True
    assert client.get(f"/api/compare/diff/{sid}").status_code == 404

    # Compare Word v1 vs v2 (rich HTML diff)
    r_docx = client.post(
        "/api/compare/session",
        files={
            "base_file": ("Plan_v1.docx", _make_docx_v1(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            "compare_file": ("Plan_v2.docx", _make_docx_v2(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        },
    )
    assert r_docx.status_code == 200
    docx_sid = r_docx.json()["session_id"]
    r_rich = client.get(f"/api/compare/rich-diff/{docx_sid}")
    assert r_rich.status_code == 200
    assert r_rich.json()["available"] is True

    # Compare PDF v1 vs v2 (visual diff, strictly read-only)
    r_pdf = client.post(
        "/api/compare/session",
        files={
            "base_file": ("SLA_v1.pdf", _make_pdf_v1(), "application/pdf"),
            "compare_file": ("SLA_v2.pdf", _make_pdf_v2(), "application/pdf"),
        },
    )
    assert r_pdf.status_code == 200
    pdf_sid = r_pdf.json()["session_id"]
    r_vis = client.get(f"/api/compare/visual/{pdf_sid}", params={"dpi": 96})
    assert r_vis.status_code == 200
    vis = r_vis.json()
    assert vis["available"] is True
    assert vis["can_visual_discard"] is False
    assert vis["changed_pages"] == 2

    # CRITICAL: Zero files were written into the workspace folder!
    assert list(empty_dir.iterdir()) == []


def test_visual_diff_ignores_subpixel_kerning_jitter_but_keeps_pastel_fill():
    """Subpixel (<0.2px) justified-text kerning jitter must not create false diff boxes."""
    import pymupdf

    from docgit.visual_renderer import compute_visual_diff

    def _make_pdf_with_x_offset(x_offset: float, bg_fill: tuple[float, float, float] | None = None) -> bytes:
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        if bg_fill is not None:
            page.draw_rect(pymupdf.Rect(70, 200, 220, 230), fill=bg_fill, color=None)
        page.insert_text(
            pymupdf.Point(72.0 + x_offset, 120.0),
            "Esenyurt, Istanbul, registered with the Turkish tax code 1540022148",
            fontname="tiro",
            fontsize=11,
        )
        out = doc.tobytes()
        doc.close()
        return out

    p_base = _make_pdf_with_x_offset(0.0)
    p_jitter = _make_pdf_with_x_offset(0.11)  # 0.11pt Word justified-text kerning drift
    vis_jitter = compute_visual_diff(p_base, p_jitter, "Agreement.pdf", "v1", "v2", dpi=120)
    assert vis_jitter["pages"][0]["status"] == "equal"
    assert vis_jitter["pages"][0]["region_count"] == 0

    # Subtle pastel fill change (white -> light yellow, diff ~45) MUST still be detected!
    p_pastel = _make_pdf_with_x_offset(0.0, bg_fill=(1.0, 0.96, 0.80))
    vis_pastel = compute_visual_diff(p_base, p_pastel, "Agreement.pdf", "v1", "v2", dpi=120)
    assert vis_pastel["pages"][0]["status"] == "modified"
    assert vis_pastel["pages"][0]["region_count"] >= 1


def test_visual_diff_vertical_alignment_spacers(tmp_path: Path, monkeypatch):
    """Extra lines inserted in one document insert a non-white alignment spacer on the shorter side
    so matching lines below align horizontally side-by-side."""
    import pymupdf
    from PIL import Image, ImageChops

    import docgit.visual_renderer as vr

    monkeypatch.setattr(vr, "RENDER_CACHE_ROOT", tmp_path / "spacer-cache")

    def _make_lines_pdf(lines: list[str]) -> bytes:
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=400)
        y = 50.0
        for line in lines:
            page.insert_text(pymupdf.Point(60.0, y), line, fontname="helv", fontsize=11)
            y += 22.0
        # Add a consistent bottom footer line
        page.insert_text(pymupdf.Point(60.0, 360.0), "Footer Page 1 of 1", fontname="helv", fontsize=10)
        out = doc.tobytes()
        doc.close()
        return out

    base_lines = [
        "Clause 1.01 The parties agree to maintain confidentiality.",
        "Clause 1.02 All deliveries shall follow the agreed schedule.",
        "Clause 1.03 Payment is due within thirty days of invoice.",
        "Clause 1.04 Governing law shall be mutually agreed in writing.",
        "Clause 1.05 Any notices shall be sent to the registered address.",
    ]
    comp_lines = [
        "Clause 1.01 The parties agree to maintain confidentiality.",
        "Clause 1.01a Additional inserted line one for extended compliance scope.",
        "Clause 1.01b Additional inserted line two describing audit requirements.",
        "Clause 1.01c Additional inserted line three covering export regulations.",
        "Clause 1.02 All deliveries shall follow the agreed schedule.",
        "Clause 1.03 Payment is due within thirty days of invoice.",
        "Clause 1.04 Governing law shall be mutually agreed in writing.",
        "Clause 1.05 Any notices shall be sent to the registered address.",
    ]

    p_base = _make_lines_pdf(base_lines)
    p_comp = _make_lines_pdf(comp_lines)

    vis = vr.compute_visual_diff(p_base, p_comp, "Contract.pdf", "v1", "v2", dpi=120)
    assert vis["available"] is True
    page = vis["pages"][0]
    assert page["status"] == "modified"
    assert page["spacer_count"] >= 1

    # Load aligned clean Base & Compare images
    b_img = Image.open(vr.get_cached_visual_image(vis["cache_key"], "p1_base.png"))
    c_img = Image.open(vr.get_cached_visual_image(vis["cache_key"], "p1_compare.png"))
    assert b_img.size == c_img.size

    # Verify non-white cool-slate spacer pixels exist on Base in the gap region opposite added lines
    spacer_band = b_img.crop((100, 95, 500, 195))
    raw_rgb = spacer_band.tobytes()
    slate_pixels = sum(
        1 for i in range(0, len(raw_rgb), 3)
        if raw_rgb[i + 2] > raw_rgb[i] + 5 and raw_rgb[i] < 245 and raw_rgb[i + 1] < 248
    )
    assert slate_pixels > 500

    # Verify matching lines below the insertion ("Clause 1.02" .. "Clause 1.05") align horizontally!
    # At 120 DPI (zoom = 120/72), Clause 1.02..1.05 on Compare sit around y = 215..365px.
    lower_b = b_img.crop((60, 215, b_img.width - 60, 360))
    lower_c = c_img.crop((60, 215, c_img.width - 60, 360))
    diff_lower = ImageChops.difference(lower_b, lower_c).convert("L")
    changed_px = sum(1 for p in diff_lower.tobytes() if p > 20)
    assert changed_px == 0

    b_img.close()
    c_img.close()

    # Reverse direction (deleted lines on Compare -> spacer on Compare)
    vis_rev = vr.compute_visual_diff(p_comp, p_base, "Contract.pdf", "v2", "v1", dpi=120)
    assert vis_rev["pages"][0]["spacer_count"] >= 1
    c_rev = Image.open(vr.get_cached_visual_image(vis_rev["cache_key"], "p1_compare.png"))
    rev_band = c_rev.crop((100, 95, 500, 195))
    rev_rgb = rev_band.tobytes()
    rev_slate = sum(
        1 for i in range(0, len(rev_rgb), 3)
        if rev_rgb[i + 2] > rev_rgb[i] + 5 and rev_rgb[i] < 245 and rev_rgb[i + 1] < 248
    )
    assert rev_slate > 500
    c_rev.close()













