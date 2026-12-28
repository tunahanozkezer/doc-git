# DocGit — Document Version Tracking (Git for Documents)

**DocGit** is a Git-backed document version control **Web App + CLI** designed for real-world binary office documents. Compare `.docx`, `.pdf`, `.xlsx`, `.pptx`, and OpenDocument files **while preserving their original formatting (tables, pictures, charts, and layout)** — side-by-side or in-line — and **push / fetch / pull** with any standard Git remote (GitHub, GitLab, Bitbucket, or local bare repositories).

---

## Features

- **Format-Preserving Visual Page Diffs**:
  - Renders full-fidelity pages (preserving tables, embedded pictures, charts, fonts, and colors) via **LibreOffice headless** (`soffice`), **Microsoft Office** (Word/Excel/PowerPoint COM fallback on Windows), and **PyMuPDF**.
  - **Side-by-Side Visual View**: Original & updated pages side by side with toggleable red/green highlight boxes over changed regions.
  - **In-Line Redline Overlay**: Single-page visual redline composite showing removals in crimson and additions in emerald.
  - **Interactive Wipe Slider**: Drag a split handle pixel-for-pixel across a page to inspect subtle table, chart, or image changes.
- **Rich Formatted HTML Diff (`.docx`)**:
  - Built-in pure-Python renderer preserving real HTML tables, embedded inline images, headings, and word-level Track-Changes diffs inside paragraphs and table cells — works even without LibreOffice or MS Office installed.
- **Interactive Spreadsheet Grid Diff (`.xlsx`, `.xlsm`, `.ods`, `.csv`, `.tsv`)**:
  - Sheet-by-sheet, cell-by-cell comparison in **Side-by-Side** or **In-Line (`old → new`)** mode, with sheet change counters and formula/value extraction.
- **Smooth Zoom & Pan UX with Optional Sync Zoom**:
  - Hold **`Ctrl + Scroll`** directly inside any document or spreadsheet pane to zoom **only that file** (without zooming the browser page), drag to pan when zoomed in, or use quick presets (`Fit`, `150%`, `200%`, `300%`).
  - Toggle **Sync Zoom** ON (zoom & pan Base and Compare together) or **Independent Zoom** (zoom Base and Compare separately with per-pane controls).
- **Real-Time Live File Watcher**:
  - Streams local filesystem events over SSE (`GET /api/events`). Saving a file in Word, Excel, or PowerPoint immediately updates the Web UI status and active diff.
- **Automatic Office Lock-File Ignoring**:
  - Automatically ignores `~$*`, `.~lock.*#`, `*.tmp`, `Thumbs.db`, and `.DS_Store` in `.git/info/exclude`, `.gitignore`, status views, staging, and the live file watcher.
- **Multi-Project Switcher**:
  - Register, open, create, or clone multiple document repositories and switch between them in one click from the top bar (persisted in `~/.docgit/projects.json`).
- **Light & Dark Theme**:
  - Built-in Light / Dark theme toggle in the top toolbar (persisted in `localStorage` and respects OS preference).
- **Real Git Remotes & Related Document Groups**:
  - Full Git workflow (`init`, `add`, `commit`, `branch`, `checkout`, `restore`, `remote`, `fetch`, `pull`, `push`).
  - **Fetch & Preview Before Pulling**: Fetch incoming remote updates and inspect visual/text diffs (`HEAD` vs `origin/main`) before merging.
  - **Related Document Groups** (`.docgit.json`): Group linked files (e.g., launch plan `.docx` + forecast `.xlsx` + deck `.pptx`) for filtering and staging together.
  - **Terminal `git diff` Integration**: `docgit init` configures `.gitattributes` and `diff.docgit.textconv` so even plain `git diff` renders readable document diffs.

---

## Supported Document Formats

