import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowLeftRight,
  CheckCircle2,
  Columns2,
  Download,
  Filter,
  Loader2,
  Minus,
  Plus,
  RotateCcw,
  Rows3,
  Search,
  Table2,
  FileText,
  AlertCircle,
  Eye,
  LayoutTemplate,
  Link2,
  Unlink2,
  ZoomIn,
  ZoomOut,
  Maximize2,
} from 'lucide-react'
import { api } from '../api'
import type {
  CommitInfo,
  DiffPayload,
  RevertTarget,
  RichHtmlDiffPayload,
  RichTableDiff,
  SheetDiff,
  TextSpan,
  VisualDiffPayload,
} from '../types'
import { FileCategoryIcon, formatBytes } from './FileBadge'
import { VisualDiffPane } from './VisualDiffPane'
import type { ConfirmOptions } from './ConfirmModal'

interface DiffViewerProps {
  filePath: string
  baseRef: string
  compareRef: string
  commits: CommitInfo[]
  remoteRefs: string[]
  refreshToken: number
  onChangeRefs: (base: string, compare: string) => void
  onRestoreVersion: (path: string, ref: string) => Promise<void>
  onRevertChange: (path: string, base: string, target: RevertTarget) => Promise<void>
  onStageChange?: (path: string, target: RevertTarget) => Promise<void>
  onUnstageChange?: (path: string, target: RevertTarget) => Promise<void>
  onConfirm: (options: ConfirmOptions) => Promise<boolean>
}

type StageActionMode = 'stage' | 'unstage' | null

type ContentMode = 'visual' | 'formatted' | 'grid' | 'text'

export const VISUAL_EXTENSIONS = new Set([
  '.pdf',
  '.docx',
  '.doc',
  '.xlsx',
  '.xlsm',
  '.xls',
  '.pptx',
  '.ppt',
  '.odt',
  '.ods',
  '.odp',
  '.rtf',
])

interface WordSpanActions {
  stageMode: StageActionMode
  canRevert: boolean
  busy: boolean
  activeOp: number | null
  onSelectOp: (opIndex: number | null) => void
  onStageWord: (opIndex: number) => void
  onRevertWord: (opIndex: number) => void
}

export function SpanList({
  spans,
  mode,
  wordActions,
}: {
  spans: TextSpan[]
  mode: 'left' | 'right' | 'inline'
  wordActions?: WordSpanActions
}) {
  const interactive = Boolean(wordActions && (wordActions.stageMode || wordActions.canRevert))
  const seenOpButtons = new Set<number>()

  return (
    <>
      {spans.map((sp, i) => {
        if (sp.kind === 'equal') {
          return <span key={i}>{sp.text}</span>
        }
        const opIdx = sp.op_index
        const canActOnWord = interactive && typeof opIdx === 'number'
        const isSelected = canActOnWord && wordActions?.activeOp === opIdx
        const showInlinePopover = isSelected && !seenOpButtons.has(opIdx!)
        if (showInlinePopover && typeof opIdx === 'number') {
          seenOpButtons.add(opIdx)
        }

        const baseCls =
          sp.kind === 'del'
            ? mode === 'inline'
              ? 'bg-rose-100 dark:bg-rose-950/80 text-rose-900 dark:text-rose-200 line-through decoration-rose-500 rounded px-0.5'
              : 'bg-rose-200/90 dark:bg-rose-900/70 text-rose-950 dark:text-rose-100 rounded px-0.5 font-medium'
            : mode === 'inline'
              ? 'bg-emerald-100 dark:bg-emerald-950/80 text-emerald-950 dark:text-emerald-200 font-medium underline decoration-emerald-400 decoration-2 underline-offset-2 rounded px-0.5'
              : 'bg-emerald-200/90 dark:bg-emerald-900/70 text-emerald-950 dark:text-emerald-100 rounded px-0.5 font-medium'

        return (
          <span key={i} className="inline">
            <span
              onClick={
                canActOnWord
                  ? (e) => {
                      e.stopPropagation()
                      wordActions!.onSelectOp(isSelected ? null : opIdx!)
                    }
                  : undefined
              }
              className={`${baseCls} ${
                canActOnWord
                  ? 'cursor-pointer hover:ring-2 hover:ring-indigo-400/80 transition'
                  : ''
              } ${isSelected ? 'ring-2 ring-indigo-500' : ''}`}
              title={
                canActOnWord
                  ? wordActions?.stageMode === 'unstage'
                    ? 'Click to unstage just this word'
                    : 'Click to stage or revert just this word'
                  : undefined
              }
            >
              {sp.text}
            </span>
            {showInlinePopover && wordActions && typeof opIdx === 'number' && (
              <span
                onClick={(e) => e.stopPropagation()}
                className="inline-flex items-center gap-1 ml-1 px-1 py-0.5 rounded-md bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-600 shadow-md align-middle select-none"
              >
                {wordActions.stageMode === 'stage' && (
                  <button
                    type="button"
                    disabled={wordActions.busy}
                    onClick={() => {
                      wordActions.onSelectOp(null)
                      wordActions.onStageWord(opIdx)
                    }}
                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-semibold bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-50"
                    title="Stage only this word change"
                  >
                    <Plus className="w-2.5 h-2.5" />
                    Stage word
                  </button>
                )}
                {wordActions.stageMode === 'unstage' && (
                  <button
                    type="button"
                    disabled={wordActions.busy}
                    onClick={() => {
                      wordActions.onSelectOp(null)
                      wordActions.onStageWord(opIdx)
                    }}
                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-600 hover:bg-amber-700 text-white disabled:opacity-50"
                    title="Unstage only this word change"
                  >
                    <Minus className="w-2.5 h-2.5" />
                    Unstage word
                  </button>
                )}
                {wordActions.canRevert && (
                  <button
                    type="button"
                    disabled={wordActions.busy}
                    onClick={() => {
                      wordActions.onSelectOp(null)
                      wordActions.onRevertWord(opIdx)
                    }}
                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-semibold border border-rose-300 dark:border-rose-700 bg-rose-50 dark:bg-rose-950 text-rose-700 dark:text-rose-200 hover:bg-rose-100 disabled:opacity-50"
                    title="Discard only this word change"
                  >
                    <RotateCcw className="w-2.5 h-2.5" />
                    Revert
                  </button>
                )}
              </span>
            )}
          </span>
        )
      })}
    </>
  )
}

