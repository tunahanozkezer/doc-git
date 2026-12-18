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