| Category | Extensions | Capabilities |
|---|---|---|
| **Word & Rich Text** | `.docx`, `.odt`, `.rtf` | Visual Page diff (LibreOffice / Word), Formatted HTML diff with tables & images (`.docx`), Side-by-Side & In-Line word diff, heading navigation |
| **PDF** | `.pdf` | Native Visual Page diff (PyMuPDF), Redline Overlay, Wipe Slider, page-by-page text diff & jump navigation |
| **Spreadsheets** | `.xlsx`, `.xlsm`, `.ods`, `.csv`, `.tsv` | Visual Page diff (auto-Landscape for wide sheets), interactive **Sheet Grid** diff (Side-by-Side & In-Line `old → new`), sheet tabs, independent/synced zoom |
| **Presentations** | `.pptx`, `.odp` | Visual Page diff (LibreOffice / PowerPoint), slide-by-slide titles, tables & speaker notes diff |
| **Plain & Structured Text** | `.md`, `.txt`, `.json`, `.yaml`, `.yml`, `.xml`, `.html`, `.rst`, `.ini`, `.toml`, `.log` | Side-by-Side & In-Line word-level diff |

---

## Prerequisites

- **Python 3.10+**
- **Git** (`git` on `PATH`)
- **Node.js 18+ & npm** (to build the React frontend)
- **Optional (for pixel-perfect Visual Page rendering of Office files)**:
  - **LibreOffice** (`soffice` on `PATH`, default install location, or set `DOCGIT_SOFFICE_PATH`), **or**
  - **Microsoft Office** (Word / Excel / PowerPoint on Windows — detected automatically as fallback)
  - *(PDF visual rendering via PyMuPDF and `.docx` Formatted HTML / `.xlsx` Sheet Grid diffs work out of the box with zero external Office suite required.)*

---

## Installation & Quick Start

### 1. Clone & Set Up Python Environment

**Windows (PowerShell):**
```powershell
git clone https://github.com/tunahanozkezer/doc-git.git
cd doc-git
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

**macOS / Linux:**
```bash
git clone https://github.com/tunahanozkezer/doc-git.git
cd doc-git
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Build the Web UI

```bash
cd frontend
npm install
npm run build
cd ..
```
*(This compiles the React app into `docgit/static/`, which is served directly by `docgit ui`.)*

### 3. Try the Interactive Demo Workspace

Generate sample `.docx` (with an embedded chart picture & styled table), `.xlsx`, `.pdf`, `.pptx`, and `.md` files across multiple commits plus a local bare Git remote with an incoming collaborator commit ready to fetch:

```bash
# Windows: .\.venv\Scripts\docgit.exe demo
docgit demo
docgit ui --repo ./demo-workspace/launch-docs
```

Open **http://127.0.0.1:8877** in your browser (override the port anytime with `--port 9090`).

### 4. Build Standalone Desktop Apps & OS Setup Installers

Package DocGit as a standalone, low-resource desktop application and native installer for **Windows**, **macOS**, and **Linux** (no Python or Node.js required on the target machine):

```powershell
# Install PyInstaller + pywebview + Pillow once
.\.venv\Scripts\python.exe -m pip install -e ".[packaging]"

# Windows only: install Inno Setup 6 once to compile Setup.exe
winget install --id JRSoftware.InnoSetup --exact

# Unified cross-platform release builder (Windows / macOS / Linux -> dist/release/)
.\.venv\Scripts\python.exe build_release.py

# Windows-only helper flags:
.\.venv\Scripts\python.exe build_windows.py                  # Full Windows build + Setup.exe
.\.venv\Scripts\python.exe build_windows.py --skip-app       # Rebuild Setup.exe from existing dist\DocGit
.\.venv\Scripts\python.exe build_windows.py --skip-installer # Portable dist\DocGit\DocGit.exe only
```

#### Automated Multi-OS Releases (GitHub Actions)

Prebuilt setups for **Windows** (`.exe` + portable `.zip`), **macOS Apple Silicon & Intel** (`.dmg`), and **Linux** (`.deb` + universal `.tar.gz` with `install.sh`) are built automatically by [`.github/workflows/release.yml`](.github/workflows/release.yml) and attached to **GitHub Releases** whenever a version tag is pushed:

```bash
git tag v0.1.0
git push origin v0.1.0
```

