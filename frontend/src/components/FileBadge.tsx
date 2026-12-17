import React from 'react'
import { FileCode, FileSpreadsheet, FileText, Presentation, File } from 'lucide-react'
import type { FileCategory } from '../types'

const CATEGORY_STYLE: Record<
  FileCategory,
  { bg: string; text: string; label: string; Icon: React.FC<{ className?: string }> }
> = {
  word: { bg: 'bg-blue-100 dark:bg-blue-950/70', text: 'text-blue-700 dark:text-blue-300', label: 'DOC', Icon: FileText },
  pdf: { bg: 'bg-rose-100 dark:bg-rose-950/70', text: 'text-rose-700 dark:text-rose-300', label: 'PDF', Icon: FileText },
  spreadsheet: { bg: 'bg-emerald-100 dark:bg-emerald-950/70', text: 'text-emerald-700 dark:text-emerald-300', label: 'XLS', Icon: FileSpreadsheet },
  presentation: { bg: 'bg-amber-100 dark:bg-amber-950/70', text: 'text-amber-700 dark:text-amber-300', label: 'PPT', Icon: Presentation },
  text: { bg: 'bg-slate-200 dark:bg-slate-800', text: 'text-slate-700 dark:text-slate-300', label: 'TXT', Icon: FileCode },
  binary: { bg: 'bg-zinc-200 dark:bg-zinc-800', text: 'text-zinc-600 dark:text-zinc-300', label: 'BIN', Icon: File },
}

export function FileCategoryIcon({
  category,
  className = 'w-4 h-4',
}: {
  category: FileCategory
  className?: string
}) {
  const cfg = CATEGORY_STYLE[category] ?? CATEGORY_STYLE.binary
  const Icon = cfg.Icon
  return (
    <span className={`inline-flex items-center justify-center rounded p-1 shrink-0 ${cfg.bg} ${cfg.text}`}>
      <Icon className={className} />
    </span>
  )
}

export function StatusPill({ status }: { status: string }) {
  const s = status.toLowerCase()
  const map: Record<string, { label: string; cls: string }> = {
    modified: { label: 'M', cls: 'bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300 border-amber-200 dark:border-amber-800' },
    m: { label: 'M', cls: 'bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300 border-amber-200 dark:border-amber-800' },
    added: { label: 'A', cls: 'bg-emerald-100 dark:bg-emerald-950/70 text-emerald-800 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800' },
    a: { label: 'A', cls: 'bg-emerald-100 dark:bg-emerald-950/70 text-emerald-800 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800' },
    untracked: { label: 'U', cls: 'bg-sky-100 dark:bg-sky-950/70 text-sky-800 dark:text-sky-300 border-sky-200 dark:border-sky-800' },
    deleted: { label: 'D', cls: 'bg-rose-100 dark:bg-rose-950/70 text-rose-800 dark:text-rose-300 border-rose-200 dark:border-rose-800' },
    d: { label: 'D', cls: 'bg-rose-100 dark:bg-rose-950/70 text-rose-800 dark:text-rose-300 border-rose-200 dark:border-rose-800' },
    renamed: { label: 'R', cls: 'bg-violet-100 dark:bg-violet-950/70 text-violet-800 dark:text-violet-300 border-violet-200 dark:border-violet-800' },
    r: { label: 'R', cls: 'bg-violet-100 dark:bg-violet-950/70 text-violet-800 dark:text-violet-300 border-violet-200 dark:border-violet-800' },
    clean: { label: '✓', cls: 'bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 border-slate-200 dark:border-slate-700' },
  }
  const info = map[s] ?? {
    label: status.slice(0, 1).toUpperCase(),
    cls: 'bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700',
  }
  return (
    <span
      title={status}
      className={`inline-flex items-center justify-center text-[10px] font-bold w-5 h-5 rounded border shrink-0 ${info.cls}`}
    >
      {info.label}
    </span>
  )
}

export function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let val = bytes
  let idx = 0
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx++
  }
  return `${val < 10 && idx > 0 ? val.toFixed(1) : Math.round(val)} ${units[idx]}`
}
