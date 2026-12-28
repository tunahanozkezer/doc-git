"""DocGit Command-Line Interface.

Provides Git-like document version tracking commands plus a local visual Web UI.
"""

from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from docgit.demo import create_demo_workspace
from docgit.diff_engine import diff_raw_bytes
from docgit.git_engine import DocGitRepo, GitError
from docgit.server import create_app


app = typer.Typer(
    name="docgit",
    help="Git-backed document version control with side-by-side & inline diffing (.docx, .pdf, .xlsx, .pptx, ...).",
    no_args_is_help=True,
)
remote_app = typer.Typer(help="Manage Git remotes for pushing and fetching documents.")
app.add_typer(remote_app, name="remote")

console = Console()


def _get_repo(repo_path: Optional[Path]) -> DocGitRepo:
    return DocGitRepo(repo_path or Path.cwd())


def _fail(msg: str) -> None:
    console.print(f"[bold red]Error:[/bold red] {msg}")
    raise typer.Exit(code=1)


@app.command()
def init(
    path: Path = typer.Argument(Path("."), help="Directory to initialize as a DocGit repository."),
    branch: str = typer.Option("main", "--branch", "-b", help="Default branch name."),
) -> None:
    """Initialize a DocGit repository (configures Git + document diff drivers)."""
    repo = DocGitRepo(path)
    try:
        info = repo.init(default_branch=branch)
    except GitError as exc:
        _fail(str(exc))
    console.print(
        Panel(
            f"[bold green]DocGit repository ready[/bold green]\n"
            f"Path: [cyan]{info['path']}[/cyan]\n"
            f"Branch: [magenta]{info['branch']}[/magenta]\n"
            f"Configured [bold].gitattributes[/bold] & [bold]diff.docgit.textconv[/bold] for .docx, .pdf, .xlsx, .pptx, .odt, .ods, .odp.",
            title="docgit init",
        )
    )


