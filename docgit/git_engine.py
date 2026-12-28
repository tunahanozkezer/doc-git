"""Git-backed repository engine for DocGit.

Wraps the real Git CLI so users can version, branch, diff, push, fetch, and pull
documents using any standard Git remote (GitHub, GitLab, Bitbucket, or local bare repos).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from docgit.extractors import get_file_category, is_supported_document


DOCGIT_CONFIG_FILE = ".docgit.json"
GITATTRIBUTES_MARKER = "# DocGit document diff drivers"
GITIGNORE_MARKER = "# DocGit ignored Office temporary and lock files"
DOCGIT_IGNORE_PATTERNS = [
    "~$*",
    "**/~$*",
    ".~lock.*#",
    "**/.~lock.*#",
    "*.tmp",
    "Thumbs.db",
    ".DS_Store",
]
DOCGIT_ATTR_EXTENSIONS = [
    "*.docx",
    "*.pdf",
    "*.xlsx",
    "*.xlsm",
    "*.pptx",
    "*.odt",
    "*.ods",
    "*.odp",
    "*.rtf",
]


def is_temp_lock_file(rel_path: str) -> bool:
    """Return True for Office temporary owner/lock files like `~$doc.docx`, `.~lock.file#`, etc."""
    name = Path(rel_path).name
    lower = name.lower()
    if name.startswith("~$") or name.startswith(".~lock."):
        return True
    if lower in ("thumbs.db", ".ds_store", "desktop.ini"):
        return True
    if lower.endswith(".tmp") or (name.startswith("~") and lower.endswith(".tmp")):
        return True
    return False


class GitError(RuntimeError):
    """Raised when a Git command fails."""

    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class DocGitRepo:
    """High-level interface to a Git-backed DocGit repository."""

    def __init__(self, path: str | Path):
        self.root = Path(path).resolve()

    @property
    def is_git_repo(self) -> bool:
        git_dir = self.root / ".git"
        return (git_dir / "HEAD").exists() or git_dir.is_file()

    def _run_git(
        self,
        args: list[str],
        check: bool = True,
        binary: bool = False,
        cwd: Path | None = None,
        input_bytes: bytes | None = None,
    ) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["LC_ALL"] = "C"

        cmd = ["git", "-c", "core.quotepath=false"] + args
        proc = subprocess.run(
            cmd,
            cwd=str(cwd or self.root),
            capture_output=True,
            input=input_bytes,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if check and proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            out = proc.stdout.decode("utf-8", errors="replace").strip()
            raise GitError(err or out or f"git {' '.join(args)} failed", proc.returncode, err)
        return proc

    def _git_text(self, args: list[str], check: bool = True) -> str:
        proc = self._run_git(args, check=check)
        return proc.stdout.decode("utf-8", errors="replace")

    def _safe_rel_path(self, rel_path: str) -> str:
        norm = rel_path.replace("\\", "/").lstrip("/")
        resolved = (self.root / norm).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path escapes repository root: {rel_path}") from exc
        return norm

    # ------------------------------------------------------------------
    # Repository Initialization & Metadata
    # ------------------------------------------------------------------

    def init(
        self,
        default_branch: str = "main",
        configure_textconv: bool = True,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        already_exists = self.is_git_repo
        if not already_exists:
            # Try -b main; fall back for older git
            proc = self._run_git(["init", "-b", default_branch], check=False)
            if proc.returncode != 0:
                self._run_git(["init"])
                self._run_git(["symbolic-ref", "HEAD", f"refs/heads/{default_branch}"], check=False)

        # Ensure a valid git user identity exists at repo level if global is missing
        if author_name:
            self._run_git(["config", "user.name", author_name])
        elif not self._git_text(["config", "user.name"], check=False).strip():
            self._run_git(["config", "user.name", "DocGit User"])

        if author_email:
            self._run_git(["config", "user.email", author_email])
        elif not self._git_text(["config", "user.email"], check=False).strip():
            self._run_git(["config", "user.email", "user@docgit.local"])

        if configure_textconv:
            self._configure_git_textconv()

        self.ensure_gitignore()

        cfg_path = self.root / DOCGIT_CONFIG_FILE
        if not cfg_path.exists():
            cfg_path.write_text(
                json.dumps({"version": 1, "groups": []}, indent=2),
                encoding="utf-8",
            )

        return {
            "path": str(self.root),
            "already_initialized": already_exists,
            "branch": self.get_current_branch(),
        }

    def _configure_git_textconv(self) -> None:
        """Configure Git's diff.docgit.textconv and .gitattributes for CLI git diff support."""
        exe_path = sys.executable.replace("\\", "/")
        if getattr(sys, "frozen", False):
            textconv_cmd = f'"{exe_path}" --textconv'
        else:
            textconv_cmd = f'"{exe_path}" -m docgit.textconv'
        self._run_git(
            ["config", "diff.docgit.textconv", textconv_cmd],
            check=False,
        )
        self._run_git(["config", "diff.docgit.cachetextconv", "true"], check=False)

        attr_path = self.root / ".gitattributes"
        existing = attr_path.read_text(encoding="utf-8") if attr_path.exists() else ""
        if GITATTRIBUTES_MARKER not in existing:
            block = "\n".join(
                [GITATTRIBUTES_MARKER] + [f"{pat} diff=docgit" for pat in DOCGIT_ATTR_EXTENSIONS]
            )
            new_content = (existing.rstrip() + "\n\n" + block + "\n").lstrip("\n")
            attr_path.write_text(new_content, encoding="utf-8")

    def ensure_gitignore(self) -> None:
        """Ensure Office lock files (~$*, .~lock.*#, *.tmp) are ignored by Git."""
        # Also write to .git/info/exclude so we never dirty tracked .gitignore unexpectedly
        exclude_path = self.root / ".git" / "info" / "exclude"
        if exclude_path.parent.exists():
            existing_ex = exclude_path.read_text(encoding="utf-8", errors="replace") if exclude_path.exists() else ""
            if GITIGNORE_MARKER not in existing_ex:
                block = "\n".join([GITIGNORE_MARKER] + DOCGIT_IGNORE_PATTERNS)
                new_ex = (existing_ex.rstrip() + "\n\n" + block + "\n").lstrip("\n")
                exclude_path.write_text(new_ex, encoding="utf-8")

        # And maintain repo .gitignore if initializing/present
        gitignore_path = self.root / ".gitignore"
        existing = gitignore_path.read_text(encoding="utf-8", errors="replace") if gitignore_path.exists() else ""
        if GITIGNORE_MARKER not in existing:
            block = "\n".join([GITIGNORE_MARKER] + DOCGIT_IGNORE_PATTERNS)
            new_content = (existing.rstrip() + "\n\n" + block + "\n").lstrip("\n")
            gitignore_path.write_text(new_content, encoding="utf-8")

    # ------------------------------------------------------------------
    # Related Document Groups (.docgit.json)
    # ------------------------------------------------------------------

    def get_groups(self) -> list[dict[str, Any]]:
        cfg_path = self.root / DOCGIT_CONFIG_FILE
        if not cfg_path.exists():
            return []
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            groups = data.get("groups", [])
            return groups if isinstance(groups, list) else []
        except Exception:
            return []

    def save_groups(self, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cfg_path = self.root / DOCGIT_CONFIG_FILE
        data: dict[str, Any] = {"version": 1, "groups": groups}
        if cfg_path.exists():
            try:
                existing = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    existing["groups"] = groups
                    data = existing
            except Exception:
                pass
        cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return groups

    # ------------------------------------------------------------------
    # Branch, Commit, Status Inspection
    # ------------------------------------------------------------------

    def has_commits(self) -> bool:
        proc = self._run_git(["rev-parse", "--verify", "HEAD"], check=False)
        return proc.returncode == 0

    def get_head_hash(self) -> str | None:
        if not self.has_commits():
            return None
        sha = self._git_text(["rev-parse", "HEAD"], check=False).strip()
        return sha or None

    def is_detached_head(self) -> bool:
        if not self.has_commits():
            return False
        sym = self._git_text(["symbolic-ref", "--short", "HEAD"], check=False).strip()
        return not bool(sym)

    def get_current_branch(self) -> str:
        if not self.is_git_repo:
            return ""
        out = self._git_text(["symbolic-ref", "--short", "HEAD"], check=False).strip()
        if out:
            return out
        # Detached HEAD
        sha = self._git_text(["rev-parse", "--short", "HEAD"], check=False).strip()
        return f"detached@{sha}" if sha else "main"

    def get_upstream_info(self) -> dict[str, Any]:
        if not self.has_commits():
            return {"upstream": None, "ahead": 0, "behind": 0}
        upstream = self._git_text(
            ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            check=False,
        ).strip()
        if not upstream:
            # Check if origin/<branch> exists even if upstream isn't set
            branch = self.get_current_branch()
            candidate = f"origin/{branch}"
            chk = self._run_git(["rev-parse", "--verify", candidate], check=False)
            if chk.returncode == 0:
                upstream = candidate
            else:
                return {"upstream": None, "ahead": 0, "behind": 0}
        counts = self._git_text(
            ["rev-list", "--left-right", "--count", f"HEAD...{upstream}"],
            check=False,
        ).strip()
        ahead, behind = 0, 0
        if counts:
            parts = counts.split()
            if len(parts) == 2:
                ahead, behind = int(parts[0]), int(parts[1])
        return {"upstream": upstream, "ahead": ahead, "behind": behind}

    def get_status(self) -> dict[str, Any]:
        if not self.is_git_repo:
            return {
                "is_git_repo": False,
                "path": str(self.root),
                "branch": "",
                "has_commits": False,
                "upstream": None,
                "ahead": 0,
                "behind": 0,
                "changes": [],
                "tracked_files": [],
                "remotes": [],
                "groups": [],
            }

        branch = self.get_current_branch()
        has_commits = self.has_commits()
        upstream_info = self.get_upstream_info()

        # Keep .git/info/exclude updated so Office ~$* temp files are never staged or tracked
        exclude_path = self.root / ".git" / "info" / "exclude"
        if exclude_path.parent.exists():
            try:
                existing_ex = exclude_path.read_text(encoding="utf-8", errors="replace") if exclude_path.exists() else ""
                if GITIGNORE_MARKER not in existing_ex:
                    block = "\n".join([GITIGNORE_MARKER] + DOCGIT_IGNORE_PATTERNS)
                    exclude_path.write_text((existing_ex.rstrip() + "\n\n" + block + "\n").lstrip("\n"), encoding="utf-8")
            except OSError:
                pass

        # Parse git status --porcelain=v1 -uall
        raw_status = self._git_text(["status", "--porcelain=v1", "-uall"])
        changes: list[dict[str, Any]] = []
        status_by_path: dict[str, dict[str, Any]] = {}

        for line in raw_status.splitlines():
            if len(line) < 4:
                continue
            x = line[0]
            y = line[1]
            raw_path = line[3:]
            # Handle renames: "old -> new"
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1]
            rel_path = raw_path.strip().strip('"')
            if is_temp_lock_file(rel_path):
                continue
            abs_path = self.root / rel_path
            size_bytes = abs_path.stat().st_size if abs_path.exists() and abs_path.is_file() else 0

            staged = x not in (" ", "?")
            unstaged = y not in (" ",)
            if x == "?" and y == "?":
                code = "untracked"
                staged = False
                unstaged = True
            elif x == "D" or y == "D":
                code = "deleted"
            elif x == "A":
                code = "added"
            elif x == "R":
                code = "renamed"
            else:
                code = "modified"

            if not staged:
                staged_status: str | None = None
            elif x == "A":
                staged_status = "added"
            elif x == "D":
                staged_status = "deleted"
            elif x == "R":
                staged_status = "renamed"
            else:
                staged_status = "modified"

            if not unstaged:
                unstaged_status: str | None = None
            elif x == "?" and y == "?":
                unstaged_status = "untracked"
            elif y == "D":
                unstaged_status = "deleted"
            else:
                unstaged_status = "modified"

            item = {
                "path": rel_path,
                "name": Path(rel_path).name,
                "extension": Path(rel_path).suffix.lower(),
                "category": get_file_category(rel_path),
                "supported": is_supported_document(rel_path),
                "index_status": x,
                "worktree_status": y,
                "status": code,
                "staged_status": staged_status,
                "unstaged_status": unstaged_status,
                "staged": staged,
                "unstaged": unstaged,
                "size_bytes": size_bytes,
                "is_meta": rel_path in (".gitattributes", ".gitignore", DOCGIT_CONFIG_FILE),
            }
            changes.append(item)
            status_by_path[rel_path] = item

        # List all tracked files + working tree files
        tracked_raw = self._git_text(["ls-files"], check=False)
        tracked_set = {p.strip() for p in tracked_raw.splitlines() if p.strip() and not is_temp_lock_file(p.strip())}
        all_paths = sorted(tracked_set | set(status_by_path.keys()))
        files: list[dict[str, Any]] = []
        for rel_path in all_paths:
            if rel_path in (".gitattributes", ".gitignore", DOCGIT_CONFIG_FILE) or is_temp_lock_file(rel_path):
                continue
            abs_path = self.root / rel_path
            exists = abs_path.exists() and abs_path.is_file()
            st = status_by_path.get(rel_path)
            files.append(
                {
                    "path": rel_path,
                    "name": Path(rel_path).name,
                    "extension": Path(rel_path).suffix.lower(),
                    "category": get_file_category(rel_path),
                    "supported": is_supported_document(rel_path),
                    "tracked": rel_path in tracked_set,
                    "status": st["status"] if st else "clean",
                    "staged": st["staged"] if st else False,
                    "size_bytes": abs_path.stat().st_size if exists else 0,
                    "modified_at": abs_path.stat().st_mtime if exists else 0,
                }
            )

        return {
            "is_git_repo": True,
            "path": str(self.root),
            "name": self.root.name,
            "branch": branch,
            "head_hash": self.get_head_hash(),
            "is_detached": self.is_detached_head(),
            "has_commits": has_commits,
            "upstream": upstream_info["upstream"],
            "ahead": upstream_info["ahead"],
            "behind": upstream_info["behind"],
            "changes": changes,
            "files": files,
            "remotes": self.list_remotes(),
            "branches": self.list_branches(),
            "groups": self.get_groups(),
        }

    # ------------------------------------------------------------------
    # Staging, Committing, File Operations
    # ------------------------------------------------------------------

    def stage(self, paths: list[str] | None = None) -> None:
        if not paths:
            self._run_git(["add", "-A"])
        else:
            safe = [self._safe_rel_path(p) for p in paths]
            self._run_git(["add", "--"] + safe)

    def unstage(self, paths: list[str] | None = None) -> None:
        if not self.has_commits():
            if not paths:
                self._run_git(["rm", "--cached", "-r", "."], check=False)
            else:
                safe = [self._safe_rel_path(p) for p in paths]
                self._run_git(["rm", "--cached", "--"] + safe, check=False)
            return
        if not paths:
            self._run_git(["reset", "HEAD"])
        else:
            safe = [self._safe_rel_path(p) for p in paths]
            self._run_git(["reset", "HEAD", "--"] + safe)

    def stage_bytes(self, rel_path: str, data: bytes) -> str:
        """Write arbitrary blob bytes directly into the Git staging index for ``rel_path``."""
        safe = self._safe_rel_path(rel_path)
        mode = "100644"
        ls_proc = self._run_git(["ls-files", "-s", "--", safe], check=False)
        if ls_proc.returncode == 0:
            ls_line = ls_proc.stdout.decode("utf-8", errors="replace").strip().splitlines()
            if ls_line:
                parts = ls_line[0].split()
                if parts and parts[0] in ("100644", "100755"):
                    mode = parts[0]

        hash_proc = self._run_git(["hash-object", "-w", "--stdin"], input_bytes=data)
        blob_sha = hash_proc.stdout.decode("utf-8", errors="replace").strip()
        if not blob_sha:
            raise GitError(f"Failed to store staged object for {safe}")
        self._run_git(["update-index", "--add", "--cacheinfo", f"{mode},{blob_sha},{safe}"])
        self._run_git(["update-index", "-q", "--refresh"], check=False)
        return blob_sha

    def remove_from_index(self, rel_path: str) -> None:
        """Remove ``rel_path`` from the Git index without deleting the working-tree file."""
        safe = self._safe_rel_path(rel_path)
        self._run_git(["rm", "--cached", "--ignore-unmatch", "--", safe], check=False)

    def commit(self, message: str = "", stage_all: bool = False, amend: bool = False) -> dict[str, Any]:
        msg = (message or "").strip()
        if amend:
            if not self.has_commits():
                raise GitError("Cannot amend — no commits exist yet.")
        elif not msg:
            raise ValueError("Commit message cannot be empty.")

        if stage_all:
            self.stage()

        args = ["commit"]
        if amend:
            args.append("--amend")
        if msg:
            args.extend(["-m", msg])
        else:
            args.append("--no-edit")

        self._run_git(args)
        sha = self._git_text(["rev-parse", "HEAD"]).strip()
        short_sha = self._git_text(["rev-parse", "--short", "HEAD"]).strip()
        final_msg = self._git_text(["log", "-1", "--format=%s"]).strip()
        return {"hash": sha, "short_hash": short_sha, "message": final_msg, "amended": amend}

    def save_uploaded_file(self, rel_path: str, content: bytes) -> dict[str, Any]:
        safe = self._safe_rel_path(rel_path)
        target = self.root / safe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return {
            "path": safe,
            "size_bytes": len(content),
            "category": get_file_category(safe),
        }

    def restore_file(self, rel_path: str, ref: str = "HEAD") -> dict[str, Any]:
        safe = self._safe_rel_path(rel_path)
        data = self.read_file_at_ref(safe, ref)
        if data is None:
            raise FileNotFoundError(f"{safe} does not exist at {ref}")
        target = self.root / safe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return {"path": safe, "restored_from": ref, "size_bytes": len(data)}

    def discard_changes(self, rel_path: str) -> None:
        safe = self._safe_rel_path(rel_path)
        if self.has_commits():
            proc = self._run_git(["checkout", "HEAD", "--", safe], check=False)
            if proc.returncode == 0:
                return
        # Otherwise it's untracked; remove it
        target = self.root / safe
        if target.exists():
            target.unlink()

    # ------------------------------------------------------------------
    # Reading Blobs Across Versions
    # ------------------------------------------------------------------

    def read_file_at_ref(self, rel_path: str, ref: str) -> bytes | None:
        """Read raw bytes of a document from WORKING, STAGED, or any Git ref."""
        safe = self._safe_rel_path(rel_path)
        if ref == "WORKING":
            target = self.root / safe
            if not target.exists() or not target.is_file():
                return None
            # Brief retry for Windows Office atomic save locks
            import time

            for attempt in range(4):
                try:
                    return target.read_bytes()
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.18)
            return None
        if ref == "STAGED":
            proc = self._run_git(["show", f":{safe}"], check=False, binary=True)
            return proc.stdout if proc.returncode == 0 else None
        if ref == "EMPTY":
            return None
        proc = self._run_git(["show", f"{ref}:{safe}"], check=False, binary=True)
        return proc.stdout if proc.returncode == 0 else None

    # ------------------------------------------------------------------
    # Commit History & Changed Files per Commit
    # ------------------------------------------------------------------

    def get_log(
        self,
        file_path: str | None = None,
        limit: int = 50,
        ref: str | None = None,
        all_branches: bool = False,
    ) -> list[dict[str, Any]]:
        if not self.has_commits():
            return []
        return self._parse_log_reliably(
            file_path=file_path,
            limit=limit,
            ref=ref,
            all_branches=all_branches,
        )

    def _parse_log_reliably(
        self,
        file_path: str | None = None,
        limit: int = 50,
        ref: str | None = None,
        all_branches: bool = False,
    ) -> list[dict[str, Any]]:
        start_marker = "<<<DOCGIT_COMMIT>>>"
        sep = "\x1f"
        fmt = f"{start_marker}%H{sep}%h{sep}%an{sep}%ae{sep}%aI{sep}%s{sep}%D{sep}%P"
        args = ["log", f"-n{limit}", "--date-order", f"--format={fmt}", "--name-status"]
        if ref:
            args.append(ref)
        elif all_branches:
            args.extend(["--all", "HEAD"])
        if file_path:
            args.extend(["--", self._safe_rel_path(file_path)])
        raw = self._git_text(args, check=False)
        head_hash = self.get_head_hash()
        commits: list[dict[str, Any]] = []

        for block in raw.split(start_marker):
            block = block.strip()
            if not block:
                continue
            lines = block.splitlines()
            header = lines[0].split(sep)
            if len(header) < 8:
                continue
            full_hash, short_hash, author, email, date_iso, subject, refs_raw, parents_raw = header[:8]
            refs = [r.strip() for r in refs_raw.split(",") if r.strip()]
            parents = [p.strip() for p in parents_raw.split() if p.strip()]
            changed_files: list[dict[str, Any]] = []
            for f_line in lines[1:]:
                f_line = f_line.strip()
                if not f_line:
                    continue
                parts = f_line.split("\t")
                if len(parts) >= 2:
                    st_code = parts[0]
                    fpath = parts[-1]
                    if fpath in (".gitattributes", DOCGIT_CONFIG_FILE):
                        continue
                    changed_files.append(
                        {
                            "status": st_code[0],
                            "path": fpath,
                            "name": Path(fpath).name,
                            "category": get_file_category(fpath),
                        }
                    )
            commits.append(
                {
                    "hash": full_hash,
                    "short_hash": short_hash,
                    "author": author,
                    "email": email,
                    "date": date_iso,
                    "message": subject,
                    "refs": refs,
                    "parents": parents,
                    "parent": parents[0] if parents else None,
                    "is_head": bool(head_hash and full_hash == head_hash),
                    "files": changed_files,
                }
            )
        return commits

    # ------------------------------------------------------------------
    # Branches
    # ------------------------------------------------------------------

    def list_branches(self) -> list[dict[str, Any]]:
        if not self.is_git_repo:
            return []
        current = self.get_current_branch()
        local_raw = self._git_text(["branch", "--format=%(refname:short)"], check=False)
        remote_raw = self._git_text(["branch", "-r", "--format=%(refname:short)"], check=False)
        branches: list[dict[str, Any]] = []
        for b in local_raw.splitlines():
            b = b.strip()
            if b:
                branches.append({"name": b, "is_remote": False, "current": b == current})
        for rb in remote_raw.splitlines():
            rb = rb.strip()
            if rb and not rb.endswith("/HEAD"):
                branches.append({"name": rb, "is_remote": True, "current": False})
        if not branches and current:
            branches.append({"name": current, "is_remote": False, "current": True})
        return branches

    def create_branch(self, name: str, checkout: bool = True) -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("Branch name cannot be empty.")
        if checkout:
            self._run_git(["checkout", "-b", name])
        else:
            self._run_git(["branch", name])
        return {"branch": self.get_current_branch()}

    def checkout_branch(self, name: str) -> dict[str, Any]:
        name = name.strip()
        if not name or name.startswith("-"):
            raise ValueError("Invalid branch name.")
        self._run_git(["checkout", name])
        return {
            "branch": self.get_current_branch(),
            "head_hash": self.get_head_hash(),
            "is_detached": self.is_detached_head(),
        }

    def checkout_ref(self, target: str) -> dict[str, Any]:
        """Checkout a commit hash, branch name, or tag safely."""
        clean = target.strip()
        if not clean or clean.startswith("-"):
            raise ValueError("Invalid checkout target.")
        self._run_git(["checkout", clean])
        return {
            "target": clean,
            "branch": self.get_current_branch(),
            "head_hash": self.get_head_hash(),
            "is_detached": self.is_detached_head(),
        }

    # ------------------------------------------------------------------
    # Remotes, Push, Fetch, Pull
    # ------------------------------------------------------------------

    def list_remotes(self) -> list[dict[str, str]]:
        if not self.is_git_repo:
            return []
        raw = self._git_text(["remote", "-v"], check=False)
        remotes: dict[str, dict[str, str]] = {}
        for line in raw.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                name, url, kind = parts[0], parts[1], parts[2].strip("()")
                entry = remotes.setdefault(name, {"name": name, "fetch_url": url, "push_url": url})
                if kind == "fetch":
                    entry["fetch_url"] = url
                elif kind == "push":
                    entry["push_url"] = url
        return list(remotes.values())

    def add_remote(self, name: str, url: str) -> list[dict[str, str]]:
        name = name.strip()
        url = url.strip()
        if not name or not url:
            raise ValueError("Remote name and URL are required.")
        existing = {r["name"] for r in self.list_remotes()}
        if name in existing:
            self._run_git(["remote", "set-url", name, url])
        else:
            self._run_git(["remote", "add", name, url])
        return self.list_remotes()

    def remove_remote(self, name: str) -> list[dict[str, str]]:
        self._run_git(["remote", "remove", name.strip()])
        return self.list_remotes()

    def create_local_bare_remote(self, name: str = "origin", bare_path: str | Path | None = None) -> dict[str, Any]:
        """Create a real local bare Git repository and attach it as a remote."""
        if bare_path is None:
            bare_dir = self.root.parent / f"{self.root.name}-remote.git"
        else:
            bare_dir = Path(bare_path).resolve()
        bare_dir.mkdir(parents=True, exist_ok=True)
        if not (bare_dir / "HEAD").exists():
            proc = self._run_git(["init", "--bare", "-b", self.get_current_branch() or "main"], check=False, cwd=bare_dir)
            if proc.returncode != 0:
                self._run_git(["init", "--bare"], cwd=bare_dir)
        self.add_remote(name, str(bare_dir))
        return {"name": name, "url": str(bare_dir), "remotes": self.list_remotes()}

    def fetch(self, remote: str = "origin") -> dict[str, Any]:
        remotes = {r["name"] for r in self.list_remotes()}
        if remote not in remotes:
            raise GitError(f"Remote '{remote}' is not configured.")
        proc = self._run_git(["fetch", remote, "--prune"])
        output = (
            proc.stdout.decode("utf-8", errors="replace")
            + proc.stderr.decode("utf-8", errors="replace")
        ).strip()
        incoming = self.get_incoming_changes(remote)
        return {
            "remote": remote,
            "output": output or f"Fetched from '{remote}' (up to date).",
            "incoming_commits": incoming["commits"],
            "incoming_files": incoming["files"],
            "remote_ref": incoming["remote_ref"],
            "upstream": self.get_upstream_info(),
        }

    def get_incoming_changes(self, remote: str = "origin") -> dict[str, Any]:
        """List commits and changed documents present on remote/<branch> that are not in HEAD."""
        branch = self.get_current_branch()
        remote_ref = f"{remote}/{branch}"
        chk = self._run_git(["rev-parse", "--verify", remote_ref], check=False)
        if chk.returncode != 0:
            return {"remote_ref": None, "commits": [], "files": []}

        if not self.has_commits():
            commits = self._parse_log_reliably(limit=30, ref=remote_ref)
            files_raw = self._git_text(["ls-tree", "-r", "--name-only", remote_ref], check=False)
            files = [
                {"status": "A", "path": p.strip(), "name": Path(p.strip()).name, "category": get_file_category(p.strip())}
                for p in files_raw.splitlines()
                if p.strip() and p.strip() not in (".gitattributes", DOCGIT_CONFIG_FILE)
            ]
            return {"remote_ref": remote_ref, "commits": commits, "files": files}

        commits = self._parse_log_reliably(limit=30, ref=f"HEAD..{remote_ref}")
        diff_raw = self._git_text(["diff", "--name-status", f"HEAD..{remote_ref}"], check=False)
        files: list[dict[str, Any]] = []
        for line in diff_raw.splitlines():
            parts = line.strip().split("\t")
            if len(parts) >= 2:
                st, fpath = parts[0][0], parts[-1]
                if fpath in (".gitattributes", DOCGIT_CONFIG_FILE):
                    continue
                files.append(
                    {
                        "status": st,
                        "path": fpath,
                        "name": Path(fpath).name,
                        "category": get_file_category(fpath),
                    }
                )
        return {"remote_ref": remote_ref, "commits": commits, "files": files}

    def push(
        self,
        remote: str = "origin",
        branch: str | None = None,
        set_upstream: bool = True,
        force: bool = False,
        force_with_lease: bool = False,
    ) -> dict[str, Any]:
        remotes = {r["name"] for r in self.list_remotes()}
        if remote not in remotes:
            raise GitError(f"Remote '{remote}' is not configured.")
        if not self.has_commits():
            raise GitError("Nothing to push yet — make an initial commit first.")
        target_branch = branch or self.get_current_branch()
        args = ["push"]
        if force_with_lease:
            args.append("--force-with-lease")
        elif force:
            args.append("--force")
        if set_upstream:
            args.append("-u")
        args.extend([remote, target_branch])
        proc = self._run_git(args)
        output = (
            proc.stdout.decode("utf-8", errors="replace")
            + proc.stderr.decode("utf-8", errors="replace")
        ).strip()
        return {
            "remote": remote,
            "branch": target_branch,
            "force": force,
            "force_with_lease": force_with_lease,
            "output": output or f"Pushed {target_branch} to {remote}.",
            "upstream": self.get_upstream_info(),
        }

    def pull(self, remote: str = "origin", branch: str | None = None) -> dict[str, Any]:
        remotes = {r["name"] for r in self.list_remotes()}
        if remote not in remotes:
            raise GitError(f"Remote '{remote}' is not configured.")
        target_branch = branch or self.get_current_branch()
        proc = self._run_git(["pull", "--no-rebase", remote, target_branch])
        output = (
            proc.stdout.decode("utf-8", errors="replace")
            + proc.stderr.decode("utf-8", errors="replace")
        ).strip()
        return {
            "remote": remote,
            "branch": target_branch,
            "output": output or f"Pulled {target_branch} from {remote}.",
            "upstream": self.get_upstream_info(),
        }

    def clone_from(self, url: str) -> dict[str, Any]:
        """Clone an existing Git remote into self.root."""
        if self.root.exists() and any(self.root.iterdir()):
            raise GitError(f"Target directory is not empty: {self.root}")
        self.root.parent.mkdir(parents=True, exist_ok=True)
        proc = self._run_git(["clone", url, str(self.root)], cwd=self.root.parent)
        self._configure_git_textconv()
        return {
            "path": str(self.root),
            "url": url,
            "output": (
                proc.stdout.decode("utf-8", errors="replace")
                + proc.stderr.decode("utf-8", errors="replace")
            ).strip(),
        }
