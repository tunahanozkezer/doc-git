import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  ArrowLeft,
  ArrowLeftRight,
  CheckCircle2,
  Columns2,
  Eye,
  FileDiff,
  FileText,
  Filter,
  LayoutTemplate,
  Loader2,
  Rows3,
  Search,
  ShieldCheck,
  Table2,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api'
import type {
  DiffPayload,
  RichHtmlDiffPayload,
  SheetDiff,
  VisualDiffPayload,
} from '../types'
import {
  FormattedHtmlDiffPane,
  SpanList,
  SpreadsheetDiffView,
  VISUAL_EXTENSIONS,
} from './DiffViewer'
import { FileCategoryIcon, formatBytes } from './FileBadge'
import { VisualDiffPane } from './VisualDiffPane'

interface QuickCompareViewProps {
  hasGitRepo: boolean
  onBackToRepo?: () => void
}

type ContentMode = 'visual' | 'formatted' | 'grid' | 'text'

const NOOP = () => {}

function getExtension(filename: string): string {
  const idx = filename.lastIndexOf('.')
  return idx >= 0 ? filename.slice(idx).toLowerCase() : ''
}

function guessCategoryFromName(filename: string): string {
  const ext = getExtension(filename)
  if (['.docx', '.odt', '.rtf'].includes(ext)) return 'word'
  if (ext === '.pdf') return 'pdf'
  if (['.xlsx', '.xlsm', '.xls', '.ods', '.csv', '.tsv'].includes(ext)) return 'spreadsheet'
  if (['.pptx', '.ppt', '.odp'].includes(ext)) return 'presentation'
  return 'text'
}