- Opens in a **native OS desktop window** (Windows Edge WebView2, macOS WKWebView, Linux GTK/Qt WebView with Chromium App-mode fallback — no bundled Electron/Chromium bloat).
- Automatically stops the local server when you close the window (zero idle background RAM/CPU).
- Uses **streaming page-by-page visual rendering** with MuPDF cache trimming, bounded LRU temp disk cache (200 MB cap), single-instance protection, and native OS folder browsing.

---

## CLI Command Reference

```bash
# Initialize any folder as a DocGit repository (sets up Git, .gitattributes, and ~$ ignore rules)
docgit init ./my-docs

# Launch the local Web App (default port 8877)
docgit ui --repo ./my-docs --port 8877

# Check modified, staged, and untracked documents + ahead/behind sync status
docgit status

# View document diffs directly in your terminal
docgit diff Q4_Launch_Plan.docx --mode side-by-side
docgit diff Q4_Launch_Plan.docx --mode inline --only-changes

# Stage & commit document snapshots
docgit add .
docgit commit -m "Update Q4 budget forecast and launch plan"

# Manage Git remotes (GitHub, GitLab, SSH, or local bare repo)
docgit remote add origin https://github.com/your-org/docs-repo.git
docgit remote init-bare                    # Spin up a local bare remote for offline testing
docgit remote list

# Push, Fetch (with incoming change preview), and Pull
docgit push origin main
docgit fetch origin
docgit diff Enterprise_SLA.pdf --base HEAD --compare origin/main --mode side-by-side
docgit pull origin main

# View commit history & restore a previous version of any document
docgit log Enterprise_SLA.pdf
docgit restore Q4_Launch_Plan.docx --ref HEAD~1
```

---

## Project Structure

```text
doc-git/
├── docgit/
│   ├── cli.py              # Typer + Rich CLI entrypoint (`docgit`)
│   ├── server.py           # FastAPI REST API, SSE live watcher, static SPA hosting
│   ├── git_engine.py       # Git CLI wrapper, staging, remotes, ~$ lock-file exclusion
│   ├── extractors.py       # Extractors for .docx, .pdf, .xlsx, .pptx, .odt/.ods/.odp, .csv, .rtf
│   ├── diff_engine.py      # Side-by-side, word-level inline, and spreadsheet cell diff engine
│   ├── visual_renderer.py  # LibreOffice / MS Office -> PDF -> PyMuPDF visual diff & overlay engine
│   ├── rich_html.py        # Pure-Python formatted HTML diff for .docx (tables & embedded images)
│   ├── projects.py         # Persistent multi-project registry (~/.docgit/projects.json)
│   ├── textconv.py         # Git `diff.docgit.textconv` driver for terminal `git diff`
│   └── demo.py             # Interactive demo repository & bare remote generator
├── frontend/               # React 18 + TypeScript + Vite + Tailwind CSS Web UI
│   └── src/
│       ├── App.tsx
│       ├── api.ts
│       ├── types.ts
│       └── components/
│           ├── DiffViewer.tsx       # Unified diff viewer (Visual / Formatted / Sheet Grid / Text)
│           ├── VisualDiffPane.tsx   # Page diff, Redline Overlay, Wipe Slider, Sync/Independent Zoom
│           ├── ProjectSwitcher.tsx  # Multi-project dropdown switcher
│           ├── SyncPanel.tsx        # Remotes, Fetch/Pull/Push & incoming change preview
│           ├── HistoryView.tsx      # Commit timeline with per-file diff links
│           ├── RepoModal.tsx        # Open, create, clone, or launch demo project
│           ├── GroupsModal.tsx      # Manage related document groups
│           └── FileBadge.tsx        # Format icons & Git status pills
├── tests/
│   └── test_docgit.py      # Automated pytest suite
├── pyproject.toml
├── LICENSE
└── README.md
```

---

## Development & Testing

### Run Backend Tests
```bash
# Windows: .\.venv\Scripts\python.exe -m pytest -v
pytest -v
```

### Run Frontend Dev Server (with hot reload)
In terminal 1 (backend API on port `8877`):
```bash
docgit ui --repo ./demo-workspace/launch-docs --no-open
```
In terminal 2 (Vite dev server proxying `/api` to `127.0.0.1:8877`):
```bash
cd frontend
npm run dev
```

---

## License

MIT — see [LICENSE](LICENSE).
