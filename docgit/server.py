"""FastAPI backend server for DocGit Web App."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from docgit import __version__
from docgit.demo import create_demo_workspace
from docgit.diff_engine import diff_raw_bytes
from docgit.extractors import SUPPORTED_EXTENSIONS, extract_document
from docgit.git_engine import DocGitRepo, GitError, is_temp_lock_file
from docgit.partial_revert import PartialRevertError, revert_document_change
from docgit.projects import ProjectRegistry
from docgit.rich_html import compute_rich_html_diff
from docgit.visual_renderer import (
    compute_visual_diff,
    detect_visual_engines,
    get_cached_visual_image,
)


STATIC_DIR = Path(__file__).parent / "static"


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


class DiscardRequest(BaseModel):
    path: str


class BranchRequest(BaseModel):
    name: str
    checkout: bool = True


class CheckoutRequest(BaseModel):
    name: str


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


class RepoState:
    def __init__(self, initial_path: Path, registry_file: Path | None = None):
        self.repo = DocGitRepo(initial_path)
        self.registry = ProjectRegistry(registry_file=registry_file)
        if self.repo.is_git_repo:
            self.registry.register(self.repo.root)


def create_app(repo_path: str | Path | None = None, registry_file: str | Path | None = None) -> FastAPI:
    initial_path = Path(repo_path).resolve() if repo_path else Path.cwd().resolve()
    reg_path = Path(registry_file).resolve() if registry_file else None
    state = RepoState(initial_path, registry_file=reg_path)

    app = FastAPI(title="DocGit API", version=__version__)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def require_git_repo() -> DocGitRepo:
        if not state.repo.is_git_repo:
            raise HTTPException(status_code=400, detail="Current folder is not a DocGit repository. Initialize or open a repository first.")
        return state.repo

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "repo_path": str(state.repo.root),
            "is_git_repo": state.repo.is_git_repo,
            "supported_extensions": sorted(SUPPORTED_EXTENSIONS.keys()),
            "visual_engines": detect_visual_engines(),
        }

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
            yield f"data: {json.dumps({'type': 'connected', 'repo_path': str(watched_root), 'ts': time.time()})}\n\n"

            try:
                async for changes in awatch(
                    watched_root,
                    watch_filter=_watch_filter,
                    debounce=450,
                    step=120,
                    rust_timeout=5000,
                    yield_on_timeout=True,
                    stop_event=stop_event,
                ):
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
        target_dir = (
            Path(req.target_dir).expanduser().resolve()
            if req and req.target_dir
            else (Path.cwd() / "demo-workspace").resolve()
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
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        return {"commits": repo.get_log(file_path=file, limit=limit)}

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
        dpi: int = Query(default=140, ge=72, le=220),
    ) -> dict[str, Any]:
        repo = require_git_repo()
        try:
            base_bytes = repo.read_file_at_ref(path, base)
            compare_bytes = repo.read_file_at_ref(path, compare)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if base_bytes is None and compare_bytes is None:
            raise HTTPException(status_code=404, detail=f"Document '{path}' not found in '{base}' or '{compare}'.")

        return compute_visual_diff(
            base_bytes=base_bytes,
            compare_bytes=compare_bytes,
            filename=path,
            base_label=base,
            compare_label=compare,
            dpi=dpi,
        )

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

        return compute_rich_html_diff(
            base_bytes=base_bytes,
            compare_bytes=compare_bytes,
            filename=path,
        )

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
            return FileResponse(str(STATIC_DIR / "index.html"))

    return app
