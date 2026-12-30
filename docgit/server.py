"""FastAPI backend server for DocGit Web App."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import platform
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from docgit import __version__
from docgit.diff_engine import diff_extracted_documents, diff_raw_bytes
from docgit.extractors import SUPPORTED_EXTENSIONS, extract_document
from docgit.git_engine import DocGitRepo, GitError, is_temp_lock_file
from docgit.partial_revert import (
    PartialRevertError,
    documents_semantically_equal,
    revert_document_change,
    stage_document_change,
    unstage_document_change,
)
from docgit.projects import ProjectRegistry
from docgit.rich_html import compute_rich_html_diff
from docgit.visual_renderer import (
    VisualPrewarmer,
    compute_visual_diff,
    detect_visual_engines,
    get_cached_visual_image,
    trim_render_memory,
)


def _resolve_static_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "docgit" / "static"
        if candidate.exists():
            return candidate
    return Path(__file__).parent / "static"


STATIC_DIR = _resolve_static_dir()


def _has_native_folder_picker() -> bool:
    system = platform.system()
    if system in ("Windows", "Darwin"):
        return True
    if system == "Linux":
        return bool(shutil.which("zenity") or shutil.which("kdialog"))
    return False


def _pick_folder_native(initial_dir: str | None = None) -> str | None:
    """Open a lightweight native OS folder picker without loading tkinter."""
    system = platform.system()
    resolved_init: Path | None = None
    if initial_dir:
        p = Path(initial_dir).expanduser()
        if p.exists() and p.is_dir():
            resolved_init = p.resolve()

    if system == "Windows":
        init_escaped = str(resolved_init).replace("'", "''") if resolved_init else ""
        script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$dlg.Description = 'Select a DocGit project folder'; "
            "$dlg.ShowNewFolderButton = $true; "
            + (f"$dlg.SelectedPath = '{init_escaped}'; " if init_escaped else "")
            + "$top = New-Object System.Windows.Forms.Form; "
            "$top.TopMost = $true; $top.StartPosition = 'CenterScreen'; "
            "if ($dlg.ShowDialog($top) -eq [System.Windows.Forms.DialogResult]::OK) { "
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Write-Output $dlg.SelectedPath }"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            return None
        chosen = proc.stdout.decode("utf-8", errors="replace").strip()
        return chosen or None

    if system == "Darwin":
        if resolved_init:
            escaped = str(resolved_init).replace("\\", "\\\\").replace('"', '\\"')
            osa = f'POSIX path of (choose folder with prompt "Select a DocGit project folder" default location (POSIX file "{escaped}"))'
        else:
            osa = 'POSIX path of (choose folder with prompt "Select a DocGit project folder")'
        proc = subprocess.run(["osascript", "-e", osa], capture_output=True, timeout=180)
        if proc.returncode != 0:
            return None
        chosen = proc.stdout.decode("utf-8", errors="replace").strip().rstrip("/")
        return chosen or None

    if system == "Linux":
        zenity = shutil.which("zenity")
        if zenity:
            cmd = [zenity, "--file-selection", "--directory", "--title=Select a DocGit project folder"]
            if resolved_init:
                cmd.append(f"--filename={resolved_init}/")
            proc = subprocess.run(cmd, capture_output=True, timeout=180)
            if proc.returncode != 0:
                return None
            chosen = proc.stdout.decode("utf-8", errors="replace").strip()
            return chosen or None
        kdialog = shutil.which("kdialog")
        if kdialog:
            cmd = [kdialog, "--getexistingdirectory", str(resolved_init or Path.home()), "--title", "Select a DocGit project folder"]
            proc = subprocess.run(cmd, capture_output=True, timeout=180)
            if proc.returncode != 0:
                return None
            chosen = proc.stdout.decode("utf-8", errors="replace").strip()
            return chosen or None

    return None


class RepoPathRequest(BaseModel):
    path: str
    name: str | None = None
    init_if_needed: bool = False


class SwitchProjectRequest(BaseModel):
    id: str | None = None
    path: str | None = None


class CloneRequest(BaseModel):
    url: str
    target_path: str


class DemoRequest(BaseModel):
    target_dir: str | None = None
    overwrite: bool = False


class PathsRequest(BaseModel):
    paths: list[str] | None = None


class CommitRequest(BaseModel):
    message: str = ""
    stage_all: bool = False
    amend: bool = False


class RestoreRequest(BaseModel):
    path: str
    ref: str = "HEAD"


class RevertChangeRequest(BaseModel):
    path: str
    base: str = "HEAD"
    target: dict[str, Any]


class StageChangeRequest(BaseModel):
    path: str
    target: dict[str, Any]


class DiscardRequest(BaseModel):
    path: str


class BranchRequest(BaseModel):
    name: str
    checkout: bool = True


class CheckoutRequest(BaseModel):
    name: str


class CheckoutRefRequest(BaseModel):
    target: str


class RemoteRequest(BaseModel):
    name: str = "origin"
    url: str


class LocalBareRemoteRequest(BaseModel):
    name: str = "origin"
    path: str | None = None


class SyncRequest(BaseModel):
    remote: str = "origin"
    branch: str | None = None
    force: bool = False
    force_with_lease: bool = False


class DocumentGroup(BaseModel):
    id: str
    name: str
    description: str = ""
    files: list[str] = Field(default_factory=list)


class GroupsRequest(BaseModel):
    groups: list[DocumentGroup]


class PickFolderRequest(BaseModel):
    initial_dir: str | None = None


class RepoState:
    def __init__(
        self,
        initial_path: Path,
        registry_file: Path | None = None,
        enable_visual_prewarm: bool = False,
    ):
        self.repo = DocGitRepo(initial_path)
        self.registry = ProjectRegistry(registry_file=registry_file)
        if self.repo.is_git_repo:
            self.registry.register(self.repo.root)
        self.active_sse_clients = 0
        self.last_client_ts = time.monotonic()
        self.prewarmer: VisualPrewarmer | None = VisualPrewarmer() if enable_visual_prewarm else None
        self.compare_lock = threading.Lock()
        self.compare_sessions: dict[str, dict[str, Any]] = {}


def create_app(
    repo_path: str | Path | None = None,
    registry_file: str | Path | None = None,
    on_shutdown_requested: Callable[[], None] | None = None,
    enable_visual_prewarm: bool = False,
) -> FastAPI:
    initial_path = Path(repo_path).resolve() if repo_path else Path.cwd().resolve()
    reg_path = Path(registry_file).resolve() if registry_file else None
    state = RepoState(
        initial_path,
        registry_file=reg_path,
        enable_visual_prewarm=enable_visual_prewarm,
    )

    app = FastAPI(title="DocGit API", version=__version__)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def disable_api_http_cache(request: Request, call_next: Callable[..., Any]) -> Response:
        response = await call_next(request)
        p = request.url.path
        if p.startswith("/api/") and not p.startswith("/api/visual/image/") and p != "/api/events":
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    def require_git_repo() -> DocGitRepo:
        if not state.repo.is_git_repo:
            raise HTTPException(status_code=400, detail="Current folder is not a DocGit repository. Initialize or open a repository first.")
        return state.repo

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        state.last_client_ts = time.monotonic()
        return {
            "status": "ok",
            "version": __version__,
            "repo_path": str(state.repo.root),
            "is_git_repo": state.repo.is_git_repo,
            "supported_extensions": sorted(SUPPORTED_EXTENSIONS.keys()),
            "visual_engines": detect_visual_engines(),
            "desktop_mode": on_shutdown_requested is not None,
            "native_folder_picker": _has_native_folder_picker(),
        }

    @app.post("/api/system/pick-folder")
    def pick_folder(req: PickFolderRequest | None = None) -> dict[str, Any]:
        if not _has_native_folder_picker():
            raise HTTPException(status_code=400, detail="Native folder picker is not available on this system.")
        chosen = _pick_folder_native(req.initial_dir if req else str(state.repo.root))
        return {"path": chosen, "cancelled": chosen is None}

    @app.post("/api/app/shutdown")
    def request_app_shutdown() -> dict[str, Any]:
        if state.prewarmer is not None:
            state.prewarmer.stop()
        if on_shutdown_requested is not None:
            on_shutdown_requested()
        return {"ok": True}

    app.state.docgit_state = state

    @app.get("/api/events")
    async def stream_fs_events(request: Request) -> StreamingResponse:
        """Server-Sent Events stream pushing immediate notifications when local documents change."""
        from watchfiles import awatch

        def _watch_filter(_change: Any, raw_path: str) -> bool:
            p = Path(raw_path)
            if is_temp_lock_file(p.name):
                return False
            parts = [part.lower() for part in p.parts]
            if ".git" in parts:
                # Ignore noisy git internals, but allow HEAD/refs updates so CLI commits refresh UI
                git_idx = parts.index(".git")
                sub = parts[git_idx + 1 :]
                if not sub:
                    return False
                if sub[0] in ("head", "refs", "packed-refs"):
                    return not p.name.lower().endswith(".lock")
                return False
            if p.name.lower().endswith((".crdownload", ".part", ".swp", ".swx")):
                return False
            return True

        async def event_generator():
            stop_event = asyncio.Event()
            watched_root = state.repo.root
            state.active_sse_clients += 1
            state.last_client_ts = time.monotonic()
            yield f"data: {json.dumps({'type': 'connected', 'repo_path': str(watched_root), 'ts': time.time()})}\n\n"

            try:
                async for changes in awatch(
                    watched_root,
                    watch_filter=_watch_filter,
                    debounce=600,
                    step=250,
                    rust_timeout=15000,
                    yield_on_timeout=True,
                    stop_event=stop_event,
                ):
                    state.last_client_ts = time.monotonic()
                    if await request.is_disconnected():
                        break
                    if state.repo.root != watched_root:
                        # Project switched — tell client to reconnect to new project stream
                        yield f"data: {json.dumps({'type': 'project_switched', 'repo_path': str(state.repo.root), 'ts': time.time()})}\n\n"
                        break
                    if not changes:
                        yield ": keepalive\n\n"
                        continue
                    rel_paths: list[str] = []
                    for _chg, abs_p in changes:
                        try:
                            rel = Path(abs_p).resolve().relative_to(watched_root).as_posix()
                            if not is_temp_lock_file(rel):
                                rel_paths.append(rel)
                        except ValueError:
                            continue
                    if rel_paths:
                        payload = {
                            "type": "fs_change",
                            "paths": sorted(set(rel_paths)),
                            "ts": time.time(),
                        }
                        yield f"data: {json.dumps(payload)}\n\n"
            except asyncio.CancelledError:
                pass
            finally:
                state.active_sse_clients = max(0, state.active_sse_clients - 1)
                state.last_client_ts = time.monotonic()

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/repo")
    def get_repo_status() -> dict[str, Any]:
        status = state.repo.get_status()
        incoming = {"remote_ref": None, "commits": [], "files": []}
        if status.get("is_git_repo") and status.get("remotes"):
            default_remote = status["remotes"][0]["name"]
            incoming = state.repo.get_incoming_changes(default_remote)
        status["incoming"] = incoming
        if state.prewarmer is not None and status.get("is_git_repo"):
            state.prewarmer.schedule(state.repo, status.get("changes") or [])
        return status

    @app.post("/api/repo/open")
    def open_repo(req: RepoPathRequest) -> dict[str, Any]:
        target = Path(req.path).expanduser().resolve()
        if not target.exists():
            if req.init_if_needed:
                target.mkdir(parents=True, exist_ok=True)
            else:
                raise HTTPException(status_code=404, detail=f"Directory not found: {target}")
        if not target.is_dir():
            raise HTTPException(status_code=400, detail=f"Not a directory: {target}")
        candidate = DocGitRepo(target)
        if not candidate.is_git_repo and req.init_if_needed:
            candidate.init()
        state.repo = candidate
        if candidate.is_git_repo:
            state.registry.register(candidate.root, name=req.name)
        return get_repo_status()

    @app.post("/api/repo/init")
    def init_repo(req: RepoPathRequest | None = None) -> dict[str, Any]:
        target = Path(req.path).expanduser().resolve() if req and req.path else state.repo.root
        repo = DocGitRepo(target)
        try:
            repo.init()
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        state.repo = repo
        state.registry.register(repo.root, name=req.name if req else None)
        return get_repo_status()

    @app.post("/api/repo/clone")
    def clone_repo(req: CloneRequest) -> dict[str, Any]:
        target = Path(req.target_path).expanduser().resolve()
        repo = DocGitRepo(target)
        try:
            info = repo.clone_from(req.url)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        state.repo = repo
        state.registry.register(repo.root)
        return {"clone": info, "repo": get_repo_status()}

    @app.post("/api/repo/demo")
    def setup_demo(req: DemoRequest | None = None) -> dict[str, Any]:
        # Lazy import so reportlab is only loaded when explicitly creating a demo workspace
        from docgit.demo import create_demo_workspace

        default_demo = (
            (Path.home() / "Documents" / "DocGit-Demo")
            if getattr(sys, "frozen", False)
            else (Path.cwd() / "demo-workspace")
        )
        target_dir = (
            Path(req.target_dir).expanduser().resolve()
            if req and req.target_dir
            else default_demo.resolve()
        )
        overwrite = req.overwrite if req else False
        try:
            info = create_demo_workspace(target_dir, overwrite=overwrite)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        state.repo = DocGitRepo(info["repo_path"])
        state.registry.register(state.repo.root)
        return {"demo": info, "repo": get_repo_status()}

    @app.get("/api/projects")
    def list_projects() -> dict[str, Any]:
        if state.repo.is_git_repo:
            state.registry.register(state.repo.root)
        return {
            "active_path": str(state.repo.root),
            "projects": state.registry.list_enriched(state.repo.root),
        }

    @app.post("/api/projects/switch")
    def switch_project(req: SwitchProjectRequest) -> dict[str, Any]:
        target_path: Path | None = None
        proj_name: str | None = None
        if req.id:
            entry = state.registry.get_by_id(req.id)
            if not entry:
                raise HTTPException(status_code=404, detail=f"Project '{req.id}' not found.")
            target_path = Path(entry["path"]).expanduser().resolve()
            proj_name = entry.get("name")
        elif req.path:
            target_path = Path(req.path).expanduser().resolve()
        else:
            raise HTTPException(status_code=400, detail="Provide either project 'id' or 'path'.")

        if not target_path.exists() or not target_path.is_dir():
            raise HTTPException(status_code=404, detail=f"Project folder does not exist: {target_path}")

        state.repo = DocGitRepo(target_path)
        state.registry.register(target_path, name=proj_name)
        return {
            "repo": get_repo_status(),
            "projects": state.registry.list_enriched(state.repo.root),
        }

    @app.delete("/api/projects/{project_id}")
    def remove_project(project_id: str) -> dict[str, Any]:
        state.registry.remove(project_id)
        return {
            "projects": state.registry.list_enriched(state.repo.root),
        }

    @app.get("/api/commits")
    def list_commits(
        file: str | None = Query(default=None),
        limit: int = Query(default=80, ge=1, le=300),
        all_branches: bool = Query(default=True),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        return {
            "commits": repo.get_log(file_path=file, limit=limit, all_branches=all_branches),
            "head_hash": repo.get_head_hash(),
            "is_detached": repo.is_detached_head(),
        }

    @app.post("/api/stage")
    def stage_files(req: PathsRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            repo.stage(req.paths)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return get_repo_status()

    @app.post("/api/unstage")
    def unstage_files(req: PathsRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            repo.unstage(req.paths)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return get_repo_status()

    @app.post("/api/commit")
    def create_commit(req: CommitRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            result = repo.commit(req.message, stage_all=req.stage_all, amend=req.amend)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"commit": result, "repo": get_repo_status()}

    @app.post("/api/discard")
    def discard_file(req: DiscardRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            repo.discard_changes(req.path)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return get_repo_status()

    @app.post("/api/restore")
    def restore_file(req: RestoreRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            info = repo.restore_file(req.path, req.ref)
        except (GitError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"restored": info, "repo": get_repo_status()}

    @app.post("/api/revert-change")
    def revert_change(req: RevertChangeRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            safe_path = repo._safe_rel_path(req.path)
            base_bytes = repo.read_file_at_ref(safe_path, req.base)
            working_bytes = repo.read_file_at_ref(safe_path, "WORKING")
            new_bytes, summary = revert_document_change(
                base_bytes=base_bytes,
                working_bytes=working_bytes,
                filename=safe_path,
                target=req.target,
            )
            if base_bytes is not None and documents_semantically_equal(base_bytes, new_bytes, safe_path):
                new_bytes = base_bytes
            target_file = repo.root / safe_path
            target_file.write_bytes(new_bytes)
        except (PartialRevertError, GitError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "reverted": {
                "path": safe_path,
                "base": req.base,
                "summary": summary,
                "size_bytes": len(new_bytes),
            },
            "repo": get_repo_status(),
        }

    @app.post("/api/stage-change")
    def stage_change(req: StageChangeRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            safe_path = repo._safe_rel_path(req.path)
            staged_bytes = repo.read_file_at_ref(safe_path, "STAGED")
            working_bytes = repo.read_file_at_ref(safe_path, "WORKING")
            new_index_bytes, summary = stage_document_change(
                staged_bytes=staged_bytes,
                working_bytes=working_bytes,
                filename=safe_path,
                target=req.target,
            )
            if working_bytes is not None and documents_semantically_equal(working_bytes, new_index_bytes, safe_path):
                new_index_bytes = working_bytes
            repo.stage_bytes(safe_path, new_index_bytes)
        except (PartialRevertError, GitError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "staged": {
                "path": safe_path,
                "summary": summary,
                "size_bytes": len(new_index_bytes),
            },
            "repo": get_repo_status(),
        }

    @app.post("/api/unstage-change")
    def unstage_change(req: StageChangeRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            safe_path = repo._safe_rel_path(req.path)
            head_bytes = repo.read_file_at_ref(safe_path, "HEAD")
            staged_bytes = repo.read_file_at_ref(safe_path, "STAGED")
            new_index_bytes, summary = unstage_document_change(
                head_bytes=head_bytes,
                staged_bytes=staged_bytes,
                filename=safe_path,
                target=req.target,
            )
            if head_bytes is None and new_index_bytes == b"":
                repo.remove_from_index(safe_path)
            elif head_bytes is not None and documents_semantically_equal(head_bytes, new_index_bytes, safe_path):
                new_index_bytes = head_bytes
                repo.stage_bytes(safe_path, head_bytes)
            else:
                repo.stage_bytes(safe_path, new_index_bytes)
        except (PartialRevertError, GitError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "unstaged": {
                "path": safe_path,
                "summary": summary,
                "size_bytes": len(new_index_bytes),
            },
            "repo": get_repo_status(),
        }

    @app.post("/api/upload")
    async def upload_documents(
        files: list[UploadFile] = File(...),
        subdir: str = Form(default=""),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        saved: list[dict[str, Any]] = []
        clean_sub = subdir.strip().strip("/\\")
        for uf in files:
            fname = Path(uf.filename or "document.bin").name
            rel_path = f"{clean_sub}/{fname}" if clean_sub else fname
            content = await uf.read()
            try:
                saved.append(repo.save_uploaded_file(rel_path, content))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"uploaded": saved, "repo": get_repo_status()}

    @app.get("/api/download")
    def download_document(
        path: str = Query(...),
        ref: str = Query(default="WORKING"),
    ) -> Response:
        repo = require_git_repo()
        try:
            data = repo.read_file_at_ref(path, ref)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if data is None:
            raise HTTPException(status_code=404, detail=f"{path} not found at {ref}")
        mime, _ = mimetypes.guess_type(path)
        safe_name = Path(path).name
        return Response(
            content=data,
            media_type=mime or "application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
        )

    @app.get("/api/diff")
    def get_diff(
        path: str = Query(...),
        base: str = Query(default="HEAD"),
        compare: str = Query(default="WORKING"),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            base_bytes = repo.read_file_at_ref(path, base)
            compare_bytes = repo.read_file_at_ref(path, compare)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if base_bytes is None and compare_bytes is None:
            raise HTTPException(status_code=404, detail=f"Document '{path}' was not found in '{base}' or '{compare}'.")

        return diff_raw_bytes(
            base_bytes=base_bytes,
            compare_bytes=compare_bytes,
            filename=path,
            base_label=base,
            compare_label=compare,
        )

    @app.get("/api/visual/engines")
    def get_visual_engines() -> dict[str, Any]:
        return detect_visual_engines()

    @app.get("/api/visual/diff")
    def get_visual_diff(
        path: str = Query(...),
        base: str = Query(default="HEAD"),
        compare: str = Query(default="WORKING"),
        dpi: int = Query(default=120, ge=72, le=220),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            base_bytes = repo.read_file_at_ref(path, base)
            compare_bytes = repo.read_file_at_ref(path, compare)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if base_bytes is None and compare_bytes is None:
            raise HTTPException(status_code=404, detail=f"Document '{path}' not found in '{base}' or '{compare}'.")

        try:
            return compute_visual_diff(
                base_bytes=base_bytes,
                compare_bytes=compare_bytes,
                filename=path,
                base_label=base,
                compare_label=compare,
                dpi=dpi,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Visual diff rendering failed: {exc}") from exc

    @app.get("/api/visual/image/{cache_key}/{image_name}")
    def get_visual_image(cache_key: str, image_name: str) -> Response:
        img_path = get_cached_visual_image(cache_key, image_name)
        if img_path is None:
            raise HTTPException(status_code=404, detail="Rendered page image not found.")
        return FileResponse(
            str(img_path),
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.get("/api/rich-diff")
    def get_rich_diff(
        path: str = Query(...),
        base: str = Query(default="HEAD"),
        compare: str = Query(default="WORKING"),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            base_bytes = repo.read_file_at_ref(path, base)
            compare_bytes = repo.read_file_at_ref(path, compare)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if base_bytes is None and compare_bytes is None:
            raise HTTPException(status_code=404, detail=f"Document '{path}' not found in '{base}' or '{compare}'.")

        try:
            return compute_rich_html_diff(
                base_bytes=base_bytes,
                compare_bytes=compare_bytes,
                filename=path,
            )
        finally:
            trim_render_memory()

    # ------------------------------------------------------------------
    # Standalone Ad-Hoc Document Compare (100% independent of Git repos)
    # ------------------------------------------------------------------

    _MAX_COMPARE_SESSIONS = 10

    def _get_compare_session(session_id: str) -> dict[str, Any]:
        with state.compare_lock:
            sess = state.compare_sessions.get(session_id)
            if sess is None:
                raise HTTPException(
                    status_code=404,
                    detail="Comparison session expired or not found. Please upload the two documents again.",
                )
            sess["last_used"] = time.monotonic()
            return sess

    def _session_pair(sess: dict[str, Any], swapped: bool) -> tuple[bytes, str, bytes, str]:
        if swapped:
            return (
                sess["compare_bytes"],
                sess["compare_name"],
                sess["base_bytes"],
                sess["base_name"],
            )
        return (
            sess["base_bytes"],
            sess["base_name"],
            sess["compare_bytes"],
            sess["compare_name"],
        )

    def _compute_session_diff(sess: dict[str, Any], swapped: bool) -> dict[str, Any]:
        b_bytes, b_name, c_bytes, c_name = _session_pair(sess, swapped)
        b_doc = extract_document(b_bytes, b_name)
        c_doc = extract_document(c_bytes, c_name)
        payload = diff_extracted_documents(
            base_doc=b_doc,
            compare_doc=c_doc,
            filename=c_name,
            base_label=b_name,
            compare_label=c_name,
        )
        # Standalone compare never mutates files or touches Git
        payload["can_partial_revert"] = False
        return payload

    @app.post("/api/compare/session")
    async def create_compare_session(
        base_file: UploadFile = File(...),
        compare_file: UploadFile = File(...),
    ) -> dict[str, Any]:
        b_name = Path(base_file.filename or "base_document").name
        c_name = Path(compare_file.filename or "compare_document").name
        b_bytes = await base_file.read()
        c_bytes = await compare_file.read()

        session_id = secrets.token_hex(12)
        sess = {
            "id": session_id,
            "base_name": b_name,
            "compare_name": c_name,
            "base_bytes": b_bytes,
            "compare_bytes": c_bytes,
            "base_size": len(b_bytes),
            "compare_size": len(c_bytes),
            "created_at": time.time(),
            "last_used": time.monotonic(),
        }
        with state.compare_lock:
            state.compare_sessions[session_id] = sess
            if len(state.compare_sessions) > _MAX_COMPARE_SESSIONS:
                oldest = sorted(
                    state.compare_sessions.items(),
                    key=lambda kv: kv[1].get("last_used", 0.0),
                )
                for old_id, _ in oldest[: len(state.compare_sessions) - _MAX_COMPARE_SESSIONS]:
                    state.compare_sessions.pop(old_id, None)

        diff_payload = _compute_session_diff(sess, swapped=False)
        return {
            "session_id": session_id,
            "base_name": b_name,
            "compare_name": c_name,
            "base_size": len(b_bytes),
            "compare_size": len(c_bytes),
            "diff": diff_payload,
        }

    @app.get("/api/compare/diff/{session_id}")
    def get_compare_session_diff(
        session_id: str,
        swapped: bool = Query(default=False),
    ) -> dict[str, Any]:
        sess = _get_compare_session(session_id)
        return _compute_session_diff(sess, swapped=swapped)

    @app.get("/api/compare/visual/{session_id}")
    def get_compare_session_visual(
        session_id: str,
        dpi: int = Query(default=120, ge=72, le=220),
        swapped: bool = Query(default=False),
    ) -> dict[str, Any]:
        sess = _get_compare_session(session_id)
        b_bytes, b_name, c_bytes, c_name = _session_pair(sess, swapped)
        try:
            payload = compute_visual_diff(
                base_bytes=b_bytes,
                compare_bytes=c_bytes,
                filename=c_name,
                base_filename=b_name,
                base_label=b_name,
                compare_label=c_name,
                dpi=dpi,
            )
            payload = dict(payload)
            payload["can_visual_discard"] = False
            return payload
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Visual diff rendering failed: {exc}") from exc

    @app.get("/api/compare/rich-diff/{session_id}")
    def get_compare_session_rich(
        session_id: str,
        swapped: bool = Query(default=False),
    ) -> dict[str, Any]:
        sess = _get_compare_session(session_id)
        b_bytes, b_name, c_bytes, c_name = _session_pair(sess, swapped)
        if not (b_name.lower().endswith(".docx") and c_name.lower().endswith(".docx")):
            return {"available": False, "blocks": []}
        try:
            return compute_rich_html_diff(
                base_bytes=b_bytes,
                compare_bytes=c_bytes,
                filename=c_name,
            )
        finally:
            trim_render_memory()

    @app.delete("/api/compare/session/{session_id}")
    def delete_compare_session(session_id: str) -> dict[str, Any]:
        with state.compare_lock:
            existed = state.compare_sessions.pop(session_id, None) is not None
        return {"deleted": existed}

    @app.get("/api/document")
    def inspect_document(
        path: str = Query(...),
        ref: str = Query(default="WORKING"),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            data = repo.read_file_at_ref(path, ref)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if data is None:
            raise HTTPException(status_code=404, detail=f"{path} not found at {ref}")
        doc = extract_document(data, path)
        return {
            "filename": doc.filename,
            "extension": doc.extension,
            "category": doc.category,
            "ref": ref,
            "metadata": doc.metadata,
            "lines": doc.lines,
            "sections": [s.to_dict() for s in doc.sections],
            "sheets": [s.to_dict() for s in doc.sheets] if doc.sheets is not None else None,
            "is_binary_only": doc.is_binary_only,
            "error": doc.error,
        }

    @app.post("/api/branches")
    def create_branch(req: BranchRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            info = repo.create_branch(req.name, checkout=req.checkout)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"branch": info, "repo": get_repo_status()}

    @app.post("/api/branches/checkout")
    def checkout_branch(req: CheckoutRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            info = repo.checkout_branch(req.name)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"branch": info, "repo": get_repo_status()}

    @app.post("/api/checkout")
    def checkout_commit_or_ref(req: CheckoutRefRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            info = repo.checkout_ref(req.target)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"checkout": info, "repo": get_repo_status()}

    @app.get("/api/remotes")
    def list_remotes() -> dict[str, Any]:
        repo = require_git_repo()
        remotes = repo.list_remotes()
        incoming = repo.get_incoming_changes(remotes[0]["name"]) if remotes else {"remote_ref": None, "commits": [], "files": []}
        return {"remotes": remotes, "incoming": incoming, "upstream": repo.get_upstream_info()}

    @app.post("/api/remotes")
    def add_remote(req: RemoteRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            remotes = repo.add_remote(req.name, req.url)
        except (GitError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"remotes": remotes, "repo": get_repo_status()}

    @app.delete("/api/remotes/{name}")
    def delete_remote(name: str) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            remotes = repo.remove_remote(name)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"remotes": remotes, "repo": get_repo_status()}

    @app.post("/api/remotes/local-bare")
    def create_local_bare_remote(req: LocalBareRemoteRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            info = repo.create_local_bare_remote(name=req.name, bare_path=req.path)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"remote": info, "repo": get_repo_status()}

    @app.post("/api/fetch")
    def fetch_remote(req: SyncRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            result = repo.fetch(remote=req.remote)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"result": result, "repo": get_repo_status()}

    @app.post("/api/pull")
    def pull_remote(req: SyncRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            result = repo.pull(remote=req.remote, branch=req.branch)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"result": result, "repo": get_repo_status()}

    @app.post("/api/push")
    def push_remote(req: SyncRequest) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            result = repo.push(
                remote=req.remote,
                branch=req.branch,
                force=req.force,
                force_with_lease=req.force_with_lease,
            )
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"result": result, "repo": get_repo_status()}

    @app.post("/api/groups")
    def save_groups(req: GroupsRequest) -> dict[str, Any]:
        repo = require_git_repo()
        saved = repo.save_groups([g.model_dump() for g in req.groups])
        return {"groups": saved, "repo": get_repo_status()}

    # Serve compiled React frontend if present
    if STATIC_DIR.exists() and (STATIC_DIR / "index.html").exists():
        assets_dir = STATIC_DIR / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str) -> Response:
            candidate = STATIC_DIR / full_path
            if full_path and candidate.exists() and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(
                str(STATIC_DIR / "index.html"),
                headers={
                    "Cache-Control": "no-store, no-cache, must-revalidate",
                    "Pragma": "no-cache",
                },
            )

    return app
