"""Persistent multi-project registry for DocGit.

Stores registered document repositories in `~/.docgit/projects.json` so users can
quickly switch between multiple projects from the Web UI or CLI.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from docgit.git_engine import DocGitRepo, is_temp_lock_file


REGISTRY_DIR = Path.home() / ".docgit"
REGISTRY_FILE = REGISTRY_DIR / "projects.json"

PROJECT_COLORS = [
    "indigo",
    "emerald",
    "sky",
    "amber",
    "rose",
    "violet",
    "teal",
    "orange",
]


def _make_id(path_str: str) -> str:
    norm = str(Path(path_str).resolve()).lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


class ProjectRegistry:
    """Manages the list of registered DocGit projects on disk."""

    def __init__(self, registry_file: Path | None = None):
        self.file = registry_file or REGISTRY_FILE
        self._status_cache: dict[str, tuple[float, bool, str, int]] = {}
        self._cache_ttl_sec = 8.0

    def _load_raw(self) -> list[dict[str, Any]]:
        if not self.file.exists():
            return []
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            projects = data.get("projects", []) if isinstance(data, dict) else []
            return projects if isinstance(projects, list) else []
        except Exception:
            return []

    def _save_raw(self, projects: list[dict[str, Any]]) -> None:
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(
                json.dumps({"version": 1, "projects": projects}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def register(self, path: str | Path, name: str | None = None) -> dict[str, Any]:
        resolved = Path(path).expanduser().resolve()
        path_str = str(resolved)
        pid = _make_id(path_str)
        now = time.time()

        projects = self._load_raw()
        for p in projects:
            if p.get("id") == pid or str(Path(p.get("path", "")).resolve()).lower() == path_str.lower():
                p["id"] = pid
                p["path"] = path_str
                if name and name.strip():
                    p["name"] = name.strip()
                elif not p.get("name"):
                    p["name"] = resolved.name or path_str
                p["last_opened"] = now
                self._save_raw(projects)
                return p

        color = PROJECT_COLORS[len(projects) % len(PROJECT_COLORS)]
        entry = {
            "id": pid,
            "name": (name.strip() if name and name.strip() else resolved.name) or path_str,
            "path": path_str,
            "color": color,
            "last_opened": now,
        }
        projects.insert(0, entry)
        self._save_raw(projects)
        return entry

    def remove(self, project_id: str) -> list[dict[str, Any]]:
        projects = [p for p in self._load_raw() if p.get("id") != project_id]
        self._save_raw(projects)
        return projects

    def get_by_id(self, project_id: str) -> dict[str, Any] | None:
        for p in self._load_raw():
            if p.get("id") == project_id:
                return p
        return None

    def list_enriched(self, active_path: Path) -> list[dict[str, Any]]:
        active_norm = str(active_path.resolve()).lower()
        projects = self._load_raw()
        projects.sort(key=lambda p: p.get("last_opened", 0), reverse=True)

        now = time.monotonic()
        enriched: list[dict[str, Any]] = []
        for p in projects:
            p_path = Path(p.get("path", ""))
            exists = p_path.exists() and p_path.is_dir()
            is_active = str(p_path.resolve()).lower() == active_norm if exists else False
            is_git = False
            branch = ""
            changes_count = 0
            if exists:
                cache_key = str(p_path.resolve()).lower()
                cached = self._status_cache.get(cache_key)
                if not is_active and cached is not None and (now - cached[0]) < self._cache_ttl_sec:
                    _, is_git, branch, changes_count = cached
                else:
                    repo = DocGitRepo(p_path)
                    is_git = repo.is_git_repo
                    if is_git:
                        branch = repo.get_current_branch()
                        raw = repo._git_text(["status", "--porcelain=v1", "-uall"], check=False)
                        changes_count = sum(
                            1
                            for line in raw.splitlines()
                            if len(line) >= 4
                            and line[3:].strip().strip('"') not in (".gitattributes", ".gitignore", ".docgit.json")
                            and not is_temp_lock_file(line[3:].strip().strip('"'))
                        )
                    self._status_cache[cache_key] = (now, is_git, branch, changes_count)

            enriched.append(
                {
                    "id": p.get("id") or _make_id(str(p_path)),
                    "name": p.get("name") or p_path.name,
                    "path": str(p_path),
                    "color": p.get("color", "indigo"),
                    "last_opened": p.get("last_opened", 0),
                    "exists": exists,
                    "is_git_repo": is_git,
                    "branch": branch,
                    "changes_count": changes_count,
                    "active": is_active,
                }
            )
        return enriched