export function DiffViewer({
  filePath,
  baseRef,
  compareRef,
  commits,
  remoteRefs,
  refreshToken,
  onChangeRefs,
  onRestoreVersion,
  onRevertChange,
  onStageChange,
  onUnstageChange,
  onConfirm,
}: DiffViewerProps) {
  const [diff, setDiff] = useState<DiffPayload | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [visual, setVisual] = useState<VisualDiffPayload | null>(null)
  const [visualLoading, setVisualLoading] = useState(false)
  const [visualError, setVisualError] = useState<string | null>(null)
  const [visualRetryToken, setVisualRetryToken] = useState(0)

  const [richHtml, setRichHtml] = useState<RichHtmlDiffPayload | null>(null)
  const [richLoading, setRichLoading] = useState(false)

  const [viewMode, setViewMode] = useState<'side-by-side' | 'inline'>('side-by-side')
  const [contentMode, setContentMode] = useState<ContentMode>('visual')
  const [onlyChanges, setOnlyChanges] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [activeSheet, setActiveSheet] = useState<string>('')
  const [restoring, setRestoring] = useState(false)
  const [revertingKey, setRevertingKey] = useState<string | null>(null)
  const [activeWordSelection, setActiveWordSelection] = useState<{ row: number; op: number } | null>(null)

  const rowRefs = useRef<Record<number, HTMLElement | null>>({})

  const ext = useMemo(() => {
    const idx = filePath.lastIndexOf('.')
    return idx >= 0 ? filePath.slice(idx).toLowerCase() : ''
  }, [filePath])

  const supportsVisual = VISUAL_EXTENSIONS.has(ext)
  const supportsFormattedHtml = ext === '.docx'

  const prevFileKeyRef = useRef<string>('')
  const prevFilePathRef = useRef<string>('')

  useEffect(() => {
    let cancelled = false
    const fileKey = `${filePath}::${baseRef}::${compareRef}`
    const isSameSelection = prevFileKeyRef.current === fileKey
    const isSameFile = prevFilePathRef.current === filePath
    prevFileKeyRef.current = fileKey
    prevFilePathRef.current = filePath
    setActiveWordSelection(null)

    if (!isSameSelection) {
      setLoading(true)
      setVisual(null)
      setVisualError(null)
      setRichHtml(null)

      if (!isSameFile) {
        if (VISUAL_EXTENSIONS.has(ext)) {
          setContentMode('visual')
        } else if (ext === '.csv' || ext === '.tsv') {
          setContentMode('grid')
        } else {
          setContentMode('text')
        }
      }
    }
    setError(null)

    api
      .getDiff(filePath, baseRef, compareRef)
      .then((payload) => {
        if (cancelled) return
        setDiff(payload)
        if (!isSameSelection && payload.sheet_diffs && payload.sheet_diffs.length > 0) {
          const firstChanged = payload.sheet_diffs.find((s) => s.status !== 'equal')
          setActiveSheet((firstChanged ?? payload.sheet_diffs[0]).name)
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [filePath, baseRef, compareRef, ext, refreshToken])

  useEffect(() => {
    if (contentMode !== 'visual' || !supportsVisual) return
    let cancelled = false
    setVisualLoading(true)
    setVisualError(null)
    api
      .getVisualDiff(filePath, baseRef, compareRef)
      .then((payload) => {
        if (cancelled) return
        setVisual(payload)
        if (!payload.available) {
          if (supportsFormattedHtml) setContentMode('formatted')
          else if (diff?.sheet_diffs && diff.sheet_diffs.length > 0) setContentMode('grid')
        }
      })
      .catch((err) => {
        if (!cancelled) setVisualError(err instanceof Error ? err.message : String(err))
      })
      .finally(() => {
        if (!cancelled) setVisualLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [contentMode, supportsVisual, supportsFormattedHtml, filePath, baseRef, compareRef, refreshToken, visualRetryToken])

  useEffect(() => {
    if (contentMode !== 'formatted' || !supportsFormattedHtml) return
    let cancelled = false
    setRichLoading(true)
    api
      .getRichHtmlDiff(filePath, baseRef, compareRef)
      .then((payload) => {
        if (!cancelled) setRichHtml(payload)
      })
      .catch(() => {
        if (!cancelled) setRichHtml({ available: false, blocks: [] })
      })
      .finally(() => {
        if (!cancelled) setRichLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [contentMode, supportsFormattedHtml, filePath, baseRef, compareRef, refreshToken])

  const refOptions = useMemo(() => {
    const opts: { value: string; label: string }[] = [
      { value: 'WORKING', label: 'Working Tree (Current)' },
      { value: 'STAGED', label: 'Staged (Index)' },
      { value: 'HEAD', label: 'HEAD (Latest Commit)' },
      { value: 'EMPTY', label: 'Empty (New Document)' },
    ]
    remoteRefs.forEach((r) => {
      opts.push({ value: r, label: `Remote: ${r}` })
    })
    commits.forEach((c) => {
      opts.push({
        value: c.hash,
        label: `${c.short_hash} — ${c.message.slice(0, 48)}${c.message.length > 48 ? '…' : ''}`,
      })
    })
    return opts
  }, [commits, remoteRefs])

  const hasSheetDiffs = Boolean(diff?.sheet_diffs && diff.sheet_diffs.length > 0)

  const filteredSideBySide = useMemo(() => {
    if (!diff) return []
    const q = searchQuery.trim().toLowerCase()
    return diff.side_by_side.filter((row) => {
      if (onlyChanges && row.status === 'equal') return false
      if (q && !row.left_text.toLowerCase().includes(q) && !row.right_text.toLowerCase().includes(q)) {
        return false
      }
      return true
    })
  }, [diff, onlyChanges, searchQuery])

  const filteredInline = useMemo(() => {
    if (!diff) return []
    const q = searchQuery.trim().toLowerCase()
    return diff.inline.filter((row) => {
      if (onlyChanges && row.status === 'equal') return false
      if (
        q &&
        !row.text.toLowerCase().includes(q) &&
        !(row.old_text ?? '').toLowerCase().includes(q)
      ) {
        return false
      }
      return true
    })
  }, [diff, onlyChanges, searchQuery])

  const currentSheet: SheetDiff | undefined = useMemo(() => {
    if (!diff?.sheet_diffs) return undefined
    return diff.sheet_diffs.find((s) => s.name === activeSheet) ?? diff.sheet_diffs[0]
  }, [diff, activeSheet])

  const scrollToRow = (idx: number) => {
    const el = rowRefs.current[idx]
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const handleRestore = async (ref: string) => {
    const ok = await onConfirm({
      title: 'Restore Previous Version',
      message: `Restore "${filePath}" in your working folder to version "${ref}"?`,
      detail: 'Your current uncommitted edits to this document will be replaced with the selected version.',
      confirmLabel: 'Restore Version',
      danger: true,
    })
    if (!ok) return
    setRestoring(true)
    try {
      await onRestoreVersion(filePath, ref)
    } finally {
      setRestoring(false)
    }
  }

  const triggerDownload = (url: string) => {
    const link = document.createElement('a')
    link.href = url
    link.download = ''
    document.body.appendChild(link)
    link.click()
    link.remove()
  }

  const isUnstagedView = compareRef === 'WORKING' && baseRef !== 'WORKING'
  const isStagedView = compareRef === 'STAGED' && (baseRef === 'HEAD' || baseRef === 'EMPTY')
  const supportsGranular = Boolean(diff?.can_partial_revert || visual?.can_visual_discard)
  const hasCompareContent = Boolean(diff?.compare_exists || (visual?.compare_page_count ?? 0) > 0)
  const isTextOrDelimited = diff?.category === 'text' || ext === '.csv' || ext === '.tsv'

  const canPartialRevert = Boolean(supportsGranular && isUnstagedView && hasCompareContent)

  const stageActionMode: StageActionMode = useMemo(() => {
    if (!supportsGranular) return null
    if (isUnstagedView && onStageChange && hasCompareContent) {
      // Untracked binary Office/PDF files must be staged once as a whole before partial staging
      if (baseRef === 'EMPTY' && !isTextOrDelimited) return null
      return 'stage'
    }
    if (isStagedView && onUnstageChange && hasCompareContent) {
      return 'unstage'
    }
    return null
  }, [supportsGranular, isUnstagedView, isStagedView, onStageChange, onUnstageChange, hasCompareContent, baseRef, isTextOrDelimited])

  const handlePartialRevert = async (key: string, target: RevertTarget) => {
    if (!canPartialRevert || revertingKey) return
    setRevertingKey(key)
    try {
      await onRevertChange(filePath, baseRef, target)
    } finally {
      setRevertingKey(null)
    }
  }

  const handleStageAction = async (key: string, target: RevertTarget) => {
    if (!stageActionMode || revertingKey) return
    setRevertingKey(key)
    try {
      if (stageActionMode === 'stage' && onStageChange) {
        await onStageChange(filePath, target)
      } else if (stageActionMode === 'unstage' && onUnstageChange) {
        await onUnstageChange(filePath, target)
      }
    } finally {
      setRevertingKey(null)
    }
  }

  return (
    <div className="flex flex-col h-full bg-white dark:bg-slate-900">
      {/* Document Header & Ref Selectors */}
      <div className="border-b border-slate-200 dark:border-slate-800 px-5 py-3.5 bg-slate-50/70 dark:bg-slate-900/90 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <FileCategoryIcon category={diff?.category ?? 'text'} className="w-4 h-4" />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100 truncate">
                {filePath}
              </h2>
              {diff && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  <span className="uppercase font-medium text-slate-600 dark:text-slate-300">
                    {diff.extension || diff.category}
                  </span>
                  {typeof diff.compare_metadata?.size_bytes === 'number' && (
                    <span>• {formatBytes(diff.compare_metadata.size_bytes)}</span>
                  )}
                  {typeof diff.compare_metadata?.pages === 'number' && (
                    <span>• {diff.compare_metadata.pages} page(s)</span>
                  )}
                  {typeof diff.compare_metadata?.sheets === 'number' && (
                    <span>• {diff.compare_metadata.sheets} sheet(s)</span>
                  )}
                  {typeof diff.compare_metadata?.slides === 'number' && (
                    <span>• {diff.compare_metadata.slides} slide(s)</span>
                  )}
                  {typeof diff.compare_metadata?.tables === 'number' && diff.compare_metadata.tables > 0 && (
                    <span>• {diff.compare_metadata.tables} table(s)</span>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {diff?.base_exists && baseRef !== 'WORKING' && baseRef !== 'EMPTY' && (
              <button
                onClick={() => handleRestore(baseRef)}
                disabled={restoring}
                className="inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-700 transition"
                title={`Restore working copy from ${baseRef}`}
              >
                <RotateCcw className="w-3.5 h-3.5" />
                Restore Base
              </button>
            )}
            {diff?.base_exists && (
              <button
                type="button"
                onClick={() => triggerDownload(api.downloadUrl(filePath, baseRef))}
                className="inline-flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-700 transition"
                title={`Save Base (${baseRef}) copy`}
              >
                <Download className="w-3.5 h-3.5" />
                Base
              </button>
            )}
            {diff?.compare_exists && (
              <button
                type="button"
                onClick={() => triggerDownload(api.downloadUrl(filePath, compareRef))}
                className="inline-flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-700 transition"
                title={`Save Compare (${compareRef}) copy`}
              >
                <Download className="w-3.5 h-3.5" />
                Compare
              </button>
            )}
          </div>
        </div>

        {/* Version Comparison Bar */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 flex-1 min-w-[200px]">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-rose-600 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/70 border border-rose-200 dark:border-rose-800 px-1.5 py-0.5 rounded">
              Base
            </span>
            <select
              value={baseRef}
              onChange={(e) => onChangeRefs(e.target.value, compareRef)}
              className="flex-1 text-xs bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 focus:border-indigo-400"
            >
              {!refOptions.some((o) => o.value === baseRef) && <option value={baseRef}>{baseRef}</option>}
              {refOptions.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>

          <button
            onClick={() => onChangeRefs(compareRef, baseRef)}
            className="p-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-500 dark:text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400 hover:border-indigo-300 dark:hover:border-indigo-600 transition"
            title="Swap Base and Compare versions"
          >
            <ArrowLeftRight className="w-3.5 h-3.5" />
          </button>

          <div className="flex items-center gap-1.5 flex-1 min-w-[200px]">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/70 border border-emerald-200 dark:border-emerald-800 px-1.5 py-0.5 rounded">
              Compare
            </span>
            <select
              value={compareRef}
              onChange={(e) => onChangeRefs(baseRef, e.target.value)}
              className="flex-1 text-xs bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 focus:border-indigo-400"
            >
              {!refOptions.some((o) => o.value === compareRef) && <option value={compareRef}>{compareRef}</option>}
              {refOptions.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* Toolbar */}
      <div className="border-b border-slate-200 dark:border-slate-800 px-5 py-2.5 flex flex-wrap items-center justify-between gap-3 bg-white dark:bg-slate-900">
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 p-0.5">
            <button
              onClick={() => setViewMode('side-by-side')}
              className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium transition ${
                viewMode === 'side-by-side'
                  ? 'bg-white dark:bg-slate-700 text-indigo-700 dark:text-indigo-300 shadow-sm'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
              }`}
            >
              <Columns2 className="w-3.5 h-3.5" />
              Side-by-Side
            </button>
            <button
              onClick={() => setViewMode('inline')}
              className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium transition ${
                viewMode === 'inline'
                  ? 'bg-white dark:bg-slate-700 text-indigo-700 dark:text-indigo-300 shadow-sm'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
              }`}
            >
              <Rows3 className="w-3.5 h-3.5" />
              In-Line
            </button>
          </div>

          <div className="inline-flex rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 p-0.5">
            {supportsVisual && (
              <button
                onClick={() => setContentMode('visual')}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition ${
                  contentMode === 'visual'
                    ? 'bg-white dark:bg-slate-700 text-indigo-700 dark:text-indigo-300 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
                title="Exact page layout preserving tables, pictures, charts & styling"
              >
                <Eye className="w-3.5 h-3.5" />
                Visual Page
              </button>
            )}
            {supportsFormattedHtml && (
              <button
                onClick={() => setContentMode('formatted')}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition ${
                  contentMode === 'formatted'
                    ? 'bg-white dark:bg-slate-700 text-violet-700 dark:text-violet-300 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
                title="Formatted document view with real tables, embedded pictures, and inline word diffs"
              >
                <LayoutTemplate className="w-3.5 h-3.5" />
                Formatted
              </button>
            )}
            {hasSheetDiffs && (
              <button
                onClick={() => setContentMode('grid')}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition ${
                  contentMode === 'grid'
                    ? 'bg-white dark:bg-slate-700 text-emerald-700 dark:text-emerald-300 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
              >
                <Table2 className="w-3.5 h-3.5" />
                Sheet Grid
              </button>
            )}
            <button
              onClick={() => setContentMode('text')}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition ${
                contentMode === 'text'
                  ? 'bg-white dark:bg-slate-700 text-slate-900 dark:text-slate-100 shadow-sm'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
              }`}
            >
              <FileText className="w-3.5 h-3.5" />
              Text
            </button>
          </div>

          <button
            onClick={() => setOnlyChanges((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border transition ${
              onlyChanges
                ? 'bg-indigo-50 dark:bg-indigo-950/70 border-indigo-200 dark:border-indigo-700 text-indigo-700 dark:text-indigo-300'
                : 'bg-white dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700'
            }`}
          >
            <Filter className="w-3.5 h-3.5" />
            Only Changes
          </button>

          {(contentMode === 'text' || contentMode === 'grid') && (
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter text..."
                className="pl-7 pr-2.5 py-1 text-xs border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 rounded-lg w-32 focus:w-44 transition-all focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              />
            </div>
          )}
        </div>

        {diff && (
          <div className="flex items-center gap-1.5 text-xs font-medium">
            {diff.is_identical ? (
              <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">
                <CheckCircle2 className="w-3.5 h-3.5" />
                Identical
              </span>
            ) : (
              <>
                <span className="px-2 py-0.5 rounded-full bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">
                  +{diff.stats.additions} added
                </span>
                <span className="px-2 py-0.5 rounded-full bg-rose-50 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-800">
                  -{diff.stats.deletions} removed
                </span>
                <span className="px-2 py-0.5 rounded-full bg-amber-50 dark:bg-amber-950/60 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-800">
                  ~{diff.stats.modifications} modified
                </span>
              </>
            )}
          </div>
        )}
      </div>

      {/* Section Navigation */}
      {diff && contentMode === 'text' && diff.sections.length > 1 && (
        <div className="border-b border-slate-200 dark:border-slate-800 px-5 py-2 bg-slate-50/50 dark:bg-slate-950/40 flex items-center gap-1.5 overflow-x-auto">
          <span className="text-[11px] font-medium text-slate-400 mr-1 shrink-0">Jump to:</span>
          {diff.sections.map((sec) => (
            <button
              key={sec.id}
              onClick={() => scrollToRow(sec.row_index)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:border-indigo-300 dark:hover:border-indigo-600 hover:text-indigo-700 dark:hover:text-indigo-300 text-slate-700 dark:text-slate-300 shrink-0 transition"
            >
              {sec.has_changes && <span className="w-1.5 h-1.5 rounded-full bg-amber-500" />}
              <span className="max-w-[160px] truncate">{sec.title}</span>
            </button>
          ))}
        </div>
      )}

      {/* Sheet Tabs */}
      {hasSheetDiffs && contentMode === 'grid' && diff?.sheet_diffs && (
        <div className="border-b border-slate-200 dark:border-slate-800 px-5 pt-2 bg-slate-50 dark:bg-slate-950/60 flex items-center gap-1 overflow-x-auto">
          {diff.sheet_diffs.map((sh) => {
            const active = currentSheet?.name === sh.name
            const totalCellChanges =
              sh.stats.added_cells + sh.stats.removed_cells + sh.stats.modified_cells
            return (
              <button
                key={sh.name}
                onClick={() => setActiveSheet(sh.name)}
                className={`inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium rounded-t-lg border-t border-x transition shrink-0 ${
                  active
                    ? 'bg-white dark:bg-slate-900 border-slate-200 dark:border-slate-700 text-slate-900 dark:text-slate-100 -mb-px'
                    : 'bg-slate-100/70 dark:bg-slate-800/60 border-transparent text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
                }`}
              >
                <span>{sh.name}</span>
                {totalCellChanges > 0 && (
                  <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-amber-100 dark:bg-amber-950 text-amber-800 dark:text-amber-300 font-semibold">
                    {totalCellChanges}
                  </span>
                )}
              </button>
            )
          })}
        </div>
      )}

      {/* Main Diff Area */}
      <div className="flex-1 overflow-auto bg-white dark:bg-slate-900">
        {contentMode === 'visual' ? (
          <>
            {canPartialRevert && ((visual?.changed_pages ?? 0) > 0 || !diff?.is_identical) && (
              <div className="px-5 py-2 bg-rose-50/60 dark:bg-rose-950/20 border-b border-rose-200/70 dark:border-rose-900/50 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-700 dark:text-slate-200">
                <span className="inline-flex items-center gap-1.5">
                  <RotateCcw className="w-3.5 h-3.5 text-rose-500 shrink-0" />
                  <span>
                    Click <strong className="text-slate-900 dark:text-white">Discard</strong> on any highlighted visual region or{' '}
                    <strong className="text-slate-900 dark:text-white">Discard Page</strong> to roll back changes to{' '}
                    <code className="font-mono">{baseRef}</code>.
                  </span>
                </span>
                {(hasSheetDiffs || supportsFormattedHtml) && (
                  <button
                    onClick={() =>
                      setContentMode(hasSheetDiffs ? 'grid' : 'formatted')
                    }
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 font-medium hover:bg-slate-50 dark:hover:bg-slate-700 transition"
                  >
                    {hasSheetDiffs ? 'Open Sheet Grid' : 'Open Formatted View'}
                  </button>
                )}
              </div>
            )}
            <VisualDiffPane
              visual={visual}
              loading={visualLoading}
              error={visualError}
              viewMode={viewMode}
              onlyChanges={onlyChanges}
              baseLabel={baseRef}
              compareLabel={compareRef}
              canRevert={canPartialRevert}
              stageActionMode={stageActionMode}
              revertingKey={revertingKey}
              onRevert={handlePartialRevert}
              onStageAction={handleStageAction}
              onRetry={() => setVisualRetryToken((n) => n + 1)}
            />
          </>
        ) : contentMode === 'formatted' ? (
          <FormattedHtmlDiffPane
            richHtml={richHtml}
            loading={richLoading}
            viewMode={viewMode}
            onlyChanges={onlyChanges}
            baseLabel={baseRef}
            compareLabel={compareRef}
            canRevert={canPartialRevert}
            stageActionMode={stageActionMode}
            revertingKey={revertingKey}
            onRevert={handlePartialRevert}
            onStageAction={handleStageAction}
          />
        ) : (
          <>
            {loading && (
              <div className="flex flex-col items-center justify-center h-64 text-slate-500 dark:text-slate-400 gap-2">
                <Loader2 className="w-6 h-6 animate-spin text-indigo-600 dark:text-indigo-400" />
                <span className="text-sm">Extracting document & computing diff…</span>
              </div>
            )}

            {error && !loading && (
              <div className="m-6 p-4 rounded-xl bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800 text-rose-800 dark:text-rose-200 flex items-start gap-2.5 text-sm">
                <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
                <div>
                  <p className="font-semibold">Unable to compute document diff</p>
                  <p className="text-rose-700 dark:text-rose-300 mt-0.5">{error}</p>
                </div>
              </div>
            )}

            {!loading && !error && diff && contentMode === 'grid' && currentSheet && (
              <SpreadsheetDiffView
                sheet={currentSheet}
                viewMode={viewMode}
                onlyChanges={onlyChanges}
                searchQuery={searchQuery}
                baseLabel={baseRef}
                compareLabel={compareRef}
                canRevert={canPartialRevert}
                stageActionMode={stageActionMode}
                revertingKey={revertingKey}
                onRevert={handlePartialRevert}
                onStageAction={handleStageAction}
              />
            )}

            {!loading && !error && diff && contentMode === 'text' && (
              <>
                {(canPartialRevert || stageActionMode) && !diff.is_identical && (
                  <div className="px-5 py-1.5 bg-slate-50 dark:bg-slate-950/60 border-b border-slate-200 dark:border-slate-800 flex items-center gap-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                    {stageActionMode === 'unstage' ? (
                      <>
                        <Minus className="w-3 h-3 text-amber-500" />
                        <span>
                          Click <strong className="text-slate-700 dark:text-slate-200">Unstage</strong> on any line, hunk, or click a highlighted word to unstage just that change.
                        </span>
                      </>
                    ) : (
                      <>
                        <Plus className="w-3 h-3 text-emerald-500" />
                        <span>
                          Click <strong className="text-slate-700 dark:text-slate-200">Stage</strong> / <strong className="text-slate-700 dark:text-slate-200">Revert</strong> on any changed line or hunk{diff.category === 'text' ? ', or click any highlighted word to stage/revert just that word' : ''}.
                        </span>
                      </>
                    )}
                  </div>
                )}
                {viewMode === 'side-by-side' ? (
                  <div className="min-w-[700px]">
                    <div className="grid grid-cols-2 border-b border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 sticky top-0 z-10 text-xs font-semibold text-slate-600 dark:text-slate-300">
                      <div className="px-4 py-2 border-r border-slate-200 dark:border-slate-800 flex items-center justify-between">
                        <span>Base ({baseRef})</span>
                        {!diff.base_exists && (
                          <span className="text-[10px] text-rose-600 dark:text-rose-300 bg-rose-50 dark:bg-rose-950 px-1.5 py-0.5 rounded">
                            Not present
                          </span>
                        )}
                      </div>
                      <div className="px-4 py-2 flex items-center justify-between">
                        <span>Compare ({compareRef})</span>
                        {!diff.compare_exists && (
                          <span className="text-[10px] text-rose-600 dark:text-rose-300 bg-rose-50 dark:bg-rose-950 px-1.5 py-0.5 rounded">
                            Deleted
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="divide-y divide-slate-100 dark:divide-slate-800/80 text-[13px] leading-relaxed select-text">
                      {filteredSideBySide.length === 0 ? (
                        <div className="p-10 text-center text-sm text-slate-400">
                          No matching lines to display.
                        </div>
                      ) : (
                        filteredSideBySide.map((row) => {
                          const leftBg =
                            row.status === 'del'
                              ? 'bg-rose-50/90 dark:bg-rose-950/40'
                              : row.status === 'modified'
                                ? 'bg-rose-50/50 dark:bg-rose-950/25'
                                : row.status === 'add'
                                  ? 'bg-slate-50/80 dark:bg-slate-950/60'
                                  : ''
                          const rightBg =
                            row.status === 'add'
                              ? 'bg-emerald-50/90 dark:bg-emerald-950/40'
                              : row.status === 'modified'
                                ? 'bg-emerald-50/50 dark:bg-emerald-950/25'
                                : row.status === 'del'
                                  ? 'bg-slate-50/80 dark:bg-slate-950/60'
                                  : ''
                          const rowRevKey = `text-sbs-${row.index}`
                          const hunkRevKey = `text-sbs-hunk-${row.index}`
                          const rowStageKey = `text-sbs-stg-${row.index}`
                          const hunkStageKey = `text-sbs-hunk-stg-${row.index}`
                          const buildWordTarget = (opIndex: number): RevertTarget | null => {
                            if (diff.category === 'text' && row.left_line !== null && row.right_line !== null) {
                              return {
                                kind: 'text_word',
                                left_line: row.left_line,
                                right_line: row.right_line,
                                op_index: opIndex,
                              }
                            }
                            if (
                              row.revert_target?.kind === 'docx_block' &&
                              row.revert_target.action === 'modified' &&
                              typeof row.revert_target.base_body_index === 'number' &&
                              typeof row.revert_target.compare_body_index === 'number'
                            ) {
                              return {
                                kind: 'docx_word',
                                base_body_index: row.revert_target.base_body_index,
                                compare_body_index: row.revert_target.compare_body_index,
                                op_indices: [opIndex],
                                block_kind: row.revert_target.block_kind,
                              }
                            }
                            return null
                          }
                          const canWordAct =
                            row.status === 'modified' &&
                            (stageActionMode || canPartialRevert) &&
                            buildWordTarget(0) !== null
                          const wordActions: WordSpanActions | undefined = canWordAct
                            ? {
                                stageMode: stageActionMode,
                                canRevert: canPartialRevert,
                                busy: revertingKey !== null,
                                activeOp:
                                  activeWordSelection?.row === row.index ? activeWordSelection.op : null,
                                onSelectOp: (op) =>
                                  setActiveWordSelection(op === null ? null : { row: row.index, op }),
                                onStageWord: (opIndex) => {
                                  const t = buildWordTarget(opIndex)
                                  if (t) handleStageAction(`word-stg-${row.index}-${opIndex}`, t)
                                },
                                onRevertWord: (opIndex) => {
                                  const t = buildWordTarget(opIndex)
                                  if (t) handlePartialRevert(`word-rev-${row.index}-${opIndex}`, t)
                                },
                              }
                            : undefined

                          return (
                            <div
                              key={row.index}
                              ref={(el) => {
                                rowRefs.current[row.index] = el
                              }}
                              onClick={() => {
                                if (activeWordSelection) setActiveWordSelection(null)
                              }}
                              className="group grid grid-cols-2"
                            >
                              <div className={`flex border-r border-slate-200 dark:border-slate-800 ${leftBg}`}>
                                <span className="w-11 shrink-0 select-none text-right pr-2.5 py-1.5 text-[11px] font-mono text-slate-400 dark:text-slate-500 border-r border-slate-200/60 dark:border-slate-800">
                                  {row.left_line ?? ''}
                                </span>
                                <div className="px-3 py-1.5 whitespace-pre-wrap break-words flex-1 text-slate-800 dark:text-slate-200">
                                  {row.left_spans.length > 0 ? (
                                    <SpanList spans={row.left_spans} mode="left" wordActions={wordActions} />
                                  ) : (
                                    <span className="text-slate-300 select-none"> </span>
                                  )}
                                </div>
                              </div>

                              <div className={`flex items-start ${rightBg}`}>
                                <span className="w-11 shrink-0 select-none text-right pr-2.5 py-1.5 text-[11px] font-mono text-slate-400 dark:text-slate-500 border-r border-slate-200/60 dark:border-slate-800 self-stretch">
                                  {row.right_line ?? ''}
                                </span>
                                <div className="px-3 py-1.5 whitespace-pre-wrap break-words flex-1 text-slate-800 dark:text-slate-200">
                                  {row.right_spans.length > 0 ? (
                                    <SpanList spans={row.right_spans} mode="right" wordActions={wordActions} />
                                  ) : (
                                    <span className="text-slate-300 select-none"> </span>
                                  )}
                                </div>
                                {(canPartialRevert || stageActionMode) &&
                                  row.status !== 'equal' &&
                                  (row.revert_target || row.hunk_revert_target) && (
                                    <div className="shrink-0 flex items-center gap-1 pr-2 py-1 opacity-75 group-hover:opacity-100 transition">
                                      {stageActionMode && row.hunk_revert_target && (
                                        <button
                                          onClick={() => handleStageAction(hunkStageKey, row.hunk_revert_target!)}
                                          disabled={revertingKey !== null}
                                          className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-semibold border disabled:opacity-50 transition ${
                                            stageActionMode === 'unstage'
                                              ? 'border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/70 text-amber-800 dark:text-amber-200 hover:bg-amber-100'
                                              : 'border-emerald-300 dark:border-emerald-700 bg-emerald-50 dark:bg-emerald-950/70 text-emerald-800 dark:text-emerald-200 hover:bg-emerald-100'
                                          }`}
                                          title={stageActionMode === 'unstage' ? 'Unstage entire hunk' : 'Stage entire hunk'}
                                        >
                                          {revertingKey === hunkStageKey ? (
                                            <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                          ) : stageActionMode === 'unstage' ? (
                                            <Minus className="w-2.5 h-2.5" />
                                          ) : (
                                            <Plus className="w-2.5 h-2.5" />
                                          )}
                                          Hunk
                                        </button>
                                      )}
                                      {stageActionMode && row.revert_target && (
                                        <button
                                          onClick={() => handleStageAction(rowStageKey, row.revert_target!)}
                                          disabled={revertingKey !== null}
                                          className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-semibold border disabled:opacity-50 transition ${
                                            stageActionMode === 'unstage'
                                              ? 'border-amber-300 dark:border-amber-700 bg-white dark:bg-slate-800 text-amber-700 dark:text-amber-300 hover:bg-amber-50 dark:hover:bg-amber-950/60'
                                              : 'border-emerald-300 dark:border-emerald-700 bg-white dark:bg-slate-800 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-950/60'
                                          }`}
                                          title={stageActionMode === 'unstage' ? 'Unstage this line' : 'Stage this line'}
                                        >
                                          {revertingKey === rowStageKey ? (
                                            <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                          ) : stageActionMode === 'unstage' ? (
                                            <Minus className="w-2.5 h-2.5" />
                                          ) : (
                                            <Plus className="w-2.5 h-2.5" />
                                          )}
                                          {stageActionMode === 'unstage' ? 'Unstage' : 'Stage'}
                                        </button>
                                      )}
                                      {canPartialRevert && row.hunk_revert_target && (
                                        <button
                                          onClick={() => handlePartialRevert(hunkRevKey, row.hunk_revert_target!)}
                                          disabled={revertingKey !== null}
                                          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-semibold border border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/70 text-amber-800 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900 disabled:opacity-50 transition"
                                          title={`Revert entire change hunk to ${baseRef}`}
                                        >
                                          {revertingKey === hunkRevKey ? (
                                            <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                          ) : (
                                            <RotateCcw className="w-2.5 h-2.5" />
                                          )}
                                          Hunk
                                        </button>
                                      )}
                                      {canPartialRevert && row.revert_target && (
                                        <button
                                          onClick={() => handlePartialRevert(rowRevKey, row.revert_target!)}
                                          disabled={revertingKey !== null}
                                          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-semibold border border-rose-200 dark:border-rose-800 bg-white dark:bg-slate-800 text-rose-700 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950/60 disabled:opacity-50 transition"
                                          title={`Revert this change to ${baseRef}`}
                                        >
                                          {revertingKey === rowRevKey ? (
                                            <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                          ) : (
                                            <RotateCcw className="w-2.5 h-2.5" />
                                          )}
                                          Revert
                                        </button>
                                      )}
                                    </div>
                                  )}
                              </div>
                            </div>
                          )
                        })
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="divide-y divide-slate-100 dark:divide-slate-800/80 text-[13.5px] leading-relaxed select-text">
                    {filteredInline.length === 0 ? (
                      <div className="p-10 text-center text-sm text-slate-400">
                        No matching lines to display.
                      </div>
                    ) : (
                      filteredInline.map((row) => {
                        const rowBg =
                          row.status === 'add'
                            ? 'bg-emerald-50/75 dark:bg-emerald-950/35'
                            : row.status === 'del'
                              ? 'bg-rose-50/75 dark:bg-rose-950/35'
                              : row.status === 'modified'
                                ? 'bg-amber-50/40 dark:bg-amber-950/20'
                                : 'bg-white dark:bg-slate-900'
                        const gutterColor =
                          row.status === 'add'
                            ? 'text-emerald-700 dark:text-emerald-300 bg-emerald-100/70 dark:bg-emerald-950/80'
                            : row.status === 'del'
                              ? 'text-rose-700 dark:text-rose-300 bg-rose-100/70 dark:bg-rose-950/80'
                              : row.status === 'modified'
                                ? 'text-amber-700 dark:text-amber-300 bg-amber-100/70 dark:bg-amber-950/80'
                                : 'text-slate-300 dark:text-slate-600 bg-slate-50/60 dark:bg-slate-950/40'
                        const marker =
                          row.status === 'add'
                            ? '+'
                            : row.status === 'del'
                              ? '−'
                              : row.status === 'modified'
                                ? '~'
                                : ' '
                        const rowRevKey = `text-inl-${row.index}`
                        const hunkRevKey = `text-inl-hunk-${row.index}`
                        const rowStageKey = `text-inl-stg-${row.index}`
                        const hunkStageKey = `text-inl-hunk-stg-${row.index}`
                        const buildWordTarget = (opIndex: number): RevertTarget | null => {
                          if (diff.category === 'text' && row.left_line !== null && row.right_line !== null) {
                            return {
                              kind: 'text_word',
                              left_line: row.left_line,
                              right_line: row.right_line,
                              op_index: opIndex,
                            }
                          }
                          if (
                            row.revert_target?.kind === 'docx_block' &&
                            row.revert_target.action === 'modified' &&
                            typeof row.revert_target.base_body_index === 'number' &&
                            typeof row.revert_target.compare_body_index === 'number'
                          ) {
                            return {
                              kind: 'docx_word',
                              base_body_index: row.revert_target.base_body_index,
                              compare_body_index: row.revert_target.compare_body_index,
                              op_indices: [opIndex],
                              block_kind: row.revert_target.block_kind,
                            }
                          }
                          return null
                        }
                        const canWordAct =
                          row.status === 'modified' &&
                          (stageActionMode || canPartialRevert) &&
                          buildWordTarget(0) !== null
                        const wordActions: WordSpanActions | undefined = canWordAct
                          ? {
                              stageMode: stageActionMode,
                              canRevert: canPartialRevert,
                              busy: revertingKey !== null,
                              activeOp:
                                activeWordSelection?.row === row.index ? activeWordSelection.op : null,
                              onSelectOp: (op) =>
                                setActiveWordSelection(op === null ? null : { row: row.index, op }),
                              onStageWord: (opIndex) => {
                                const t = buildWordTarget(opIndex)
                                if (t) handleStageAction(`word-inl-stg-${row.index}-${opIndex}`, t)
                              },
                              onRevertWord: (opIndex) => {
                                const t = buildWordTarget(opIndex)
                                if (t) handlePartialRevert(`word-inl-rev-${row.index}-${opIndex}`, t)
                              },
                            }
                          : undefined

                        return (
                          <div
                            key={row.index}
                            ref={(el) => {
                              rowRefs.current[row.index] = el
                            }}
                            onClick={() => {
                              if (activeWordSelection) setActiveWordSelection(null)
                            }}
                            className={`group flex items-stretch ${rowBg}`}
                          >
                            <span className="w-10 shrink-0 select-none text-right pr-2 py-1.5 text-[11px] font-mono text-slate-400 dark:text-slate-500 border-r border-slate-100 dark:border-slate-800">
                              {row.left_line ?? ''}
                            </span>
                            <span className="w-10 shrink-0 select-none text-right pr-2 py-1.5 text-[11px] font-mono text-slate-400 dark:text-slate-500 border-r border-slate-200/70 dark:border-slate-800">
                              {row.right_line ?? ''}
                            </span>
                            <span
                              className={`w-6 shrink-0 select-none text-center py-1.5 font-mono text-xs font-bold ${gutterColor}`}
                            >
                              {marker}
                            </span>
                            <div className="px-4 py-1.5 whitespace-pre-wrap break-words flex-1 text-slate-800 dark:text-slate-200">
                              <SpanList spans={row.spans} mode="inline" wordActions={wordActions} />
                            </div>
                            {(canPartialRevert || stageActionMode) &&
                              row.status !== 'equal' &&
                              (row.revert_target || row.hunk_revert_target) && (
                                <div className="shrink-0 flex items-center gap-1 pr-3 py-1 opacity-75 group-hover:opacity-100 transition">
                                  {stageActionMode && row.hunk_revert_target && (
                                    <button
                                      onClick={() => handleStageAction(hunkStageKey, row.hunk_revert_target!)}
                                      disabled={revertingKey !== null}
                                      className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-semibold border disabled:opacity-50 transition ${
                                        stageActionMode === 'unstage'
                                          ? 'border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/70 text-amber-800 dark:text-amber-200 hover:bg-amber-100'
                                          : 'border-emerald-300 dark:border-emerald-700 bg-emerald-50 dark:bg-emerald-950/70 text-emerald-800 dark:text-emerald-200 hover:bg-emerald-100'
                                      }`}
                                      title={stageActionMode === 'unstage' ? 'Unstage entire hunk' : 'Stage entire hunk'}
                                    >
                                      {revertingKey === hunkStageKey ? (
                                        <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                      ) : stageActionMode === 'unstage' ? (
                                        <Minus className="w-2.5 h-2.5" />
                                      ) : (
                                        <Plus className="w-2.5 h-2.5" />
                                      )}
                                      Hunk
                                    </button>
                                  )}
                                  {stageActionMode && row.revert_target && (
                                    <button
                                      onClick={() => handleStageAction(rowStageKey, row.revert_target!)}
                                      disabled={revertingKey !== null}
                                      className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-semibold border disabled:opacity-50 transition ${
                                        stageActionMode === 'unstage'
                                          ? 'border-amber-300 dark:border-amber-700 bg-white dark:bg-slate-800 text-amber-700 dark:text-amber-300 hover:bg-amber-50 dark:hover:bg-amber-950/60'
                                          : 'border-emerald-300 dark:border-emerald-700 bg-white dark:bg-slate-800 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-950/60'
                                      }`}
                                      title={stageActionMode === 'unstage' ? 'Unstage this line' : 'Stage this line'}
                                    >
                                      {revertingKey === rowStageKey ? (
                                        <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                      ) : stageActionMode === 'unstage' ? (
                                        <Minus className="w-2.5 h-2.5" />
                                      ) : (
                                        <Plus className="w-2.5 h-2.5" />
                                      )}
                                      {stageActionMode === 'unstage' ? 'Unstage' : 'Stage'}
                                    </button>
                                  )}
                                  {canPartialRevert && row.hunk_revert_target && (
                                    <button
                                      onClick={() => handlePartialRevert(hunkRevKey, row.hunk_revert_target!)}
                                      disabled={revertingKey !== null}
                                      className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-semibold border border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/70 text-amber-800 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900 disabled:opacity-50 transition"
                                      title={`Revert entire change hunk to ${baseRef}`}
                                    >
                                      {revertingKey === hunkRevKey ? (
                                        <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                      ) : (
                                        <RotateCcw className="w-2.5 h-2.5" />
                                      )}
                                      Hunk
                                    </button>
                                  )}
                                  {canPartialRevert && row.revert_target && (
                                    <button
                                      onClick={() => handlePartialRevert(rowRevKey, row.revert_target!)}
                                      disabled={revertingKey !== null}
                                      className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-semibold border border-rose-200 dark:border-rose-800 bg-white dark:bg-slate-800 text-rose-700 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950/60 disabled:opacity-50 transition"
                                      title={`Revert this change to ${baseRef}`}
                                    >
                                      {revertingKey === rowRevKey ? (
                                        <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                      ) : (
                                        <RotateCcw className="w-2.5 h-2.5" />
                                      )}
                                      Revert
                                    </button>
                                  )}
                                </div>
                              )}
                          </div>
                        )
                      })
                    )}
                  </div>
                )}
              </>
            )}
          </>
        )}
      </div>
    </div>
  )
}

function RichDocxTableDiff({
  tableDiff,
  mode,
  baseLabel,
  canRevert,
  stageActionMode,
  revertingKey,
  onRevert,
  onStageAction,
}: {
  tableDiff: RichTableDiff
  mode: 'inline' | 'left' | 'right'
  baseLabel: string
  canRevert: boolean
  stageActionMode: StageActionMode
  revertingKey: string | null
  onRevert: (key: string, target: RevertTarget) => void
  onStageAction: (key: string, target: RevertTarget) => void
}) {
  const hasAction = canRevert || Boolean(stageActionMode)
  const showRowAction = hasAction && mode !== 'left'

  return (
    <div className="dg-table-wrap">
      <table className="dg-table">
        <tbody>
          {tableDiff.rows.map((row) => {
            const Tag = row.is_header ? 'th' : 'td'
            const rowKey = `docx-tbl-row-${tableDiff.compare_body_index}-${row.row_index}`
            const rowStageKey = `docx-tbl-row-stg-${tableDiff.compare_body_index}-${row.row_index}`
            return (
              <tr key={row.row_index} className="group/row">
                {row.cells.map((cell) => {
                  const cellKey = `docx-tbl-cell-${tableDiff.compare_body_index}-${row.row_index}-${cell.col_index}`
                  const cellStageKey = `docx-tbl-cell-stg-${tableDiff.compare_body_index}-${row.row_index}-${cell.col_index}`
                  let cellClass = ''
                  let style: React.CSSProperties | undefined
                  let htmlContent = cell.inline_html

                  if (mode === 'left') {
                    htmlContent = cell.left_html
                    if (cell.status === 'add') cellClass = 'dg-cell-empty'
                    else if (cell.status === 'del') cellClass = 'dg-cell-del'
                    else if (cell.status === 'modified') cellClass = 'dg-cell-mod-del'
                    else if (cell.old_bg) style = { background: cell.old_bg }
                  } else if (mode === 'right') {
                    htmlContent = cell.right_html
                    if (cell.status === 'del') cellClass = 'dg-cell-empty'
                    else if (cell.status === 'add') cellClass = 'dg-cell-add'
                    else if (cell.status === 'modified') cellClass = 'dg-cell-mod-add'
                    else if (cell.new_bg) style = { background: cell.new_bg }
                  } else {
                    htmlContent = cell.inline_html
                    if (cell.status === 'add') cellClass = 'dg-cell-add'
                    else if (cell.status === 'del') cellClass = 'dg-cell-del'
                    else if (cell.status === 'modified') cellClass = 'dg-cell-mod'
                    else if (cell.new_bg) style = { background: cell.new_bg }
                  }

                  const canActCell = Boolean(hasAction && mode !== 'left' && cell.revert_target)

                  return (
                    <Tag key={cell.col_index} className={`group/cell ${cellClass}`} style={style}>
                      <div className="flex items-start justify-between gap-1.5">
                        <span dangerouslySetInnerHTML={{ __html: htmlContent }} />
                        {canActCell && cell.revert_target && (
                          <div className="shrink-0 inline-flex items-center gap-0.5 opacity-65 group-hover/cell:opacity-100 transition">
                            {stageActionMode && (
                              <button
                                onClick={() => onStageAction(cellStageKey, cell.revert_target!)}
                                disabled={revertingKey !== null}
                                className={`p-0.5 rounded border bg-white/90 dark:bg-slate-800 disabled:opacity-40 transition ${
                                  stageActionMode === 'unstage'
                                    ? 'border-amber-300 dark:border-amber-700 text-amber-600 dark:text-amber-300 hover:bg-amber-50 dark:hover:bg-amber-950'
                                    : 'border-emerald-300 dark:border-emerald-700 text-emerald-600 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-950'
                                }`}
                                title={
                                  stageActionMode === 'unstage'
                                    ? 'Unstage this table cell'
                                    : 'Stage this table cell'
                                }
                              >
                                {revertingKey === cellStageKey ? (
                                  <Loader2 className="w-3 h-3 animate-spin" />
                                ) : stageActionMode === 'unstage' ? (
                                  <Minus className="w-3 h-3" />
                                ) : (
                                  <Plus className="w-3 h-3" />
                                )}
                              </button>
                            )}
                            {canRevert && (
                              <button
                                onClick={() => onRevert(cellKey, cell.revert_target!)}
                                disabled={revertingKey !== null}
                                className="p-0.5 rounded border border-rose-200 dark:border-rose-700 bg-white/90 dark:bg-slate-800 text-rose-600 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950 disabled:opacity-40 transition"
                                title={`Revert this table cell to "${cell.old_text || '(empty)'}" (${baseLabel})`}
                              >
                                {revertingKey === cellKey ? (
                                  <Loader2 className="w-3 h-3 animate-spin" />
                                ) : (
                                  <RotateCcw className="w-3 h-3" />
                                )}
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    </Tag>
                  )
                })}
                {showRowAction && (
                  <Tag className="w-16 text-center bg-slate-50/70 dark:bg-slate-900/60">
                    {row.revert_target && (
                      <div className="inline-flex items-center justify-center gap-1">
                        {stageActionMode && (
                          <button
                            onClick={() => onStageAction(rowStageKey, row.revert_target!)}
                            disabled={revertingKey !== null}
                            className={`inline-flex items-center justify-center p-1 rounded border disabled:opacity-40 transition ${
                              stageActionMode === 'unstage'
                                ? 'border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/60 text-amber-800 dark:text-amber-200 hover:bg-amber-100'
                                : 'border-emerald-300 dark:border-emerald-700 bg-emerald-50 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-200 hover:bg-emerald-100'
                            }`}
                            title={
                              stageActionMode === 'unstage'
                                ? `Unstage table row ${row.row_index + 1}`
                                : `Stage table row ${row.row_index + 1}`
                            }
                          >
                            {revertingKey === rowStageKey ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : stageActionMode === 'unstage' ? (
                              <Minus className="w-3 h-3" />
                            ) : (
                              <Plus className="w-3 h-3" />
                            )}
                          </button>
                        )}
                        {canRevert && (
                          <button
                            onClick={() => onRevert(rowKey, row.revert_target!)}
                            disabled={revertingKey !== null}
                            className="inline-flex items-center justify-center p-1 rounded border border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/60 text-amber-800 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900 disabled:opacity-40 transition"
                            title={
                              row.status === 'add'
                                ? `Remove added row ${row.row_index + 1}`
                                : row.status === 'del'
                                  ? `Restore deleted row ${row.row_index + 1} from ${baseLabel}`
                                  : `Revert entire row ${row.row_index + 1} to ${baseLabel}`
                            }
                          >
                            {revertingKey === rowKey ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <RotateCcw className="w-3 h-3" />
                            )}
                          </button>
                        )}
                      </div>
                    )}
                  </Tag>
                )}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

export function FormattedHtmlDiffPane({
  richHtml,
  loading,
  viewMode,
  onlyChanges,
  baseLabel,
  compareLabel,
  canRevert,
  stageActionMode,
  revertingKey,
  onRevert,
  onStageAction,
}: {
  richHtml: RichHtmlDiffPayload | null
  loading: boolean
  viewMode: 'side-by-side' | 'inline'
  onlyChanges: boolean
  baseLabel: string
  compareLabel: string
  canRevert: boolean
  stageActionMode: StageActionMode
  revertingKey: string | null
  onRevert: (key: string, target: RevertTarget) => void
  onStageAction: (key: string, target: RevertTarget) => void
}) {
  const [activeRichWord, setActiveRichWord] = useState<{ block: number; op: number } | null>(null)

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center h-64 text-slate-500 dark:text-slate-400 gap-2">
        <Loader2 className="w-6 h-6 animate-spin text-violet-600 dark:text-violet-400" />
        <span className="text-sm">Building formatted document diff (tables & pictures)…</span>
      </div>
    )
  }

  if (!richHtml || !richHtml.available) {
    return (
      <div className="p-10 text-center text-sm text-slate-400">
        Formatted HTML diff is available for .docx documents.
      </div>
    )
  }

  const blocks = richHtml.blocks.filter((b) => !(onlyChanges && b.status === 'equal'))
  const hasChangedBlocks = richHtml.blocks.some((b) => b.status !== 'equal')
  const hasAnyAction = canRevert || Boolean(stageActionMode)

  const revertBanner = hasAnyAction && hasChangedBlocks && (
    <div className="mb-3 px-4 py-2 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300 shadow-sm">
      {stageActionMode === 'unstage' ? (
        <>
          <Minus className="w-3.5 h-3.5 text-amber-500 shrink-0" />
          <span>
            Click <strong className="text-slate-800 dark:text-slate-100">Unstage</strong> on any block/cell, or click any highlighted word to unstage just that word.
          </span>
        </>
      ) : (
        <>
          <Plus className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
          <span>
            Click <strong className="text-slate-800 dark:text-slate-100">Stage</strong> / <strong className="text-slate-800 dark:text-slate-100">Revert</strong> on any block/cell, or click any highlighted word to stage/revert just that word.
          </span>
        </>
      )}
    </div>
  )

  const renderWordInteractiveBlock = (
    b: RichHtmlDiffPayload['blocks'][number],
    paneMode: 'left' | 'right' | 'inline'
  ) => {
    const ws = b.word_spans
    const rev = b.revert_target
    if (
      !ws ||
      !hasAnyAction ||
      !rev ||
      rev.kind !== 'docx_block' ||
      rev.action !== 'modified' ||
      typeof rev.base_body_index !== 'number' ||
      typeof rev.compare_body_index !== 'number'
    ) {
      return null
    }
    const spans =
      paneMode === 'left'
        ? ws.left_spans
        : paneMode === 'right'
          ? ws.right_spans
          : ws.inline_spans
    const wordActions: WordSpanActions = {
      stageMode: stageActionMode,
      canRevert,
      busy: revertingKey !== null,
      activeOp: activeRichWord?.block === b.index ? activeRichWord.op : null,
      onSelectOp: (op) => setActiveRichWord(op === null ? null : { block: b.index, op }),
      onStageWord: (opIndex) =>
        onStageAction(`docx-word-stg-${b.index}-${opIndex}`, {
          kind: 'docx_word',
          base_body_index: rev.base_body_index!,
          compare_body_index: rev.compare_body_index!,
          op_indices: [opIndex],
          block_kind: rev.block_kind,
        }),
      onRevertWord: (opIndex) =>
        onRevert(`docx-word-rev-${b.index}-${opIndex}`, {
          kind: 'docx_word',
          base_body_index: rev.base_body_index!,
          compare_body_index: rev.compare_body_index!,
          op_indices: [opIndex],
          block_kind: rev.block_kind,
        }),
    }
    const cls =
      ws.tag === 'p'
        ? ws.bullet
          ? 'dg-li'
          : 'dg-p'
        : `dg-${ws.tag}`
    const Tag = (['h1', 'h2', 'h3', 'h4', 'p'].includes(ws.tag) ? ws.tag : 'p') as
      | 'h1'
      | 'h2'
      | 'h3'
      | 'h4'
      | 'p'
    return (
      <Tag className={cls} onClick={() => activeRichWord && setActiveRichWord(null)}>
        {ws.bullet ? '• ' : ''}
        <SpanList spans={spans} mode={paneMode} wordActions={wordActions} />
      </Tag>
    )
  }

  if (viewMode === 'inline') {
    return (
      <div className="p-6 bg-slate-100/70 dark:bg-slate-950 min-h-full">
        <div className="max-w-4xl mx-auto">
          {revertBanner}
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-sm p-8 dg-rich space-y-3">
            {blocks.length === 0 ? (
              <p className="text-center text-sm text-slate-400 py-8">No changes to display.</p>
            ) : (
              blocks.map((b) => {
                const blockKey = `docx-blk-inl-${b.index}`
                const blockStageKey = `docx-blk-inl-stg-${b.index}`
                return (
                  <div
                    key={b.index}
                    className={`group relative rounded-lg transition ${
                      b.status !== 'equal' && hasAnyAction ? 'pr-36 hover:ring-1 hover:ring-slate-200 dark:hover:ring-slate-700' : ''
                    }`}
                  >
                    {b.kind === 'table' && b.table_diff ? (
                      <RichDocxTableDiff
                        tableDiff={b.table_diff}
                        mode="inline"
                        baseLabel={baseLabel}
                        canRevert={canRevert}
                        stageActionMode={stageActionMode}
                        revertingKey={revertingKey}
                        onRevert={onRevert}
                        onStageAction={onStageAction}
                      />
                    ) : (
                      renderWordInteractiveBlock(b, 'inline') ?? (
                        <div dangerouslySetInnerHTML={{ __html: b.inline_html }} />
                      )
                    )}
                    {hasAnyAction && b.status !== 'equal' && b.revert_target && (
                      <div className="absolute top-1.5 right-1.5 inline-flex items-center gap-1 opacity-80 group-hover:opacity-100 transition">
                        {stageActionMode && (
                          <button
                            onClick={() => onStageAction(blockStageKey, b.revert_target!)}
                            disabled={revertingKey !== null}
                            className={`inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-semibold border shadow-sm disabled:opacity-40 transition ${
                              stageActionMode === 'unstage'
                                ? 'border-amber-300 dark:border-amber-700 bg-white/95 dark:bg-slate-800/95 text-amber-700 dark:text-amber-300 hover:bg-amber-50'
                                : 'border-emerald-300 dark:border-emerald-700 bg-white/95 dark:bg-slate-800/95 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50'
                            }`}
                            title={
                              stageActionMode === 'unstage'
                                ? `Unstage this ${b.kind}`
                                : `Stage this ${b.kind}`
                            }
                          >
                            {revertingKey === blockStageKey ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : stageActionMode === 'unstage' ? (
                              <Minus className="w-3 h-3" />
                            ) : (
                              <Plus className="w-3 h-3" />
                            )}
                            {stageActionMode === 'unstage' ? 'Unstage' : 'Stage'}
                          </button>
                        )}
                        {canRevert && (
                          <button
                            onClick={() => onRevert(blockKey, b.revert_target!)}
                            disabled={revertingKey !== null}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-semibold border border-rose-200 dark:border-rose-800 bg-white/95 dark:bg-slate-800/95 text-rose-700 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950/70 shadow-sm disabled:opacity-40 transition"
                            title={`Revert this ${b.kind} to ${baseLabel}`}
                          >
                            {revertingKey === blockKey ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <RotateCcw className="w-3 h-3" />
                            )}
                            Revert
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="bg-slate-100/70 dark:bg-slate-950 min-h-full p-5">
      <div className="max-w-7xl mx-auto">
        {revertBanner}
        <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
          <div className="grid grid-cols-2 border-b border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 text-xs font-semibold">
            <div className="px-5 py-2.5 border-r border-slate-200 dark:border-slate-800 text-rose-800 dark:text-rose-300">
              Base ({baseLabel}) — Formatted
            </div>
            <div className="px-5 py-2.5 text-emerald-800 dark:text-emerald-300">
              Compare ({compareLabel}) — Formatted
            </div>
          </div>
          <div className="divide-y divide-slate-100 dark:divide-slate-800 dg-rich">
            {blocks.length === 0 ? (
              <p className="text-center text-sm text-slate-400 py-10">No changes to display.</p>
            ) : (
              blocks.map((b) => {
                const blockKey = `docx-blk-sbs-${b.index}`
                const blockStageKey = `docx-blk-sbs-stg-${b.index}`
                return (
                  <div key={b.index} className="group grid grid-cols-2">
                    <div
                      className={`px-6 py-3 border-r border-slate-200 dark:border-slate-800 ${
                        b.status === 'del'
                          ? 'bg-rose-50/50 dark:bg-rose-950/25'
                          : b.status === 'add'
                            ? 'bg-slate-50/70 dark:bg-slate-950/50'
                            : ''
                      }`}
                    >
                      {b.kind === 'table' && b.table_diff ? (
                        <RichDocxTableDiff
                          tableDiff={b.table_diff}
                          mode="left"
                          baseLabel={baseLabel}
                          canRevert={false}
                          stageActionMode={null}
                          revertingKey={revertingKey}
                          onRevert={onRevert}
                          onStageAction={onStageAction}
                        />
                      ) : (
                        renderWordInteractiveBlock(b, 'left') ?? (
                          <div dangerouslySetInnerHTML={{ __html: b.left_html }} />
                        )
                      )}
                    </div>
                    <div
                      className={`relative px-6 py-3 ${
                        b.status !== 'equal' && hasAnyAction ? 'pr-36' : ''
                      } ${
                        b.status === 'add'
                          ? 'bg-emerald-50/50 dark:bg-emerald-950/25'
                          : b.status === 'del'
                            ? 'bg-slate-50/70 dark:bg-slate-950/50'
                            : ''
                      }`}
                    >
                      {b.kind === 'table' && b.table_diff ? (
                        <RichDocxTableDiff
                          tableDiff={b.table_diff}
                          mode="right"
                          baseLabel={baseLabel}
                          canRevert={canRevert}
                          stageActionMode={stageActionMode}
                          revertingKey={revertingKey}
                          onRevert={onRevert}
                          onStageAction={onStageAction}
                        />
                      ) : (
                        renderWordInteractiveBlock(b, 'right') ?? (
                          <div dangerouslySetInnerHTML={{ __html: b.right_html }} />
                        )
                      )}
                      {hasAnyAction && b.status !== 'equal' && b.revert_target && (
                        <div className="absolute top-2.5 right-2.5 inline-flex items-center gap-1 opacity-80 group-hover:opacity-100 transition">
                          {stageActionMode && (
                            <button
                              onClick={() => onStageAction(blockStageKey, b.revert_target!)}
                              disabled={revertingKey !== null}
                              className={`inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-semibold border shadow-sm disabled:opacity-40 transition ${
                                stageActionMode === 'unstage'
                                  ? 'border-amber-300 dark:border-amber-700 bg-white/95 dark:bg-slate-800/95 text-amber-700 dark:text-amber-300 hover:bg-amber-50'
                                  : 'border-emerald-300 dark:border-emerald-700 bg-white/95 dark:bg-slate-800/95 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50'
                              }`}
                              title={
                                stageActionMode === 'unstage'
                                  ? `Unstage this ${b.kind}`
                                  : `Stage this ${b.kind}`
                              }
                            >
                              {revertingKey === blockStageKey ? (
                                <Loader2 className="w-3 h-3 animate-spin" />
                              ) : stageActionMode === 'unstage' ? (
                                <Minus className="w-3 h-3" />
                              ) : (
                                <Plus className="w-3 h-3" />
                              )}
                              {stageActionMode === 'unstage' ? 'Unstage' : 'Stage'}
                            </button>
                          )}
                          {canRevert && (
                            <button
                              onClick={() => onRevert(blockKey, b.revert_target!)}
                              disabled={revertingKey !== null}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-semibold border border-rose-200 dark:border-rose-800 bg-white/95 dark:bg-slate-800/95 text-rose-700 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950/70 shadow-sm disabled:opacity-40 transition"
                              title={`Revert this ${b.kind} to ${baseLabel}`}
                            >
                              {revertingKey === blockKey ? (
                                <Loader2 className="w-3 h-3 animate-spin" />
                              ) : (
                                <RotateCcw className="w-3 h-3" />
                              )}
                              Revert
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                )
              })
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

export function SpreadsheetDiffView({
  sheet,
  viewMode,
  onlyChanges,
  searchQuery,
  baseLabel,
  compareLabel,
  canRevert,
  stageActionMode,
  revertingKey,
  onRevert,
  onStageAction,
}: {
  sheet: SheetDiff
  viewMode: 'side-by-side' | 'inline'
  onlyChanges: boolean
  searchQuery: string
  baseLabel: string
  compareLabel: string
  canRevert: boolean
  stageActionMode: StageActionMode
  revertingKey: string | null
  onRevert: (key: string, target: RevertTarget) => void
  onStageAction: (key: string, target: RevertTarget) => void
}) {
  const [syncZoom, setSyncZoom] = useState(true)
  const [baseZoom, setBaseZoom] = useState(100)
  const [compareZoom, setCompareZoom] = useState(100)
  const [activeSide, setActiveSide] = useState<'base' | 'compare'>('compare')

  const inlineTableRef = useRef<HTMLDivElement | null>(null)
  const leftTableRef = useRef<HTMLDivElement | null>(null)
  const rightTableRef = useRef<HTMLDivElement | null>(null)
  const syncingRef = useRef(false)

  const clampZoom = (v: number) => Math.max(65, Math.min(240, Math.round(v)))

  const applyGridZoom = (side: 'base' | 'compare' | 'both', updater: (z: number) => number) => {
    if (side === 'both' || syncZoom) {
      setBaseZoom((z) => clampZoom(updater(z)))
      setCompareZoom((z) => clampZoom(updater(z)))
    } else if (side === 'base') {
      setBaseZoom((z) => clampZoom(updater(z)))
    } else {
      setCompareZoom((z) => clampZoom(updater(z)))
    }
  }

  // Native non-passive wheel listeners so Ctrl+Scroll zooms ONLY the spreadsheet pane, never the whole browser page
  const applyRef = useRef(applyGridZoom)
  applyRef.current = applyGridZoom

  useEffect(() => {
    const findOuter = (node: HTMLElement): HTMLElement | null => {
      let cur = node.parentElement
      while (cur) {
        const oy = window.getComputedStyle(cur).overflowY
        if ((oy === 'auto' || oy === 'scroll') && cur.scrollHeight > cur.clientHeight + 1) {
          return cur
        }
        cur = cur.parentElement
      }
      return (document.scrollingElement as HTMLElement | null) ?? null
    }

    const attach = (el: HTMLDivElement | null, side: 'base' | 'compare' | 'both') => {
      if (!el) return () => {}
      const handler = (e: WheelEvent) => {
        if (e.ctrlKey || e.metaKey) {
          e.preventDefault()
          e.stopPropagation()
          if (side === 'base' || side === 'compare') setActiveSide(side)
          applyRef.current(side, (z) => z + (e.deltaY < 0 ? 15 : -15))
          return
        }
        const outer = findOuter(el)
        if (!outer) return
        const norm = (v: number) =>
          e.deltaMode === 1 ? v * 32 : e.deltaMode === 2 ? v * Math.max(240, outer.clientHeight * 0.85) : v
        if (e.shiftKey) {
          const raw = e.deltaY !== 0 ? e.deltaY : e.deltaX
          if (raw !== 0) {
            e.preventDefault()
            e.stopPropagation()
            outer.scrollTop += norm(raw)
          }
          return
        }
        if (e.deltaY !== 0 && Math.abs(e.deltaY) >= Math.abs(e.deltaX)) {
          const dy = norm(e.deltaY)
          const maxInner = Math.max(0, el.scrollHeight - el.clientHeight)
          if (maxInner <= 1) {
            e.preventDefault()
            e.stopPropagation()
            outer.scrollTop += dy
          } else if (dy > 0 && maxInner - el.scrollTop <= 1.5) {
            e.preventDefault()
            e.stopPropagation()
            outer.scrollTop += dy
          } else if (dy < 0 && el.scrollTop <= 1.5) {
            e.preventDefault()
            e.stopPropagation()
            outer.scrollTop += dy
          }
        }
      }
      el.addEventListener('wheel', handler, { passive: false })
      return () => el.removeEventListener('wheel', handler)
    }

    const cleanInline = attach(inlineTableRef.current, 'both')
    const cleanLeft = attach(leftTableRef.current, 'base')
    const cleanRight = attach(rightTableRef.current, 'compare')
    return () => {
      cleanInline()
      cleanLeft()
      cleanRight()
    }
  }, [viewMode, sheet.name])

  const syncTableScroll = (source: 'left' | 'right') => {
    if (!syncZoom || syncingRef.current) return
    const src = source === 'left' ? leftTableRef.current : rightTableRef.current
    const dst = source === 'left' ? rightTableRef.current : leftTableRef.current
    if (!src || !dst) return
    syncingRef.current = true
    dst.scrollLeft = src.scrollLeft
    dst.scrollTop = src.scrollTop
    requestAnimationFrame(() => {
      syncingRef.current = false
    })
  }

  const q = searchQuery.trim().toLowerCase()
  const rows = sheet.rows.filter((r) => {
    if (onlyChanges && r.status === 'equal') return false
    if (q) {
      return r.cells.some(
        (c) => c.old_value.toLowerCase().includes(q) || c.new_value.toLowerCase().includes(q)
      )
    }
    return true
  })

  if (rows.length === 0) {
    return (
      <div className="p-10 text-center text-sm text-slate-400">
        No matching rows in sheet "{sheet.name}".
      </div>
    )
  }

  const makeCellStyle = (zoomVal: number): React.CSSProperties => ({
    fontSize: `${Math.round((12 * zoomVal) / 100)}px`,
    padding: `${Math.max(4, Math.round((7 * zoomVal) / 100))}px ${Math.max(6, Math.round((11 * zoomVal) / 100))}px`,
  })

  const baseCellStyle = makeCellStyle(baseZoom)
  const compareCellStyle = makeCellStyle(compareZoom)
  const displayedZoom = syncZoom ? compareZoom : activeSide === 'base' ? baseZoom : compareZoom

  const handleToggleSyncZoom = () => {
    setSyncZoom((prev) => {
      const next = !prev
      if (next) {
        const target = activeSide === 'base' ? baseZoom : compareZoom
        setBaseZoom(target)
        setCompareZoom(target)
      }
      return next
    })
  }

  const zoomToolbar = (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs">
      <div className="flex flex-wrap items-center gap-3 text-slate-500 dark:text-slate-400">
        <span className="font-semibold text-slate-700 dark:text-slate-200">Sheet: {sheet.name}</span>
        <span>• {sheet.stats.modified_cells} modified</span>
        <span className="text-emerald-600 dark:text-emerald-400">+{sheet.stats.added_cells} added</span>
        <span className="text-rose-600 dark:text-rose-400">-{sheet.stats.removed_cells} cleared</span>
        {(canRevert || stageActionMode) && sheet.status !== 'equal' && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-indigo-50 dark:bg-indigo-950/50 border border-indigo-200 dark:border-indigo-800 text-indigo-700 dark:text-indigo-300 text-[11px] font-medium">
            {stageActionMode === 'unstage' ? (
              <>
                <Minus className="w-3 h-3" />
                Click − on any cell or row to unstage
              </>
            ) : (
              <>
                <Plus className="w-3 h-3" />
                Click + to stage or ↩ to revert any changed cell or row
              </>
            )}
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {viewMode === 'side-by-side' && (
          <button
            onClick={handleToggleSyncZoom}
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs font-medium transition ${
              syncZoom
                ? 'bg-emerald-50 dark:bg-emerald-950/60 border-emerald-200 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300'
                : 'bg-white dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700'
            }`}
            title={
              syncZoom
                ? 'Sync Zoom ON: zooming one sheet also zooms & scrolls the other sheet'
                : 'Sync Zoom OFF: Base and Compare sheets zoom independently'
            }
          >
            {syncZoom ? <Link2 className="w-3.5 h-3.5" /> : <Unlink2 className="w-3.5 h-3.5" />}
            {syncZoom ? 'Sync Zoom' : 'Independent Zoom'}
          </button>
        )}

        <div className="hidden sm:inline-flex items-center rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 p-0.5">
          {[80, 100, 125, 150, 180].map((preset) => (
            <button
              key={preset}
              onClick={() => applyGridZoom(syncZoom ? 'both' : activeSide, () => preset)}
              className={`px-2 py-0.5 rounded text-[11px] font-medium transition ${
                displayedZoom === preset
                  ? 'bg-white dark:bg-slate-700 text-emerald-700 dark:text-emerald-300 shadow-sm'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
              }`}
            >
              {preset}%
            </button>
          ))}
        </div>

        <div className="inline-flex items-center rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 overflow-hidden">
          <button
            onClick={() => applyGridZoom(syncZoom ? 'both' : activeSide, (z) => z - 15)}
            className="p-1.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
            title="Zoom out grid (or Ctrl + Scroll over sheet)"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <span className="px-2 text-[11px] font-mono text-slate-700 dark:text-slate-200 border-x border-slate-200 dark:border-slate-700 min-w-[44px] text-center">
            {displayedZoom}%
          </span>
          <button
            onClick={() => applyGridZoom(syncZoom ? 'both' : activeSide, (z) => z + 15)}
            className="p-1.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
            title="Zoom in grid (or Ctrl + Scroll over sheet)"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>
          {(baseZoom !== 100 || compareZoom !== 100) && (
            <button
              onClick={() => applyGridZoom('both', () => 100)}
              className="p-1.5 border-l border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-500 dark:text-slate-400"
              title="Reset zoom to 100%"
            >
              <Maximize2 className="w-3 h-3" />
            </button>
          )}
        </div>
      </div>
    </div>
  )

  if (viewMode === 'inline') {
    return (
      <div className="p-4">
        {zoomToolbar}
        <div
          ref={inlineTableRef}
          tabIndex={0}
          className="border border-slate-200 dark:border-slate-800 rounded-xl overflow-auto max-h-[72vh] shadow-sm focus:outline-none focus:ring-2 focus:ring-emerald-500/30"
        >
          <table className="w-full border-collapse">
            <thead className="sticky top-0 z-10">
              <tr className="bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-b border-slate-200 dark:border-slate-700">
                <th style={compareCellStyle} className="w-10 text-center font-mono border-r border-slate-200 dark:border-slate-700">
                  #
                </th>
                {sheet.columns.map((col) => (
                  <th
                    key={col}
                    style={compareCellStyle}
                    className="text-left font-mono border-r border-slate-200 dark:border-slate-700 last:border-r-0 whitespace-nowrap"
                  >
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {rows.map((row) => {
                const rowRevKey = `sheet-inl-row-${sheet.name}-${row.row_number}`
                return (
                  <tr
                    key={row.row_number}
                    className={
                      row.row_number === 1
                        ? 'bg-slate-50/80 dark:bg-slate-800/50 font-semibold'
                        : 'hover:bg-slate-50/60 dark:hover:bg-slate-800/30'
                    }
                  >
                    <td
                      style={compareCellStyle}
                      className="text-center font-mono text-slate-400 bg-slate-50 dark:bg-slate-950 border-r border-slate-200 dark:border-slate-800 whitespace-nowrap"
                    >
                      <div className="inline-flex items-center gap-1">
                        <span>{row.row_number}</span>
                        {stageActionMode && row.status !== 'equal' && (
                          <button
                            onClick={() =>
                              onStageAction(`sheet-inl-row-stg-${sheet.name}-${row.row_number}`, {
                                kind: 'sheet_row',
                                sheet: sheet.name,
                                row: row.row_number,
                              })
                            }
                            disabled={revertingKey !== null}
                            className={`p-0.5 rounded disabled:opacity-40 transition ${
                              stageActionMode === 'unstage'
                                ? 'text-amber-600 dark:text-amber-400 hover:bg-amber-100 dark:hover:bg-amber-950/70'
                                : 'text-emerald-600 dark:text-emerald-400 hover:bg-emerald-100 dark:hover:bg-emerald-950/70'
                            }`}
                            title={
                              stageActionMode === 'unstage'
                                ? `Unstage row ${row.row_number} in "${sheet.name}"`
                                : `Stage row ${row.row_number} in "${sheet.name}"`
                            }
                          >
                            {revertingKey === `sheet-inl-row-stg-${sheet.name}-${row.row_number}` ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : stageActionMode === 'unstage' ? (
                              <Minus className="w-3 h-3" />
                            ) : (
                              <Plus className="w-3 h-3" />
                            )}
                          </button>
                        )}
                        {canRevert && row.status !== 'equal' && (
                          <button
                            onClick={() =>
                              onRevert(rowRevKey, {
                                kind: 'sheet_row',
                                sheet: sheet.name,
                                row: row.row_number,
                              })
                            }
                            disabled={revertingKey !== null}
                            className="p-0.5 rounded text-rose-600 dark:text-rose-400 hover:bg-rose-100 dark:hover:bg-rose-950/70 disabled:opacity-40 transition"
                            title={`Revert entire row ${row.row_number} in "${sheet.name}" to ${baseLabel}`}
                          >
                            {revertingKey === rowRevKey ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <RotateCcw className="w-3 h-3" />
                            )}
                          </button>
                        )}
                      </div>
                    </td>
                    {row.cells.map((cell) => {
                      const cellBg =
                        cell.status === 'modified'
                          ? 'bg-amber-50 dark:bg-amber-950/30'
                          : cell.status === 'add'
                            ? 'bg-emerald-50 dark:bg-emerald-950/30'
                            : cell.status === 'del'
                              ? 'bg-rose-50 dark:bg-rose-950/30'
                              : ''
                      const cellRevKey = `sheet-inl-cell-${sheet.name}-${row.row_number}-${cell.col}`
                      return (
                        <td
                          key={cell.col}
                          style={compareCellStyle}
                          className={`group/cell border-r border-slate-200 dark:border-slate-800 last:border-r-0 align-top whitespace-nowrap ${cellBg}`}
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <div>
                              {cell.status === 'equal' && (
                                <span className="text-slate-700 dark:text-slate-300">{cell.new_value}</span>
                              )}
                              {cell.status === 'add' && (
                                <span className="text-emerald-800 dark:text-emerald-200 font-medium bg-emerald-100 dark:bg-emerald-900/70 px-1 py-0.5 rounded">
                                  + {cell.new_value}
                                </span>
                              )}
                              {cell.status === 'del' && (
                                <span className="text-rose-800 dark:text-rose-200 line-through bg-rose-100 dark:bg-rose-900/70 px-1 py-0.5 rounded">
                                  {cell.old_value}
                                </span>
                              )}
                              {cell.status === 'modified' && (
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="text-rose-800 dark:text-rose-200 line-through bg-rose-100 dark:bg-rose-900/70 px-1 py-0.5 rounded">
                                    {cell.old_value}
                                  </span>
                                  <span className="text-slate-400">→</span>
                                  <span className="text-emerald-900 dark:text-emerald-200 font-semibold bg-emerald-100 dark:bg-emerald-900/70 px-1 py-0.5 rounded">
                                    {cell.new_value}
                                  </span>
                                </div>
                              )}
                            </div>
                            {(canRevert || stageActionMode) && cell.status !== 'equal' && (
                              <div className="shrink-0 inline-flex items-center gap-0.5 opacity-65 group-hover/cell:opacity-100 transition">
                                {stageActionMode && (
                                  <button
                                    onClick={() =>
                                      onStageAction(`sheet-inl-cell-stg-${sheet.name}-${row.row_number}-${cell.col}`, {
                                        kind: 'sheet_cell',
                                        sheet: sheet.name,
                                        row: row.row_number,
                                        col: cell.col,
                                      })
                                    }
                                    disabled={revertingKey !== null}
                                    className={`p-0.5 rounded border bg-white/90 dark:bg-slate-800 disabled:opacity-40 transition ${
                                      stageActionMode === 'unstage'
                                        ? 'border-amber-300 dark:border-amber-700 text-amber-600 dark:text-amber-300 hover:bg-amber-50'
                                        : 'border-emerald-300 dark:border-emerald-700 text-emerald-600 dark:text-emerald-300 hover:bg-emerald-50'
                                    }`}
                                    title={
                                      stageActionMode === 'unstage'
                                        ? `Unstage cell ${cell.col}${row.row_number}`
                                        : `Stage cell ${cell.col}${row.row_number}`
                                    }
                                  >
                                    {revertingKey === `sheet-inl-cell-stg-${sheet.name}-${row.row_number}-${cell.col}` ? (
                                      <Loader2 className="w-3 h-3 animate-spin" />
                                    ) : stageActionMode === 'unstage' ? (
                                      <Minus className="w-3 h-3" />
                                    ) : (
                                      <Plus className="w-3 h-3" />
                                    )}
                                  </button>
                                )}
                                {canRevert && (
                                  <button
                                    onClick={() =>
                                      onRevert(cellRevKey, {
                                        kind: 'sheet_cell',
                                        sheet: sheet.name,
                                        row: row.row_number,
                                        col: cell.col,
                                      })
                                    }
                                    disabled={revertingKey !== null}
                                    className="p-0.5 rounded border border-rose-200 dark:border-rose-700 bg-white/90 dark:bg-slate-800 text-rose-600 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950 disabled:opacity-40 transition"
                                    title={`Revert ${cell.col}${row.row_number} to "${cell.old_value || '(empty)'}" (${baseLabel})`}
                                  >
                                    {revertingKey === cellRevKey ? (
                                      <Loader2 className="w-3 h-3 animate-spin" />
                                    ) : (
                                      <RotateCcw className="w-3 h-3" />
                                    )}
                                  </button>
                                )}
                              </div>
                            )}
                          </div>
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>
    )
  }

  return (
    <div className="p-4">
      {zoomToolbar}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        {/* Base Sheet */}
        <div
          onMouseDown={() => setActiveSide('base')}
          className={`border rounded-xl overflow-hidden shadow-sm transition ${
            !syncZoom && activeSide === 'base'
              ? 'border-indigo-500 ring-2 ring-indigo-500/20'
              : 'border-slate-200 dark:border-slate-800'
          }`}
        >
          <div className="px-3.5 py-2 bg-rose-50/70 dark:bg-rose-950/40 border-b border-slate-200 dark:border-slate-800 text-xs font-semibold text-rose-900 dark:text-rose-300 flex items-center justify-between">
            <span>Base ({baseLabel}) — {sheet.name}</span>
            {!syncZoom && (
              <div className="inline-flex items-center rounded-md border border-rose-200 dark:border-rose-800 bg-white dark:bg-slate-900 overflow-hidden text-[11px]">
                <button
                  onClick={() => applyGridZoom('base', (z) => z - 15)}
                  className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  −
                </button>
                <button
                  onClick={() => applyGridZoom('base', () => 100)}
                  className="px-1.5 py-0.5 font-mono border-x border-rose-200 dark:border-rose-800"
                >
                  {baseZoom}%
                </button>
                <button
                  onClick={() => applyGridZoom('base', (z) => z + 15)}
                  className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  +
                </button>
              </div>
            )}
          </div>
          <div
            ref={leftTableRef}
            tabIndex={0}
            onFocus={() => setActiveSide('base')}
            onScroll={() => syncTableScroll('left')}
            className="overflow-auto max-h-[68vh] focus:outline-none"
          >
            <table className="w-full border-collapse">
              <thead className="sticky top-0 z-10">
                <tr className="bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-b border-slate-200 dark:border-slate-700">
                  <th style={baseCellStyle} className="w-9 text-center font-mono border-r border-slate-200 dark:border-slate-700">
                    #
                  </th>
                  {sheet.columns.map((col) => (
                    <th
                      key={col}
                      style={baseCellStyle}
                      className="text-left font-mono border-r border-slate-200 dark:border-slate-700 last:border-r-0 whitespace-nowrap"
                    >
                      {col}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {rows.map((row) => (
                  <tr
                    key={row.row_number}
                    className={row.row_number === 1 ? 'bg-slate-50 dark:bg-slate-800/50 font-semibold' : ''}
                  >
                    <td
                      style={baseCellStyle}
                      className="text-center font-mono text-slate-400 bg-slate-50 dark:bg-slate-950 border-r border-slate-200 dark:border-slate-800"
                    >
                      {row.row_number}
                    </td>
                    {row.cells.map((cell) => (
                      <td
                        key={cell.col}
                        style={baseCellStyle}
                        className={`border-r border-slate-200 dark:border-slate-800 last:border-r-0 whitespace-nowrap ${
                          cell.status === 'del' || cell.status === 'modified'
                            ? 'bg-rose-100/80 dark:bg-rose-950/60 text-rose-950 dark:text-rose-200 font-medium'
                            : cell.status === 'add'
                              ? 'bg-slate-50 dark:bg-slate-950/50 text-slate-300 dark:text-slate-700'
                              : 'text-slate-700 dark:text-slate-300'
                        }`}
                      >
                        {cell.old_value}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Compare Sheet */}
        <div
          onMouseDown={() => setActiveSide('compare')}
          className={`border rounded-xl overflow-hidden shadow-sm transition ${
            !syncZoom && activeSide === 'compare'
              ? 'border-indigo-500 ring-2 ring-indigo-500/20'
              : 'border-slate-200 dark:border-slate-800'
          }`}
        >
          <div className="px-3.5 py-2 bg-emerald-50/70 dark:bg-emerald-950/40 border-b border-slate-200 dark:border-slate-800 text-xs font-semibold text-emerald-900 dark:text-emerald-300 flex items-center justify-between">
            <span>Compare ({compareLabel}) — {sheet.name}</span>
            {!syncZoom && (
              <div className="inline-flex items-center rounded-md border border-emerald-200 dark:border-emerald-800 bg-white dark:bg-slate-900 overflow-hidden text-[11px]">
                <button
                  onClick={() => applyGridZoom('compare', (z) => z - 15)}
                  className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  −
                </button>
                <button
                  onClick={() => applyGridZoom('compare', () => 100)}
                  className="px-1.5 py-0.5 font-mono border-x border-emerald-200 dark:border-emerald-800"
                >
                  {compareZoom}%
                </button>
                <button
                  onClick={() => applyGridZoom('compare', (z) => z + 15)}
                  className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  +
                </button>
              </div>
            )}
          </div>
          <div
            ref={rightTableRef}
            tabIndex={0}
            onFocus={() => setActiveSide('compare')}
            onScroll={() => syncTableScroll('right')}
            className="overflow-auto max-h-[68vh] focus:outline-none"
          >
            <table className="w-full border-collapse">
              <thead className="sticky top-0 z-10">
                <tr className="bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-b border-slate-200 dark:border-slate-700">
                  <th style={compareCellStyle} className="w-9 text-center font-mono border-r border-slate-200 dark:border-slate-700">
                    #
                  </th>
                  {sheet.columns.map((col) => (
                    <th
                      key={col}
                      style={compareCellStyle}
                      className="text-left font-mono border-r border-slate-200 dark:border-slate-700 last:border-r-0 whitespace-nowrap"
                    >
                      {col}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {rows.map((row) => {
                  const rowRevKey = `sheet-sbs-row-${sheet.name}-${row.row_number}`
                  return (
                    <tr
                      key={row.row_number}
                      className={row.row_number === 1 ? 'bg-slate-50 dark:bg-slate-800/50 font-semibold' : ''}
                    >
                      <td
                        style={compareCellStyle}
                        className="text-center font-mono text-slate-400 bg-slate-50 dark:bg-slate-950 border-r border-slate-200 dark:border-slate-800 whitespace-nowrap"
                      >
                        <div className="inline-flex items-center gap-1">
                          <span>{row.row_number}</span>
                          {stageActionMode && row.status !== 'equal' && (
                            <button
                              onClick={() =>
                                onStageAction(`sheet-sbs-row-stg-${sheet.name}-${row.row_number}`, {
                                  kind: 'sheet_row',
                                  sheet: sheet.name,
                                  row: row.row_number,
                                })
                              }
                              disabled={revertingKey !== null}
                              className={`p-0.5 rounded disabled:opacity-40 transition ${
                                stageActionMode === 'unstage'
                                  ? 'text-amber-600 dark:text-amber-400 hover:bg-amber-100 dark:hover:bg-amber-950/70'
                                  : 'text-emerald-600 dark:text-emerald-400 hover:bg-emerald-100 dark:hover:bg-emerald-950/70'
                              }`}
                              title={
                                stageActionMode === 'unstage'
                                  ? `Unstage row ${row.row_number} in "${sheet.name}"`
                                  : `Stage row ${row.row_number} in "${sheet.name}"`
                              }
                            >
                              {revertingKey === `sheet-sbs-row-stg-${sheet.name}-${row.row_number}` ? (
                                <Loader2 className="w-3 h-3 animate-spin" />
                              ) : stageActionMode === 'unstage' ? (
                                <Minus className="w-3 h-3" />
                              ) : (
                                <Plus className="w-3 h-3" />
                              )}
                            </button>
                          )}
                          {canRevert && row.status !== 'equal' && (
                            <button
                              onClick={() =>
                                onRevert(rowRevKey, {
                                  kind: 'sheet_row',
                                  sheet: sheet.name,
                                  row: row.row_number,
                                })
                              }
                              disabled={revertingKey !== null}
                              className="p-0.5 rounded text-rose-600 dark:text-rose-400 hover:bg-rose-100 dark:hover:bg-rose-950/70 disabled:opacity-40 transition"
                              title={`Revert entire row ${row.row_number} in "${sheet.name}" to ${baseLabel}`}
                            >
                              {revertingKey === rowRevKey ? (
                                <Loader2 className="w-3 h-3 animate-spin" />
                              ) : (
                                <RotateCcw className="w-3 h-3" />
                              )}
                            </button>
                          )}
                        </div>
                      </td>
                      {row.cells.map((cell) => {
                        const cellRevKey = `sheet-sbs-cell-${sheet.name}-${row.row_number}-${cell.col}`
                        return (
                          <td
                            key={cell.col}
                            style={compareCellStyle}
                            className={`group/cell border-r border-slate-200 dark:border-slate-800 last:border-r-0 whitespace-nowrap ${
                              cell.status === 'add' || cell.status === 'modified'
                                ? 'bg-emerald-100/80 dark:bg-emerald-950/60 text-emerald-950 dark:text-emerald-200 font-medium'
                                : cell.status === 'del'
                                  ? 'bg-rose-50/70 dark:bg-rose-950/30 text-slate-400 dark:text-slate-500'
                                  : 'text-slate-700 dark:text-slate-300'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-1.5">
                              <span>
                                {cell.status === 'del' ? (
                                  <span className="italic text-[11px] opacity-70">(cleared)</span>
                                ) : (
                                  cell.new_value
                                )}
                              </span>
                              {(canRevert || stageActionMode) && cell.status !== 'equal' && (
                                <div className="shrink-0 inline-flex items-center gap-0.5 opacity-65 group-hover/cell:opacity-100 transition">
                                  {stageActionMode && (
                                    <button
                                      onClick={() =>
                                        onStageAction(`sheet-sbs-cell-stg-${sheet.name}-${row.row_number}-${cell.col}`, {
                                          kind: 'sheet_cell',
                                          sheet: sheet.name,
                                          row: row.row_number,
                                          col: cell.col,
                                        })
                                      }
                                      disabled={revertingKey !== null}
                                      className={`p-0.5 rounded border bg-white/90 dark:bg-slate-800 disabled:opacity-40 transition ${
                                        stageActionMode === 'unstage'
                                          ? 'border-amber-300 dark:border-amber-700 text-amber-600 dark:text-amber-300 hover:bg-amber-50'
                                          : 'border-emerald-300 dark:border-emerald-700 text-emerald-600 dark:text-emerald-300 hover:bg-emerald-50'
                                      }`}
                                      title={
                                        stageActionMode === 'unstage'
                                          ? `Unstage cell ${cell.col}${row.row_number}`
                                          : `Stage cell ${cell.col}${row.row_number}`
                                      }
                                    >
                                      {revertingKey === `sheet-sbs-cell-stg-${sheet.name}-${row.row_number}-${cell.col}` ? (
                                        <Loader2 className="w-3 h-3 animate-spin" />
                                      ) : stageActionMode === 'unstage' ? (
                                        <Minus className="w-3 h-3" />
                                      ) : (
                                        <Plus className="w-3 h-3" />
                                      )}
                                    </button>
                                  )}
                                  {canRevert && (
                                    <button
                                      onClick={() =>
                                        onRevert(cellRevKey, {
                                          kind: 'sheet_cell',
                                          sheet: sheet.name,
                                          row: row.row_number,
                                          col: cell.col,
                                        })
                                      }
                                      disabled={revertingKey !== null}
                                      className="p-0.5 rounded border border-rose-200 dark:border-rose-700 bg-white/90 dark:bg-slate-800 text-rose-600 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950 disabled:opacity-40 transition"
                                      title={`Revert ${cell.col}${row.row_number} to "${cell.old_value || '(empty)'}" (${baseLabel})`}
                                    >
                                      {revertingKey === cellRevKey ? (
                                        <Loader2 className="w-3 h-3 animate-spin" />
                                      ) : (
                                        <RotateCcw className="w-3 h-3" />
                                      )}
                                    </button>
                                  )}
                                </div>
                              )}
                            </div>
                          </td>
                        )
                      })}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  )
}