export function QuickCompareView({ hasGitRepo, onBackToRepo }: QuickCompareViewProps) {
  const [baseFile, setBaseFile] = useState<File | null>(null)
  const [compareFile, setCompareFile] = useState<File | null>(null)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [swapped, setSwapped] = useState(false)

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

  const [dragTarget, setDragTarget] = useState<'base' | 'compare' | 'both' | null>(null)

  const baseInputRef = useRef<HTMLInputElement | null>(null)
  const compareInputRef = useRef<HTMLInputElement | null>(null)
  const rowRefs = useRef<Record<number, HTMLElement | null>>({})
  const sessionIdRef = useRef<string | null>(null)
  sessionIdRef.current = sessionId

  const effectiveBase = swapped ? compareFile : baseFile
  const effectiveCompare = swapped ? baseFile : compareFile

  const baseExt = effectiveBase ? getExtension(effectiveBase.name) : ''
  const compExt = effectiveCompare ? getExtension(effectiveCompare.name) : ''
  const supportsVisual = Boolean(
    effectiveBase &&
      effectiveCompare &&
      VISUAL_EXTENSIONS.has(baseExt) &&
      VISUAL_EXTENSIONS.has(compExt)
  )
  const supportsFormattedHtml = Boolean(baseExt === '.docx' && compExt === '.docx')
  const hasSheetDiffs = Boolean(diff?.sheet_diffs && diff.sheet_diffs.length > 0)

  // Upload & create ephemeral compare session whenever the selected file pair changes
  useEffect(() => {
    if (!baseFile || !compareFile) {
      return
    }
    let cancelled = false
    const prevSession = sessionIdRef.current

    setLoading(true)
    setError(null)
    setVisual(null)
    setVisualError(null)
    setRichHtml(null)
    setSwapped(false)

    const bExt = getExtension(baseFile.name)
    const cExt = getExtension(compareFile.name)
    if (VISUAL_EXTENSIONS.has(bExt) && VISUAL_EXTENSIONS.has(cExt)) {
      setContentMode('visual')
    } else if (
      ['.csv', '.tsv', '.xlsx', '.xlsm', '.ods'].includes(bExt) ||
      ['.csv', '.tsv', '.xlsx', '.xlsm', '.ods'].includes(cExt)
    ) {
      setContentMode('grid')
    } else {
      setContentMode('text')
    }

    api
      .createCompareSession(baseFile, compareFile)
      .then((res) => {
        if (cancelled) {
          api.deleteCompareSession(res.session_id).catch(() => {})
          return
        }
        setSessionId(res.session_id)
        setDiff(res.diff)
        if (res.diff.sheet_diffs && res.diff.sheet_diffs.length > 0) {
          const firstChanged = res.diff.sheet_diffs.find((s) => s.status !== 'equal')
          setActiveSheet((firstChanged ?? res.diff.sheet_diffs[0]).name)
        } else {
          setActiveSheet('')
        }
        if (prevSession && prevSession !== res.session_id) {
          api.deleteCompareSession(prevSession).catch(() => {})
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err))
          setDiff(null)
          setSessionId(null)
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [baseFile, compareFile])

  // Reload text/sheet diff when user clicks Swap on an existing session
  useEffect(() => {
    if (!sessionId || !swapped) return
    let cancelled = false
    setLoading(true)
    setError(null)
    setVisual(null)
    setVisualError(null)
    setRichHtml(null)

    api
      .getCompareDiff(sessionId, true)
      .then((payload) => {
        if (cancelled) return
        setDiff(payload)
        if (payload.sheet_diffs && payload.sheet_diffs.length > 0) {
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
  }, [sessionId, swapped])

  // Load Visual Page diff on demand
  useEffect(() => {
    if (!sessionId || contentMode !== 'visual' || !supportsVisual) return
    let cancelled = false
    setVisualLoading(true)
    setVisualError(null)
    api
      .getCompareVisualDiff(sessionId, swapped)
      .then((payload) => {
        if (cancelled) return
        setVisual(payload)
        if (!payload.available) {
          if (supportsFormattedHtml) setContentMode('formatted')
          else if (diff?.sheet_diffs && diff.sheet_diffs.length > 0) setContentMode('grid')
          else setContentMode('text')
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
  }, [sessionId, swapped, contentMode, supportsVisual, supportsFormattedHtml, visualRetryToken])

  // Load Formatted HTML diff for .docx pairs
  useEffect(() => {
    if (!sessionId || contentMode !== 'formatted' || !supportsFormattedHtml) return
    let cancelled = false
    setRichLoading(true)
    api
      .getCompareRichHtmlDiff(sessionId, swapped)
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
  }, [sessionId, swapped, contentMode, supportsFormattedHtml])

  // Clean up ephemeral session when unmounted
  useEffect(() => {
    return () => {
      if (sessionIdRef.current) {
        api.deleteCompareSession(sessionIdRef.current).catch(() => {})
      }
    }
  }, [])

  const handleSwap = useCallback(() => {
    if (sessionId) {
      if (swapped) {
        // Swapping back to unswapped: reload unswapped diff directly
        setSwapped(false)
        setLoading(true)
        setVisual(null)
        setVisualError(null)
        setRichHtml(null)
        api
          .getCompareDiff(sessionId, false)
          .then((payload) => {
            setDiff(payload)
            if (payload.sheet_diffs && payload.sheet_diffs.length > 0) {
              const firstChanged = payload.sheet_diffs.find((s) => s.status !== 'equal')
              setActiveSheet((firstChanged ?? payload.sheet_diffs[0]).name)
            }
          })
          .catch((err) => setError(err instanceof Error ? err.message : String(err)))
          .finally(() => setLoading(false))
      } else {
        setSwapped(true)
      }
    } else {
      const prevBase = baseFile
      setBaseFile(compareFile)
      setCompareFile(prevBase)
    }
  }, [sessionId, swapped, baseFile, compareFile])

  const handleClear = useCallback(() => {
    if (sessionIdRef.current) {
      api.deleteCompareSession(sessionIdRef.current).catch(() => {})
    }
    setBaseFile(null)
    setCompareFile(null)
    setSessionId(null)
    setSwapped(false)
    setDiff(null)
    setVisual(null)
    setVisualError(null)
    setRichHtml(null)
    setError(null)
    setSearchQuery('')
    setOnlyChanges(false)
  }, [])

  const assignFile = useCallback(
    (slot: 'base' | 'compare', file: File) => {
      if (swapped) {
        // Normalize swapped state before replacing a file so the visual slot matches what the user expects
        const currentBase = effectiveBase
        const currentCompare = effectiveCompare
        setSwapped(false)
        if (slot === 'base') {
          setBaseFile(file)
          setCompareFile(currentCompare)
        } else {
          setBaseFile(currentBase)
          setCompareFile(file)
        }
      } else {
        if (slot === 'base') setBaseFile(file)
        else setCompareFile(file)
      }
    },
    [swapped, effectiveBase, effectiveCompare]
  )

  const handleDropFiles = useCallback(
    (slot: 'base' | 'compare' | 'both', files: FileList | null) => {
      setDragTarget(null)
      if (!files || files.length === 0) return
      if (files.length >= 2) {
        // Sort naturally so e.g. Report_v1.docx -> Base and Report_v2.docx -> Compare
        const sorted = Array.from(files)
          .slice(0, 2)
          .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }))
        setSwapped(false)
        setBaseFile(sorted[0])
        setCompareFile(sorted[1])
        return
      }
      const single = files[0]
      if (slot === 'base') assignFile('base', single)
      else if (slot === 'compare') assignFile('compare', single)
      else if (!effectiveBase) assignFile('base', single)
      else assignFile('compare', single)
    },
    [assignFile, effectiveBase]
  )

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

  const baseLabel = effectiveBase?.name ?? 'Base (v1)'
  const compareLabel = effectiveCompare?.name ?? 'Compare (v2)'
  const hasBothFiles = Boolean(effectiveBase && effectiveCompare)

  return (
    <div
      className="flex-1 flex flex-col min-h-0 bg-white dark:bg-slate-900"
      onDragOver={(e) => {
        e.preventDefault()
        if (!hasBothFiles) setDragTarget('both')
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragTarget(null)
      }}
      onDrop={(e) => {
        e.preventDefault()
        if (!hasBothFiles) handleDropFiles('both', e.dataTransfer.files)
      }}
    >
      {/* Hidden File Inputs */}
      <input
        ref={baseInputRef}
        type="file"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) assignFile('base', f)
          e.target.value = ''
        }}
      />
      <input
        ref={compareInputRef}
        type="file"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) assignFile('compare', f)
          e.target.value = ''
        }}
      />

      {/* Top Module Bar */}
      <div className="border-b border-slate-200 dark:border-slate-800 px-5 py-3 bg-slate-50/80 dark:bg-slate-900/95 space-y-3 shrink-0">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            {hasGitRepo && onBackToRepo && (
              <button
                type="button"
                onClick={onBackToRepo}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-xs font-medium text-slate-700 dark:text-slate-200 transition"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                Version Track
              </button>
            )}
            <div className="w-7 h-7 rounded-lg bg-violet-100 dark:bg-violet-950/80 text-violet-700 dark:text-violet-300 border border-violet-200 dark:border-violet-800 flex items-center justify-center shrink-0">
              <FileDiff className="w-4 h-4" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <h1 className="text-sm font-bold text-slate-900 dark:text-white">
                  Quick Document Compare
                </h1>
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-violet-50 dark:bg-violet-950/70 text-violet-700 dark:text-violet-300 border border-violet-200 dark:border-violet-800">
                  <ShieldCheck className="w-3 h-3" />
                  Standalone • Not tracked in Git
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                Upload any two documents (e.g. v1 and v2) to compare side-by-side without adding them to version control.
              </p>
            </div>
          </div>

          {(effectiveBase || effectiveCompare) && (
            <button
              type="button"
              onClick={handleClear}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-rose-50 dark:hover:bg-rose-950/50 hover:border-rose-200 dark:hover:border-rose-800 hover:text-rose-700 dark:hover:text-rose-300 text-xs font-medium text-slate-600 dark:text-slate-300 transition"
            >
              <Trash2 className="w-3.5 h-3.5" />
              Clear
            </button>
          )}
        </div>

        {/* Compact Two-File Bar (shown once both files are selected) */}
        {hasBothFiles && (
          <div className="flex flex-wrap items-center gap-2">
            {/* Base Slot */}
            <div
              onDragOver={(e) => {
                e.preventDefault()
                e.stopPropagation()
                setDragTarget('base')
              }}
              onDragLeave={() => setDragTarget(null)}
              onDrop={(e) => {
                e.preventDefault()
                e.stopPropagation()
                handleDropFiles('base', e.dataTransfer.files)
              }}
              onClick={() => baseInputRef.current?.click()}
              className={`flex-1 min-w-[220px] flex items-center justify-between gap-2 px-3 py-2 rounded-xl border cursor-pointer transition ${
                dragTarget === 'base'
                  ? 'border-rose-500 bg-rose-50 dark:bg-rose-950/60 ring-2 ring-rose-500/20'
                  : 'border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:border-rose-300 dark:hover:border-rose-700'
              }`}
              title="Click or drop a file to replace Base (v1)"
            >
              <div className="flex items-center gap-2 min-w-0">
                <span className="text-[10px] font-bold uppercase tracking-wide text-rose-600 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/70 border border-rose-200 dark:border-rose-800 px-1.5 py-0.5 rounded shrink-0">
                  Base (v1)
                </span>
                <FileCategoryIcon
                  category={guessCategoryFromName(effectiveBase!.name) as any}
                  className="w-3.5 h-3.5 shrink-0"
                />
                <span className="text-xs font-semibold text-slate-800 dark:text-slate-100 truncate">
                  {effectiveBase!.name}
                </span>
                <span className="text-[11px] text-slate-400 shrink-0">
                  ({formatBytes(effectiveBase!.size)})
                </span>
              </div>
              <span className="text-[11px] text-slate-400 hover:text-indigo-600 shrink-0">Change</span>
            </div>

            <button
              type="button"
              onClick={handleSwap}
              className="p-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-500 dark:text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400 hover:border-indigo-300 dark:hover:border-indigo-600 transition shrink-0"
              title="Swap Base (v1) and Compare (v2)"
            >
              <ArrowLeftRight className="w-4 h-4" />
            </button>

            {/* Compare Slot */}
            <div
              onDragOver={(e) => {
                e.preventDefault()
                e.stopPropagation()
                setDragTarget('compare')
              }}
              onDragLeave={() => setDragTarget(null)}
              onDrop={(e) => {
                e.preventDefault()
                e.stopPropagation()
                handleDropFiles('compare', e.dataTransfer.files)
              }}
              onClick={() => compareInputRef.current?.click()}
              className={`flex-1 min-w-[220px] flex items-center justify-between gap-2 px-3 py-2 rounded-xl border cursor-pointer transition ${
                dragTarget === 'compare'
                  ? 'border-emerald-500 bg-emerald-50 dark:bg-emerald-950/60 ring-2 ring-emerald-500/20'
                  : 'border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:border-emerald-300 dark:hover:border-emerald-700'
              }`}
              title="Click or drop a file to replace Compare (v2)"
            >
              <div className="flex items-center gap-2 min-w-0">
                <span className="text-[10px] font-bold uppercase tracking-wide text-emerald-700 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/70 border border-emerald-200 dark:border-emerald-800 px-1.5 py-0.5 rounded shrink-0">
                  Compare (v2)
                </span>
                <FileCategoryIcon
                  category={guessCategoryFromName(effectiveCompare!.name) as any}
                  className="w-3.5 h-3.5 shrink-0"
                />
                <span className="text-xs font-semibold text-slate-800 dark:text-slate-100 truncate">
                  {effectiveCompare!.name}
                </span>
                <span className="text-[11px] text-slate-400 shrink-0">
                  ({formatBytes(effectiveCompare!.size)})
                </span>
              </div>
              <span className="text-[11px] text-slate-400 hover:text-indigo-600 shrink-0">Change</span>
            </div>
          </div>
        )}
      </div>

      {/* Empty / Dropzone State (until both Base and Compare are selected) */}
      {!hasBothFiles ? (
        <div className="flex-1 overflow-auto flex items-center justify-center p-6 bg-slate-50/50 dark:bg-slate-950/60">
          <div className="max-w-4xl w-full space-y-5">
            <div className="grid grid-cols-1 md:grid-cols-[1fr_auto_1fr] items-stretch gap-4">
              {/* Base (v1) Dropzone */}
              <div
                onDragOver={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  setDragTarget('base')
                }}
                onDragLeave={() => setDragTarget(null)}
                onDrop={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  handleDropFiles('base', e.dataTransfer.files)
                }}
                onClick={() => baseInputRef.current?.click()}
                className={`rounded-2xl border-2 border-dashed p-8 flex flex-col items-center justify-center text-center gap-3 cursor-pointer transition min-h-[240px] ${
                  dragTarget === 'base' || dragTarget === 'both'
                    ? 'border-rose-500 bg-rose-50/80 dark:bg-rose-950/40'
                    : effectiveBase
                      ? 'border-rose-300 dark:border-rose-800 bg-white dark:bg-slate-900 shadow-sm'
                      : 'border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 hover:border-rose-400 dark:hover:border-rose-600 hover:bg-rose-50/30 dark:hover:bg-rose-950/20'
                }`}
              >
                <span className="text-[11px] font-bold uppercase tracking-wider text-rose-600 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/70 border border-rose-200 dark:border-rose-800 px-2.5 py-0.5 rounded-full">
                  1. Base Document (v1 / Original)
                </span>
                {effectiveBase ? (
                  <>
                    <div className="w-12 h-12 rounded-xl bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 flex items-center justify-center">
                      <FileCategoryIcon
                        category={guessCategoryFromName(effectiveBase.name) as any}
                        className="w-6 h-6"
                      />
                    </div>
                    <div className="max-w-full">
                      <p className="text-sm font-semibold text-slate-900 dark:text-white truncate px-2">
                        {effectiveBase.name}
                      </p>
                      <p className="text-xs text-slate-400 mt-0.5">{formatBytes(effectiveBase.size)}</p>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        setBaseFile(null)
                      }}
                      className="inline-flex items-center gap-1 text-xs text-rose-600 dark:text-rose-400 hover:underline"
                    >
                      <X className="w-3.5 h-3.5" />
                      Remove
                    </button>
                  </>
                ) : (
                  <>
                    <div className="w-12 h-12 rounded-xl bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 flex items-center justify-center">
                      <Upload className="w-6 h-6" />
                    </div>
                    <div>
                      <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">
                        Drop original file here or click to browse
                      </p>
                      <p className="text-xs text-slate-400 mt-1">
                        Old version (e.g. Report_v1.docx, Budget_v1.xlsx, Spec_v1.pdf)
                      </p>
                    </div>
                  </>
                )}
              </div>

              {/* Center Swap */}
              <div className="flex items-center justify-center">
                <button
                  type="button"
                  onClick={handleSwap}
                  disabled={!effectiveBase && !effectiveCompare}
                  className="p-2.5 rounded-full border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-500 dark:text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400 hover:border-indigo-300 dark:hover:border-indigo-600 disabled:opacity-40 shadow-sm transition"
                  title="Swap Base and Compare"
                >
                  <ArrowLeftRight className="w-4 h-4" />
                </button>
              </div>

              {/* Compare (v2) Dropzone */}
              <div
                onDragOver={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  setDragTarget('compare')
                }}
                onDragLeave={() => setDragTarget(null)}
                onDrop={(e) => {
                  e.preventDefault()
                  e.stopPropagation()
                  handleDropFiles('compare', e.dataTransfer.files)
                }}
                onClick={() => compareInputRef.current?.click()}
                className={`rounded-2xl border-2 border-dashed p-8 flex flex-col items-center justify-center text-center gap-3 cursor-pointer transition min-h-[240px] ${
                  dragTarget === 'compare' || dragTarget === 'both'
                    ? 'border-emerald-500 bg-emerald-50/80 dark:bg-emerald-950/40'
                    : effectiveCompare
                      ? 'border-emerald-300 dark:border-emerald-800 bg-white dark:bg-slate-900 shadow-sm'
                      : 'border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 hover:border-emerald-400 dark:hover:border-emerald-600 hover:bg-emerald-50/30 dark:hover:bg-emerald-950/20'
                }`}
              >
                <span className="text-[11px] font-bold uppercase tracking-wider text-emerald-700 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/70 border border-emerald-200 dark:border-emerald-800 px-2.5 py-0.5 rounded-full">
                  2. Compare Document (v2 / Updated)
                </span>
                {effectiveCompare ? (
                  <>
                    <div className="w-12 h-12 rounded-xl bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-200 dark:border-emerald-800 flex items-center justify-center">
                      <FileCategoryIcon
                        category={guessCategoryFromName(effectiveCompare.name) as any}
                        className="w-6 h-6"
                      />
                    </div>
                    <div className="max-w-full">
                      <p className="text-sm font-semibold text-slate-900 dark:text-white truncate px-2">
                        {effectiveCompare.name}
                      </p>
                      <p className="text-xs text-slate-400 mt-0.5">
                        {formatBytes(effectiveCompare.size)}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        setCompareFile(null)
                      }}
                      className="inline-flex items-center gap-1 text-xs text-rose-600 dark:text-rose-400 hover:underline"
                    >
                      <X className="w-3.5 h-3.5" />
                      Remove
                    </button>
                  </>
                ) : (
                  <>
                    <div className="w-12 h-12 rounded-xl bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 flex items-center justify-center">
                      <Upload className="w-6 h-6" />
                    </div>
                    <div>
                      <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">
                        Drop updated file here or click to browse
                      </p>
                      <p className="text-xs text-slate-400 mt-1">
                        New version (e.g. Report_v2.docx, Budget_v2.xlsx, Spec_v2.pdf)
                      </p>
                    </div>
                  </>
                )}
              </div>
            </div>

            <div className="text-center space-y-2">
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Tip: You can also drag and drop <strong>two files at once</strong> anywhere here to start comparing immediately.
              </p>
              <div className="flex flex-wrap items-center justify-center gap-1.5 text-[11px] font-mono text-slate-500 dark:text-slate-400">
                {['.xlsx', '.docx', '.pdf', '.pptx', '.odt', '.ods', '.csv', '.md', '.txt'].map((fmt) => (
                  <span
                    key={fmt}
                    className="px-2 py-0.5 rounded-md bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800"
                  >
                    {fmt}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </div>
      ) : (
        <>
          {/* Diff Toolbar */}
          <div className="border-b border-slate-200 dark:border-slate-800 px-5 py-2.5 flex flex-wrap items-center justify-between gap-3 bg-white dark:bg-slate-900 shrink-0">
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

          {/* Section Navigation (Text Mode) */}
          {diff && contentMode === 'text' && diff.sections.length > 1 && (
            <div className="border-b border-slate-200 dark:border-slate-800 px-5 py-2 bg-slate-50/50 dark:bg-slate-950/40 flex items-center gap-1.5 overflow-x-auto shrink-0">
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

          {/* Sheet Tabs (Grid Mode) */}
          {hasSheetDiffs && contentMode === 'grid' && diff?.sheet_diffs && (
            <div className="border-b border-slate-200 dark:border-slate-800 px-5 pt-2 bg-slate-50 dark:bg-slate-950/60 flex items-center gap-1 overflow-x-auto shrink-0">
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

          {/* Main Comparison Content */}
          <div className="flex-1 overflow-auto bg-white dark:bg-slate-900">
            {contentMode === 'visual' ? (
              <VisualDiffPane
                visual={visual}
                loading={visualLoading || (loading && !visual)}
                error={visualError || error}
                viewMode={viewMode}
                onlyChanges={onlyChanges}
                baseLabel={baseLabel}
                compareLabel={compareLabel}
                canRevert={false}
                stageActionMode={null}
                onRetry={() => setVisualRetryToken((n) => n + 1)}
              />
            ) : contentMode === 'formatted' ? (
              <FormattedHtmlDiffPane
                richHtml={richHtml}
                loading={richLoading}
                viewMode={viewMode}
                onlyChanges={onlyChanges}
                baseLabel={baseLabel}
                compareLabel={compareLabel}
                canRevert={false}
                stageActionMode={null}
                revertingKey={null}
                onRevert={NOOP}
                onStageAction={NOOP}
              />
            ) : (
              <>
                {loading && (
                  <div className="flex flex-col items-center justify-center h-64 text-slate-500 dark:text-slate-400 gap-2">
                    <Loader2 className="w-6 h-6 animate-spin text-indigo-600 dark:text-indigo-400" />
                    <span className="text-sm">Extracting documents & computing diff…</span>
                  </div>
                )}

                {error && !loading && (
                  <div className="m-6 p-4 rounded-xl bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800 text-rose-800 dark:text-rose-200 flex items-start gap-2.5 text-sm">
                    <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
                    <div>
                      <p className="font-semibold">Unable to compare documents</p>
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
                    baseLabel={baseLabel}
                    compareLabel={compareLabel}
                    canRevert={false}
                    stageActionMode={null}
                    revertingKey={null}
                    onRevert={NOOP}
                    onStageAction={NOOP}
                  />
                )}

                {!loading && !error && diff && contentMode === 'text' && (
                  viewMode === 'side-by-side' ? (
                    <div className="min-w-[700px]">
                      <div className="grid grid-cols-2 border-b border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950 sticky top-0 z-10 text-xs font-semibold text-slate-600 dark:text-slate-300">
                        <div className="px-4 py-2 border-r border-slate-200 dark:border-slate-800 truncate">
                          Base ({baseLabel})
                        </div>
                        <div className="px-4 py-2 truncate">Compare ({compareLabel})</div>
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
                            return (
                              <div
                                key={row.index}
                                ref={(el) => {
                                  rowRefs.current[row.index] = el
                                }}
                                className="grid grid-cols-2"
                              >
                                <div className={`flex border-r border-slate-200 dark:border-slate-800 ${leftBg}`}>
                                  <span className="w-11 shrink-0 select-none text-right pr-2.5 py-1.5 text-[11px] font-mono text-slate-400 dark:text-slate-500 border-r border-slate-200/60 dark:border-slate-800">
                                    {row.left_line ?? ''}
                                  </span>
                                  <div className="px-3 py-1.5 whitespace-pre-wrap break-words flex-1 text-slate-800 dark:text-slate-200">
                                    {row.left_spans.length > 0 ? (
                                      <SpanList spans={row.left_spans} mode="left" />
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
                                      <SpanList spans={row.right_spans} mode="right" />
                                    ) : (
                                      <span className="text-slate-300 select-none"> </span>
                                    )}
                                  </div>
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
                          return (
                            <div key={row.index} className={`flex items-stretch ${rowBg}`}>
                              <span className="w-10 shrink-0 select-none text-right pr-2 py-1.5 text-[11px] font-mono text-slate-400 border-r border-slate-200/60 dark:border-slate-800">
                                {row.left_line ?? ''}
                              </span>
                              <span className="w-10 shrink-0 select-none text-right pr-2 py-1.5 text-[11px] font-mono text-slate-400 border-r border-slate-200/60 dark:border-slate-800">
                                {row.right_line ?? ''}
                              </span>
                              <span
                                className={`w-6 shrink-0 select-none text-center py-1.5 text-xs font-mono font-bold border-r border-slate-200/60 dark:border-slate-800 ${gutterColor}`}
                              >
                                {marker}
                              </span>
                              <div className="px-4 py-1.5 whitespace-pre-wrap break-words flex-1 text-slate-800 dark:text-slate-200">
                                <SpanList spans={row.spans} mode="inline" />
                              </div>
                            </div>
                          )
                        })
                      )}
                    </div>
                  )
                )}
              </>
            )}
          </div>
        </>
      )}
    </div>
  )
}
