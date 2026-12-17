import React, { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, FolderGit2, GitBranch, Plus, Trash2 } from 'lucide-react'
import type { ProjectInfo } from '../types'

interface ProjectSwitcherProps {
  projects: ProjectInfo[]
  activePath: string
  activeName: string
  onSwitch: (project: ProjectInfo) => Promise<void>
  onRemove: (projectId: string) => Promise<void>
  onAddProject: () => void
}

const DOT_COLORS: Record<string, string> = {
  indigo: 'bg-indigo-500',
  emerald: 'bg-emerald-500',
  sky: 'bg-sky-500',
  amber: 'bg-amber-500',
  rose: 'bg-rose-500',
  violet: 'bg-violet-500',
  teal: 'bg-teal-500',
  orange: 'bg-orange-500',
}

export function ProjectSwitcher({
  projects,
  activePath,
  activeName,
  onSwitch,
  onRemove,
  onAddProject,
}: ProjectSwitcherProps) {
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    const onDocClick = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [open])

  const activeProject = projects.find((p) => p.active)
  const dotClass = DOT_COLORS[activeProject?.color ?? 'indigo'] ?? 'bg-indigo-500'

  return (
    <div ref={containerRef} className="relative">
      <button
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-2 px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700/80 text-xs font-medium text-slate-800 dark:text-slate-100 max-w-[260px] transition"
        title={activePath}
      >
        <span className={`w-2 h-2 rounded-full shrink-0 ${dotClass}`} />
        <FolderGit2 className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400 shrink-0" />
        <span className="truncate">{activeName || activePath || 'Select Project'}</span>
        {projects.length > 1 && (
          <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-slate-200 dark:bg-slate-700 text-slate-600 dark:text-slate-300 font-semibold shrink-0">
            {projects.length}
          </span>
        )}
        <ChevronDown className="w-3.5 h-3.5 text-slate-400 shrink-0" />
      </button>

      {open && (
        <div className="absolute left-0 mt-1.5 w-80 bg-white dark:bg-slate-900 rounded-xl shadow-xl border border-slate-200 dark:border-slate-700 overflow-hidden z-50">
          <div className="px-3.5 py-2.5 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
              Projects ({projects.length})
            </span>
            <button
              onClick={() => {
                setOpen(false)
                onAddProject()
              }}
              className="inline-flex items-center gap-1 text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:underline"
            >
              <Plus className="w-3 h-3" />
              Add Project
            </button>
          </div>

          <div className="max-h-72 overflow-auto divide-y divide-slate-100 dark:divide-slate-800/80">
            {projects.length === 0 ? (
              <div className="p-4 text-center text-xs text-slate-400">
                No projects registered yet.
              </div>
            ) : (
              projects.map((p) => {
                const dot = DOT_COLORS[p.color] ?? 'bg-indigo-500'
                return (
                  <div
                    key={p.id}
                    onClick={() => {
                      setOpen(false)
                      if (!p.active && p.exists) onSwitch(p)
                    }}
                    className={`group px-3.5 py-2.5 flex items-center gap-2.5 cursor-pointer transition ${
                      p.active
                        ? 'bg-indigo-50/80 dark:bg-indigo-950/40'
                        : p.exists
                          ? 'hover:bg-slate-50 dark:hover:bg-slate-800/70'
                          : 'opacity-50'
                    }`}
                  >
                    <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${dot}`} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-semibold text-slate-900 dark:text-slate-100 truncate">
                          {p.name}
                        </span>
                        {p.active && (
                          <Check className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400 shrink-0" />
                        )}
                      </div>
                      <p className="text-[10px] font-mono text-slate-400 dark:text-slate-500 truncate">
                        {p.path}
                      </p>
                      <div className="flex items-center gap-2 mt-1 text-[10px]">
                        {p.branch && (
                          <span className="inline-flex items-center gap-0.5 text-violet-600 dark:text-violet-400 font-medium">
                            <GitBranch className="w-2.5 h-2.5" />
                            {p.branch}
                          </span>
                        )}
                        {p.changes_count > 0 && (
                          <span className="px-1.5 py-0.2 rounded-full bg-amber-100 dark:bg-amber-950/60 text-amber-800 dark:text-amber-300 font-semibold">
                            {p.changes_count} changed
                          </span>
                        )}
                        {!p.exists && (
                          <span className="text-rose-500 font-medium">Folder missing</span>
                        )}
                      </div>
                    </div>
                    {!p.active && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation()
                          onRemove(p.id)
                        }}
                        className="opacity-0 group-hover:opacity-100 p-1 rounded text-slate-400 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/50 transition"
                        title="Remove from project list (keeps files on disk)"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                )
              })
            )}
          </div>

          <div className="p-2 bg-slate-50 dark:bg-slate-950/60 border-t border-slate-100 dark:border-slate-800">
            <button
              onClick={() => {
                setOpen(false)
                onAddProject()
              }}
              className="w-full inline-flex items-center justify-center gap-1.5 py-2 rounded-lg text-xs font-semibold bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-700 transition"
            >
              <Plus className="w-3.5 h-3.5" />
              Open, Create, or Clone Another Project…
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