@app.command()
def status(
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Show modified, staged, and untracked documents along with remote sync status."""
    repo = _get_repo(repo_path)
    if not repo.is_git_repo:
        _fail(f"Not a DocGit repository: {repo.root}. Run `docgit init` first.")
    st = repo.get_status()
    sync_line = (
        f"Upstream: [cyan]{st['upstream']}[/cyan] (↑{st['ahead']} ahead, ↓{st['behind']} behind)"
        if st["upstream"]
        else "Upstream: [dim]none configured[/dim]"
    )
    console.print(f"[bold]Repository:[/bold] {st['path']}  |  [bold]Branch:[/bold] [magenta]{st['branch']}[/magenta]  |  {sync_line}")

    if not st["changes"]:
        console.print("[green]Working tree clean — all documents match HEAD.[/green]")
        return

    table = Table(title="Document Changes", show_lines=False)
    table.add_column("Status", style="bold")
    table.add_column("Staged")
    table.add_column("Type")
    table.add_column("Path")
    for ch in st["changes"]:
        if ch["is_meta"]:
            continue
        color = {
            "modified": "yellow",
            "added": "green",
            "untracked": "cyan",
            "deleted": "red",
        }.get(ch["status"], "white")
        table.add_row(
            f"[{color}]{ch['status'].upper()}[/{color}]",
            "[green]yes[/green]" if ch["staged"] else "[dim]no[/dim]",
            ch["category"],
            ch["path"],
        )
    console.print(table)


@app.command()
def add(
    files: list[str] = typer.Argument(None, help="Document paths to stage (omit or use '.' for all)."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Stage documents for commit."""
    repo = _get_repo(repo_path)
    try:
        if not files or files == ["."]:
            repo.stage(None)
            console.print("[green]Staged all document changes.[/green]")
        else:
            repo.stage(files)
            console.print(f"[green]Staged {len(files)} file(s).[/green]")
    except (GitError, ValueError) as exc:
        _fail(str(exc))


@app.command()
def commit(
    message: Optional[str] = typer.Option(None, "--message", "-m", help="Commit message describing document changes."),
    all_changes: bool = typer.Option(False, "--all", "-a", help="Stage all changes before committing."),
    amend: bool = typer.Option(False, "--amend", help="Amend the previous commit instead of creating a new one."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Record a new version snapshot of staged documents (or amend the latest commit)."""
    repo = _get_repo(repo_path)
    try:
        res = repo.commit(message or "", stage_all=all_changes, amend=amend)
    except (GitError, ValueError) as exc:
        _fail(str(exc))
    verb = "Amended" if res.get("amended") else "Committed"
    console.print(f"[bold green]{verb} {res['short_hash']}:[/bold green] {res['message']}")


@app.command()
def log(
    file: Optional[str] = typer.Argument(None, help="Optional document path to filter history."),
    limit: int = typer.Option(20, "--limit", "-n", help="Max commits to display."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Show document version history."""
    repo = _get_repo(repo_path)
    commits = repo.get_log(file_path=file, limit=limit)
    if not commits:
        console.print("[dim]No commits yet.[/dim]")
        return
    table = Table(title=f"Version History{f' ({file})' if file else ''}")
    table.add_column("Commit", style="cyan bold")
    table.add_column("Author")
    table.add_column("Date", style="dim")
    table.add_column("Message")
    table.add_column("Documents")
    for c in commits:
        doc_list = ", ".join(f"{f['status']}:{f['name']}" for f in c["files"][:4])
        if len(c["files"]) > 4:
            doc_list += f" (+{len(c['files']) - 4})"
        table.add_row(c["short_hash"], c["author"], c["date"][:16].replace("T", " "), c["message"], doc_list)
    console.print(table)


@app.command()
def diff(
    file: str = typer.Argument(..., help="Document path inside the repository (e.g., Q4_Launch_Plan.docx)."),
    base: str = typer.Option("HEAD", "--base", "-b", help="Base ref (HEAD, commit hash, origin/main, etc.)."),
    compare: str = typer.Option("WORKING", "--compare", "-c", help="Compare ref (WORKING, STAGED, commit hash, etc.)."),
    mode: str = typer.Option("inline", "--mode", "-m", help="Diff layout: 'inline' or 'side-by-side'."),
    only_changes: bool = typer.Option(False, "--only-changes", help="Show only modified/added/deleted lines."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """View document differences in-line or side-by-side in the terminal."""
    repo = _get_repo(repo_path)
    try:
        base_bytes = repo.read_file_at_ref(file, base)
        compare_bytes = repo.read_file_at_ref(file, compare)
    except ValueError as exc:
        _fail(str(exc))

    if base_bytes is None and compare_bytes is None:
        _fail(f"File '{file}' not found in '{base}' or '{compare}'.")

    payload = diff_raw_bytes(base_bytes, compare_bytes, file, base_label=base, compare_label=compare)
    st = payload["stats"]
    console.print(
        Panel(
            f"[bold]{file}[/bold] ({payload['category']})  |  "
            f"[cyan]{base}[/cyan] -> [magenta]{compare}[/magenta]  |  "
            f"[green]+{st['additions']}[/green] [red]-{st['deletions']}[/red] [yellow]~{st['modifications']}[/yellow]",
            title=f"docgit diff ({mode})",
        )
    )

    if payload["is_identical"]:
        console.print("[green]Documents are identical.[/green]")
        return

    if mode == "side-by-side":
        table = Table(show_header=True, header_style="bold", expand=True)
        table.add_column(f"Base ({base})", ratio=1)
        table.add_column(f"Compare ({compare})", ratio=1)
        for row in payload["side_by_side"]:
            if only_changes and row["status"] == "equal":
                continue
            left_t = Text()
            for sp in row["left_spans"]:
                style = "bold red on #3b1219" if sp["kind"] == "del" else "dim" if row["status"] == "equal" else ""
                left_t.append(sp["text"], style=style)
            right_t = Text()
            for sp in row["right_spans"]:
                style = "bold green on #12331f" if sp["kind"] == "add" else "dim" if row["status"] == "equal" else ""
                right_t.append(sp["text"], style=style)
            table.add_row(left_t, right_t)
        console.print(table)
    else:
        for row in payload["inline"]:
            if only_changes and row["status"] == "equal":
                continue
            prefix = {"equal": "  ", "add": "+ ", "del": "- ", "modified": "~ "}[row["status"]]
            line_text = Text(prefix, style={"equal": "dim", "add": "bold green", "del": "bold red", "modified": "bold yellow"}[row["status"]])
            for sp in row["spans"]:
                if sp["kind"] == "del":
                    line_text.append(sp["text"], style="strike red")
                elif sp["kind"] == "add":
                    line_text.append(sp["text"], style="bold green")
                else:
                    line_text.append(sp["text"], style="dim" if row["status"] == "equal" else "")
            console.print(line_text)


@app.command()
def push(
    remote: str = typer.Argument("origin", help="Remote name."),
    branch: Optional[str] = typer.Argument(None, help="Branch name (defaults to current branch)."),
    force: bool = typer.Option(False, "--force", "-f", help="Force push (overwrite remote branch)."),
    force_with_lease: bool = typer.Option(False, "--force-with-lease", help="Force push safely with --force-with-lease."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Push committed documents to a Git remote."""
    repo = _get_repo(repo_path)
    try:
        res = repo.push(remote=remote, branch=branch, force=force, force_with_lease=force_with_lease)
    except GitError as exc:
        _fail(str(exc))
    mode = " (force-with-lease)" if force_with_lease else " (force)" if force else ""
    console.print(f"[bold green]Pushed{mode} {res['branch']} -> {res['remote']}[/bold green]")
    if res["output"]:
        console.print(f"[dim]{res['output']}[/dim]")


@app.command()
def fetch(
    remote: str = typer.Argument("origin", help="Remote name."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Fetch document updates from a Git remote and preview incoming changes."""
    repo = _get_repo(repo_path)
    try:
        res = repo.fetch(remote=remote)
    except GitError as exc:
        _fail(str(exc))
    console.print(f"[bold cyan]Fetched from {remote}[/bold cyan]")
    incoming = res["incoming_commits"]
    if not incoming:
        console.print("[green]Already up to date with remote.[/green]")
        return
    console.print(f"[yellow]{len(incoming)} incoming commit(s) on {res['remote_ref']}:[/yellow]")
    for c in incoming:
        console.print(f"  [cyan]{c['short_hash']}[/cyan] {c['message']} ([dim]{c['author']}[/dim])")
    if res["incoming_files"]:
        console.print("\n[bold]Changed documents on remote:[/bold]")
        for f in res["incoming_files"]:
            console.print(f"  [{f['status']}] {f['path']}  -> run `docgit diff \"{f['path']}\" --base HEAD --compare {res['remote_ref']}`")


@app.command()
def pull(
    remote: str = typer.Argument("origin", help="Remote name."),
    branch: Optional[str] = typer.Argument(None, help="Branch name."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Pull remote document updates into your working directory."""
    repo = _get_repo(repo_path)
    try:
        res = repo.pull(remote=remote, branch=branch)
    except GitError as exc:
        _fail(str(exc))
    console.print(f"[bold green]Pulled {res['branch']} from {res['remote']}[/bold green]")
    if res["output"]:
        console.print(f"[dim]{res['output']}[/dim]")


@app.command()
def restore(
    file: str = typer.Argument(..., help="Document path to restore."),
    ref: str = typer.Option("HEAD", "--ref", "-r", help="Commit hash or ref to restore from."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Restore a document to a previous committed version."""
    repo = _get_repo(repo_path)
    try:
        info = repo.restore_file(file, ref)
    except (GitError, ValueError, FileNotFoundError) as exc:
        _fail(str(exc))
    console.print(f"[green]Restored {info['path']} from {info['restored_from']} ({info['size_bytes']:,} bytes).[/green]")


@remote_app.command("list")
def remote_list(
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """List configured Git remotes."""
    repo = _get_repo(repo_path)
    remotes = repo.list_remotes()
    if not remotes:
        console.print("[dim]No remotes configured. Add one with `docgit remote add origin <url>`.[/dim]")
        return
    for r in remotes:
        console.print(f"[bold cyan]{r['name']}[/bold cyan]  {r['fetch_url']}")


@remote_app.command("add")
def remote_add(
    name: str = typer.Argument(..., help="Remote name (e.g., origin)."),
    url: str = typer.Argument(..., help="Remote Git URL or local bare repo path."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Add or update a Git remote."""
    repo = _get_repo(repo_path)
    try:
        repo.add_remote(name, url)
    except (GitError, ValueError) as exc:
        _fail(str(exc))
    console.print(f"[green]Configured remote '{name}' -> {url}[/green]")


@remote_app.command("init-bare")
def remote_init_bare(
    name: str = typer.Option("origin", "--name", "-n", help="Remote name."),
    bare_path: Optional[Path] = typer.Option(None, "--path", "-p", help="Path for local bare Git repository."),
    repo_path: Optional[Path] = typer.Option(None, "--repo", "-C", help="Repository path."),
) -> None:
    """Create a local bare Git repository and attach it as a remote for push/fetch."""
    repo = _get_repo(repo_path)
    try:
        info = repo.create_local_bare_remote(name=name, bare_path=bare_path)
    except GitError as exc:
        _fail(str(exc))
    console.print(f"[green]Created local bare remote '{info['name']}' at {info['url']}[/green]")


@app.command()
def demo(
    target_dir: Path = typer.Option(Path("./demo-workspace"), "--dir", "-d", help="Directory for the demo workspace."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Recreate demo workspace if it exists."),
) -> None:
    """Create a sample DocGit repo with .docx, .xlsx, .pdf, and .pptx documents + a local remote."""
    info = create_demo_workspace(target_dir, overwrite=overwrite)
    console.print(
        Panel(
            f"[bold green]Demo workspace ready![/bold green]\n"
            f"Repo:   [cyan]{info['repo_path']}[/cyan]\n"
            f"Remote: [cyan]{info['remote_path']}[/cyan]\n\n"
            f"Try:\n"
            f"  [bold]docgit ui --repo \"{info['repo_path']}\"[/bold]\n"
            f"  [bold]docgit diff Q4_Launch_Plan.docx --repo \"{info['repo_path']}\" --mode side-by-side[/bold]\n"
            f"  [bold]docgit fetch --repo \"{info['repo_path']}\"[/bold]",
            title="docgit demo",
        )
    )


@app.command()
def ui(
    repo_path: Path = typer.Option(Path("."), "--repo", "-C", help="Repository path to open."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host."),
    port: int = typer.Option(8877, "--port", "-p", help="Port number."),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Open browser automatically."),
) -> None:
    """Launch the DocGit local Web App."""
    url = f"http://{host}:{port}"
    console.print(
        Panel(
            f"[bold green]DocGit Web App running[/bold green]\n"
            f"URL:  [cyan]{url}[/cyan]\n"
            f"Repo: [magenta]{repo_path.resolve()}[/magenta]",
            title="docgit ui",
        )
    )
    if open_browser:
        webbrowser.open(url)
    fastapi_app = create_app(repo_path=repo_path, enable_visual_prewarm=True)
    uvicorn.run(fastapi_app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    app()
