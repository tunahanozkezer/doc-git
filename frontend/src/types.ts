export type FileCategory = 'word' | 'pdf' | 'spreadsheet' | 'presentation' | 'text' | 'binary'

export interface ChangeItem {
  path: string
  name: string
  extension: string
  category: FileCategory
  supported: boolean
  index_status: string
  worktree_status: string
  status: 'modified' | 'added' | 'untracked' | 'deleted' | 'renamed'
  staged: boolean
  unstaged: boolean
  size_bytes: number
  is_meta: boolean
}

export interface TrackedFile {
  path: string
  name: string
  extension: string
  category: FileCategory
  supported: boolean
  tracked: boolean
  status: string
  staged: boolean
  size_bytes: number
  modified_at: number
}

export interface RemoteInfo {
  name: string
  fetch_url: string
  push_url: string
}

export interface BranchInfo {
  name: string
  is_remote: boolean
  current: boolean
}

export interface DocumentGroup {
  id: string
  name: string
  description: string
  files: string[]
}

export interface CommitFile {
  status: string
  path: string
  name: string
  category: FileCategory
}

export interface CommitInfo {
  hash: string
  short_hash: string
  author: string
  email: string
  date: string
  message: string
  refs: string[]
  parents: string[]
  parent: string | null
  files: CommitFile[]
}

export interface IncomingInfo {
  remote_ref: string | null
  commits: CommitInfo[]
  files: CommitFile[]
}

export interface RepoStatus {
  is_git_repo: boolean
  path: string
  name?: string
  branch: string
  has_commits: boolean
  upstream: string | null
  ahead: number
  behind: number
  changes: ChangeItem[]
  files: TrackedFile[]
  remotes: RemoteInfo[]
  branches: BranchInfo[]
  groups: DocumentGroup[]
  incoming?: IncomingInfo
}

export interface TextSpan {
  kind: 'equal' | 'add' | 'del'
  text: string
}

export interface SideBySideRow {
  index: number
  status: 'equal' | 'add' | 'del' | 'modified'
  left_line: number | null
  right_line: number | null
  left_text: string
  right_text: string
  left_spans: TextSpan[]
  right_spans: TextSpan[]
}

export interface InlineRow {
  index: number
  status: 'equal' | 'add' | 'del' | 'modified'
  left_line: number | null
  right_line: number | null
  text: string
  old_text?: string
  spans: TextSpan[]
}

export interface DiffSectionNav {
  id: string
  title: string
  kind: string
  row_index: number
  has_changes: boolean
}

export interface SheetCellDiff {
  col: string
  old_value: string
  new_value: string
  status: 'equal' | 'add' | 'del' | 'modified'
}

export interface SheetRowDiff {
  row_number: number
  status: 'equal' | 'add' | 'del' | 'modified'
  cells: SheetCellDiff[]
}

export interface SheetDiff {
  name: string
  status: 'equal' | 'add' | 'del' | 'modified'
  columns: string[]
  rows: SheetRowDiff[]
  stats: {
    added_cells: number
    removed_cells: number
    modified_cells: number
    changed_rows: number
    total_rows: number
  }
}

export interface DiffPayload {
  filename: string
  extension: string
  category: FileCategory
  base_label: string
  compare_label: string
  base_metadata: Record<string, unknown>
  compare_metadata: Record<string, unknown>
  base_exists: boolean
  compare_exists: boolean
  is_binary_only: boolean
  is_identical: boolean
  stats: {
    additions: number
    deletions: number
    modifications: number
    unchanged: number
    total_changes: number
  }
  sections: DiffSectionNav[]
  side_by_side: SideBySideRow[]
  inline: InlineRow[]
  sheet_diffs: SheetDiff[] | null
}

export interface VisualPageDiff {
  page: number
  status: 'equal' | 'modified' | 'added' | 'deleted'
  has_changes: boolean
  changed_percent: number
  region_count: number
  width: number
  height: number
  base_exists: boolean
  compare_exists: boolean
  urls: {
    base_clean: string
    compare_clean: string
    base_diff: string
    compare_diff: string
    inline_overlay: string
  }
}

export interface VisualDiffPayload {
  available: boolean
  reason?: string
  cache_key?: string
  filename?: string
  engine?: string
  engines?: {
    pymupdf: boolean
    libreoffice: string | null
    ms_office: { word: boolean; excel: boolean; powerpoint: boolean }
    can_render_pdf: boolean
    can_render_office: boolean
  }
  base_label?: string
  compare_label?: string
  base_page_count?: number
  compare_page_count?: number
  total_pages?: number
  changed_pages?: number
  pages: VisualPageDiff[]
}

export interface RichHtmlBlock {
  index: number
  status: 'equal' | 'add' | 'del' | 'modified'
  kind: 'heading' | 'paragraph' | 'table' | 'image'
  left_html: string
  right_html: string
  inline_html: string
}

export interface RichHtmlDiffPayload {
  available: boolean
  filename?: string
  blocks: RichHtmlBlock[]
}

export interface ProjectInfo {
  id: string
  name: string
  path: string
  color: string
  last_opened: number
  exists: boolean
  is_git_repo: boolean
  branch: string
  changes_count: number
  active: boolean
}
