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
  staged_status?: 'modified' | 'added' | 'deleted' | 'renamed' | null
  unstaged_status?: 'modified' | 'untracked' | 'deleted' | null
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
  is_head?: boolean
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
  head_hash?: string | null
  is_detached?: boolean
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

export type RevertTarget =
  | { kind: 'sheet_cell'; sheet: string; row: number; col: string }
  | { kind: 'sheet_row'; sheet: string; row: number }
  | {
      kind: 'docx_block'
      action: 'modified' | 'add' | 'del'
      base_body_index?: number | null
      compare_body_index?: number | null
      insert_before_compare_body_index?: number | null
      insert_before_base_body_index?: number | null
      block_kind?: string
    }
  | {
      kind: 'docx_table_cell'
      base_body_index: number
      compare_body_index: number
      row_index: number
      col_index: number
    }
  | {
      kind: 'docx_table_row'
      base_body_index: number
      compare_body_index: number
      row_index: number
    }
  | {
      kind: 'docx_word'
      base_body_index: number
      compare_body_index: number
      op_indices: number[]
      block_kind?: string
    }
  | {
      kind: 'pptx_item'
      action: 'modified' | 'add' | 'del'
      item_kind: 'title' | 'shape_para' | 'table_row' | 'notes'
      slide_index?: number | null
      shape_index?: number | null
      para_index?: number | null
      row_index?: number | null
      base_slide_index?: number | null
      base_shape_index?: number | null
      base_para_index?: number | null
      base_row_index?: number | null
    }
  | {
      kind: 'text_line'
      action: 'modified' | 'add' | 'del'
      left_line?: number | null
      right_line?: number | null
      insert_before_right_line?: number | null
      insert_before_left_line?: number | null
    }
  | {
      kind: 'text_word'
      left_line: number
      right_line: number
      op_index: number
    }
  | {
      kind: 'text_hunk'
      base_start: number
      base_end: number
      compare_start: number
      compare_end: number
    }
  | {
      kind: 'pdf_page'
      action: 'modified' | 'added' | 'deleted'
      page_index: number
    }
  | {
      kind: 'pdf_region'
      page_index: number
      rect: [number, number, number, number]
      label?: string
    }
  | {
      kind: 'batch'
      targets: RevertTarget[]
      label?: string
    }

export interface TextSpan {
  kind: 'equal' | 'add' | 'del'
  text: string
  op_index?: number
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
  revert_target?: RevertTarget | null
  hunk_revert_target?: RevertTarget | null
}

export interface InlineRow {
  index: number
  status: 'equal' | 'add' | 'del' | 'modified'
  left_line: number | null
  right_line: number | null
  text: string
  old_text?: string
  spans: TextSpan[]
  revert_target?: RevertTarget | null
  hunk_revert_target?: RevertTarget | null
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
  can_partial_revert?: boolean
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

export interface VisualRegionDiff {
  id: string
  index: number
  bbox: [number, number, number, number]
  x_pct: number
  y_pct: number
  w_pct: number
  h_pct: number
  side?: 'both' | 'base' | 'compare'
  base_bbox?: [number, number, number, number]
  base_x_pct?: number
  base_y_pct?: number
  base_w_pct?: number
  base_h_pct?: number
  label: string
  kind: string
  revert_target?: RevertTarget | null
}

export interface VisualPageDiff {
  page: number
  status: 'equal' | 'modified' | 'added' | 'deleted'
  has_changes: boolean
  changed_percent: number
  region_count: number
  width: number
  height: number
  spacer_count?: number
  base_exists: boolean
  compare_exists: boolean
  regions?: VisualRegionDiff[]
  page_revert_target?: RevertTarget | null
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
  can_visual_discard?: boolean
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

export interface RichTableCellDiff {
  col_index: number
  status: 'equal' | 'add' | 'del' | 'modified'
  old_text: string
  new_text: string
  old_bg: string | null
  new_bg: string | null
  left_html: string
  right_html: string
  inline_html: string
  revert_target?: RevertTarget | null
}

export interface RichTableRowDiff {
  row_index: number
  is_header: boolean
  status: 'equal' | 'add' | 'del' | 'modified'
  revert_target?: RevertTarget | null
  cells: RichTableCellDiff[]
}

export interface RichTableDiff {
  base_body_index: number
  compare_body_index: number
  rows: RichTableRowDiff[]
}

export interface RichHtmlBlock {
  index: number
  status: 'equal' | 'add' | 'del' | 'modified'
  kind: 'heading' | 'paragraph' | 'table' | 'image'
  left_html: string
  right_html: string
  inline_html: string
  revert_target?: RevertTarget | null
  table_diff?: RichTableDiff | null
  word_spans?: {
    tag: string
    level?: number | null
    bullet?: boolean
    left_spans: TextSpan[]
    right_spans: TextSpan[]
    inline_spans: TextSpan[]
  } | null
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

export interface CompareSessionResponse {
  session_id: string
  base_name: string
  compare_name: string
  base_size: number
  compare_size: number
  diff: DiffPayload
}
