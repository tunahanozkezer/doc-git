# Changelog

All notable changes to **DocGit** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-31

### Added
- **Vertical Alignment Spacers in Visual Page Diffs**: When one document has added/removed lines, paragraphs, or vertically expanded table rows while subsequent content still matches, DocGit automatically inserts styled alignment spacers on the shorter side so matching lines and rows stay aligned horizontally side-by-side.
  - Spacers are clearly distinguished from white page margins and red/green change boxes with a cool slate-blue tint (`#ebf1f8`), 45° diagonal hatching, dashed top/bottom borders, a left slate accent stripe, and a centered `↕ Aligned gap` indicator pill.
  - Cuts are computed monotonically from matched text lines, table rows, and embedded images and never slice through glyphs or cell interiors; trailing empty margins are kept clean without false spacers.
  - Added an `N aligned gap(s)` visual legend badge to page headers in Side-by-Side Visual Page mode whenever alignment spacers are active.
- **Collision-Free Deleted Blocks in In-Line Redline Overlay**: Because vertical alignment creates a dedicated aligned slot opposite deleted sections, removed clauses and paragraphs now render cleanly in crimson directly in place on the In-Line Redline Overlay without overlapping subsequent text.

### Changed
- Preserved raw PDF clip coordinates (`raw_base_box` / `raw_comp_box`) in `VisualTargetResolver` while mapping interactive `Stage`/`Discard` region overlays and highlight boxes to aligned canvas coordinates, and bumped the visual render cache key to `:v8`.

## [0.2.0] - 2026-12-30

### Added
- **Standalone Quick Compare Module (No Git Required)**: Upload or drag-and-drop any two documents (e.g., `v1` and `v2`) directly into the dedicated **Quick Compare** workspace to compare them side-by-side or in-line without adding them to Git or touching the active repository.
  - Supports **Visual Page**, **Formatted** (`.docx`), **Sheet Grid** (`.xlsx`/`.csv`/`.ods`), and **Text** diff modes, including cross-format visual comparisons (e.g., `.docx` vs `.pdf`).
  - Includes one-click Base/Compare swap (`⇄`), two-file simultaneous drag-and-drop with natural `v1`/`v2` ordering, and ephemeral in-memory session cleanup.
- **Layout-Shift-Aware Visual Diff Engine (`docgit/visual_layout_diff.py`)**: Detects vertical reflow in spreadsheets, tables, and multi-line documents (e.g., when wrapped text expands row heights or rows are inserted/deleted) and highlights only the genuinely changed cells, rows, text lines, fills, and embedded images at each version's exact coordinates—eliminating false full-table red/green highlights and double-vision inline overlays.
- **Smart Page Scrolling & Scroll Lock**:
  - Automatic seamless boundary scroll handoff: reaching the top or bottom of a zoomed/tall page or spreadsheet pane smoothly continues scrolling the outer document without getting trapped.
  - **`Shift + Scroll`** shortcut to scroll the outer document directly from anywhere over a page pane (including Windows/Chromium `Shift+Wheel` horizontal translation).
  - **`Scroll: Auto` / `Scroll: All Pages`** toolbar lock button in Visual Page mode.
- **Automatic GET Retry & Visual Diff Retry Button**: Automatically retries transient localhost socket resets on `GET` requests and adds a one-click **Retry** button on visual rendering errors.

### Fixed
- **Subpixel Anti-Aliasing / Kerning False Positives**: Added a symmetric 3×3 morphological envelope filter to visual pixel diffing so tiny subpixel (<0.2 px) justified-text kerning drifts between Word PDF exports no longer create false diff highlights on unchanged pages, while preserving single-character edits and subtle pastel fill changes.
- **Microsoft Word & Office Batch COM PDF Export on Windows**: Fixed PowerShell 5.1 `ref Object` parameter conversion errors in `Word.Application.Documents.Open` / `Close` / `Quit` and fixed PowerShell 5.1 JSON array wrapping when exporting 2+ Office documents in a single batch.
- **Spreadsheet Added-Row Target Resolution**: Improved `VisualTargetResolver` so newly added rows sharing common column values resolve cleanly to individual `sheet_row` targets instead of mixing cells across rows.
- **Localhost Keep-Alive Stability & Upgrade Cache Freshness**:
  - Increased Uvicorn `timeout_keep_alive` (`15s -> 65s`) and `limit_concurrency` (`32 -> 128`) in the desktop server to prevent transient `Failed to fetch` errors.
  - Added `Cache-Control: no-store` for `index.html`, version-hashed WebView2 launch URLs, and `[InstallDelete]` cleanup for stale static assets in the Windows installer so app upgrades always display the latest UI immediately.

## [0.1.0] - 2026-12-28

### Added
- Initial cross-platform desktop release of **DocGit** (Windows, macOS arm64/x64, Linux x64) with Git-backed document version control for `.docx`, `.pdf`, `.xlsx`, `.pptx`, `.odt`, `.ods`, `.odp`, `.rtf`, `.csv`, and text/markup files.
- Full-fidelity **Visual Page**, **Formatted HTML** (`.docx`), **Sheet Grid** (`.xlsx`/`.csv`), and **Text** Side-by-Side / In-Line diffs.
- Granular per-change partial stage, unstage, and discard/revert across spreadsheets, Word documents, PowerPoint slides, PDFs, and text files.
- Multi-project switcher, branch/commit graph history, commit amend, force push, and automated GitHub Releases CI/CD.
