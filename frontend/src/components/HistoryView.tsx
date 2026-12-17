import React from 'react'
import { Clock, GitCommitHorizontal, User, ArrowRight } from 'lucide-react'
import type { CommitInfo } from '../types'
import { FileCategoryIcon, StatusPill } from './FileBadge'

interface HistoryViewProps {
  commits: CommitInfo[]
  filterFile: string | null
  onClearFilter: () => void
  onSelectCommitFile: (filePath: string, baseRef: string, compareRef: string) => void
}

export function HistoryView({
  commits,
  filterFile,
  onClearFilter,
  onSelectCommitFile,
}: HistoryViewProps) {
  return (
    <div className="h-full overflow-auto p-6 bg-slate-50/50 dark:bg-slate-950">
      <div className="max-w-4xl mx-auto space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">
              Document Version History
            </h2>
            <p className="text-sm text-slate-500 dark:text-slate-400">
              Click any document in a commit to inspect its visual, formatted, side-by-side, or in-line diff.
            </p>
          </div>
          {filterFile && (
            <button
              onClick={onClearFilter}
              className="text-xs font-medium px-3 py-1.5 rounded-lg bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800 hover:bg-indigo-100 dark:hover:bg-indigo-900/60 transition"
            >
              Filtered: {filterFile} ×
            </button>
          )}
        </div>

        {commits.length === 0 ? (
          <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 p-10 text-center text-sm text-slate-400">
            No commits yet. Stage your documents and record your first snapshot.
          </div>
        ) : (
          <div className="space-y-3">
            {commits.map((commit) => (
              <div
                key={commit.hash}
                className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm hover:border-slate-300 dark:hover:border-slate-700 transition"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex items-start gap-2.5 min-w-0">
                    <span className="mt-0.5 p-1.5 rounded-lg bg-indigo-50 dark:bg-indigo-950/70 text-indigo-600 dark:text-indigo-400 shrink-0">
                      <GitCommitHorizontal className="w-4 h-4" />
                    </span>
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                        {commit.message}
                      </p>
                      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500 dark:text-slate-400 mt-1">
                        <code className="font-mono text-indigo-700 dark:text-indigo-300 bg-indigo-50 dark:bg-indigo-950/60 px-1.5 py-0.5 rounded">
                          {commit.short_hash}
                        </code>
                        <span className="inline-flex items-center gap-1">
                          <User className="w-3 h-3" />
                          {commit.author}
                        </span>
                        <span className="inline-flex items-center gap-1">
                          <Clock className="w-3 h-3" />
                          {new Date(commit.date).toLocaleString()}
                        </span>
                      </div>
                    </div>
                  </div>
                  {commit.refs.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {commit.refs.map((r) => (
                        <span
                          key={r}
                          className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800"
                        >
                          {r}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                {commit.files.length > 0 && (
                  <div className="mt-3 pt-3 border-t border-slate-100 dark:border-slate-800 flex flex-wrap gap-2">
                    {commit.files.map((f) => (
                      <button
                        key={f.path}
                        onClick={() =>
                          onSelectCommitFile(f.path, commit.parent ?? 'EMPTY', commit.hash)
                        }
                        className="group inline-flex items-center gap-2 px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/60 hover:bg-indigo-50 dark:hover:bg-indigo-950/50 hover:border-indigo-200 dark:hover:border-indigo-700 text-xs text-slate-700 dark:text-slate-200 hover:text-indigo-800 dark:hover:text-indigo-300 transition"
                      >
                        <FileCategoryIcon category={f.category} className="w-3.5 h-3.5" />
                        <span className="font-medium">{f.path}</span>
                        <StatusPill status={f.status} />
                        <ArrowRight className="w-3 h-3 opacity-0 group-hover:opacity-100 transition" />
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
