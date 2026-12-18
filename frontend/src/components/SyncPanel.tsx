import React, { useState } from 'react'
import {
  AlertTriangle,
  CloudDownload,
  CloudUpload,
  FolderGit2,
  GitPullRequestArrow,
  HardDrive,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
  Eye,
  Terminal,
} from 'lucide-react'
import type { RepoStatus } from '../types'
import { FileCategoryIcon, StatusPill } from './FileBadge'

interface SyncPanelProps {
  repo: RepoStatus
  syncLog: string[]
  busyAction: string | null
  onFetch: (remote: string) => Promise<void>
  onPull: (remote: string) => Promise<void>
  onPush: (remote: string, options?: { force?: boolean; forceWithLease?: boolean }) => Promise<void>
  onAddRemote: (name: string, url: string) => Promise<void>
  onRemoveRemote: (name: string) => Promise<void>
  onCreateLocalRemote: (name: string) => Promise<void>
  onInspectIncomingDiff: (filePath: string, remoteRef: string) => void
}

export function SyncPanel({
  repo,
  syncLog,
  busyAction,
  onFetch,
  onPull,
  onPush,
  onAddRemote,
  onRemoveRemote,
  onCreateLocalRemote,
  onInspectIncomingDiff,
}: SyncPanelProps) {
  const [selectedRemote, setSelectedRemote] = useState(repo.remotes[0]?.name ?? 'origin')
  const [newName, setNewName] = useState('origin')
  const [newUrl, setNewUrl] = useState('')
  const [adding, setAdding] = useState(false)

  const activeRemote = repo.remotes.some((r) => r.name === selectedRemote)
    ? selectedRemote
    : repo.remotes[0]?.name ?? 'origin'

  const incoming = repo.incoming
  const hasRemotes = repo.remotes.length > 0

  const handleAddRemote = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newName.trim() || !newUrl.trim()) return
    setAdding(true)
    try {
      await onAddRemote(newName.trim(), newUrl.trim())
      setSelectedRemote(newName.trim())
      setNewUrl('')
    } finally {
      setAdding(false)
    }
  }

  return (
    <div className="h-full overflow-auto p-6 bg-slate-50/50 dark:bg-slate-950">
      <div className="max-w-4xl mx-auto space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">
              Remotes & Document Sync
            </h2>
            <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
              Push and fetch documents with any real Git remote (GitHub, GitLab, Bitbucket, or a local bare repository).
            </p>
          </div>
          {hasRemotes && (
            <div className="flex items-center gap-2">
              <span className="text-xs font-medium text-slate-500 dark:text-slate-400">Active remote:</span>
              <select
                value={activeRemote}
                onChange={(e) => setSelectedRemote(e.target.value)}
                className="text-xs font-medium bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-800 dark:text-slate-100"
              >
                {repo.remotes.map((r) => (
                  <option key={r.name} value={r.name}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {/* Fetch */}
          <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm flex flex-col justify-between gap-3">
            <div>
              <div className="flex items-center justify-between">
                <span className="inline-flex p-2 rounded-lg bg-sky-50 dark:bg-sky-950/70 text-sky-600 dark:text-sky-400">
                  <RefreshCw className="w-4 h-4" />
                </span>
                {incoming && incoming.commits.length > 0 && (
                  <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-sky-100 dark:bg-sky-950 text-sky-800 dark:text-sky-300">
                    {incoming.commits.length} incoming
                  </span>
                )}
              </div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100 mt-3">
                Fetch Remote Updates
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                Download latest document versions from <code className="font-mono">{activeRemote}</code> without changing your working files. Preview diffs before merging.
              </p>
            </div>
            <button
              disabled={!hasRemotes || busyAction !== null}
              onClick={() => onFetch(activeRemote)}
              className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-sky-600 text-white text-xs font-semibold hover:bg-sky-700 disabled:opacity-50 transition"
            >
              {busyAction === 'fetch' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CloudDownload className="w-3.5 h-3.5" />}
              Fetch from {activeRemote}
            </button>
          </div>

          {/* Pull */}
          <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm flex flex-col justify-between gap-3">
            <div>
              <div className="flex items-center justify-between">
                <span className="inline-flex p-2 rounded-lg bg-indigo-50 dark:bg-indigo-950/70 text-indigo-600 dark:text-indigo-400">
                  <GitPullRequestArrow className="w-4 h-4" />
                </span>
                {repo.behind > 0 && (
                  <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-indigo-100 dark:bg-indigo-950 text-indigo-800 dark:text-indigo-300">
                    ↓ {repo.behind} behind
                  </span>
                )}
              </div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100 mt-3">
                Pull Into Workspace
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                Fetch and merge incoming remote commits for branch <code className="font-mono">{repo.branch}</code> into your local documents.
              </p>
            </div>
            <button
              disabled={!hasRemotes || busyAction !== null}
              onClick={() => onPull(activeRemote)}
              className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 disabled:opacity-50 transition"
            >
              {busyAction === 'pull' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <GitPullRequestArrow className="w-3.5 h-3.5" />}
              Pull {repo.branch}
            </button>
          </div>

          {/* Push */}
          <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 p-4 shadow-sm flex flex-col justify-between gap-3">
            <div>
              <div className="flex items-center justify-between">
                <span className="inline-flex p-2 rounded-lg bg-emerald-50 dark:bg-emerald-950/70 text-emerald-600 dark:text-emerald-400">
                  <CloudUpload className="w-4 h-4" />
                </span>
                {repo.ahead > 0 && (
                  <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-800 dark:text-emerald-300">
                    ↑ {repo.ahead} ahead
                  </span>
                )}
              </div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100 mt-3">
                Push Committed Docs
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                Publish your local commits on <code className="font-mono">{repo.branch}</code> to <code className="font-mono">{activeRemote}</code> so teammates can fetch them.
              </p>
            </div>
            <div className="space-y-1.5">
              <button
                disabled={!hasRemotes || !repo.has_commits || busyAction !== null}
                onClick={() => onPush(activeRemote)}
                className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 disabled:opacity-50 transition"
              >
                {busyAction === 'push' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CloudUpload className="w-3.5 h-3.5" />}
                Push to {activeRemote}
              </button>
              <div className="grid grid-cols-2 gap-1.5">
                <button
                  disabled={!hasRemotes || !repo.has_commits || busyAction !== null}
                  onClick={() => onPush(activeRemote, { forceWithLease: true })}
                  className="inline-flex items-center justify-center gap-1 px-2 py-1.5 rounded-lg border border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-300 text-[11px] font-semibold hover:bg-amber-100 dark:hover:bg-amber-900/60 disabled:opacity-50 transition"
                  title="Force push safely with --force-with-lease (recommended after amend)"
                >
                  <AlertTriangle className="w-3 h-3" />
                  Force (Lease)
                </button>
                <button
                  disabled={!hasRemotes || !repo.has_commits || busyAction !== null}
                  onClick={() => onPush(activeRemote, { force: true })}
                  className="inline-flex items-center justify-center gap-1 px-2 py-1.5 rounded-lg border border-rose-300 dark:border-rose-700 bg-rose-50 dark:bg-rose-950/50 text-rose-700 dark:text-rose-300 text-[11px] font-semibold hover:bg-rose-100 dark:hover:bg-rose-900/60 disabled:opacity-50 transition"
                  title="Force push unconditionally with --force"
                >
                  <AlertTriangle className="w-3 h-3" />
                  Force Push
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* Incoming Changes Preview */}
        {incoming && incoming.remote_ref && (incoming.commits.length > 0 || incoming.files.length > 0) && (
          <div className="bg-white dark:bg-slate-900 rounded-xl border border-sky-200 dark:border-sky-800 shadow-sm overflow-hidden">
            <div className="px-4 py-3 bg-sky-50 dark:bg-sky-950/50 border-b border-sky-200 dark:border-sky-800 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-sky-950 dark:text-sky-200">
                  Incoming Remote Changes on <code className="font-mono">{incoming.remote_ref}</code>
                </h3>
                <p className="text-xs text-sky-700 dark:text-sky-300/80">
                  Review visual, side-by-side, or in-line document diffs before pulling into your workspace.
                </p>
              </div>
              <button
                onClick={() => onPull(activeRemote)}
                disabled={busyAction !== null}
                className="text-xs font-semibold px-3 py-1.5 rounded-lg bg-sky-600 text-white hover:bg-sky-700 transition"
              >
                Pull Now
              </button>
            </div>

            {incoming.files.length > 0 && (
              <div className="divide-y divide-slate-100 dark:divide-slate-800">
                {incoming.files.map((f) => (
                  <div
                    key={f.path}
                    className="px-4 py-2.5 flex items-center justify-between gap-3 hover:bg-slate-50 dark:hover:bg-slate-800/60"
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <FileCategoryIcon category={f.category} className="w-3.5 h-3.5" />
                      <span className="text-sm font-medium text-slate-800 dark:text-slate-100 truncate">
                        {f.path}
                      </span>
                      <StatusPill status={f.status} />
                    </div>
                    <button
                      onClick={() => onInspectIncomingDiff(f.path, incoming.remote_ref!)}
                      className="inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-lg border border-indigo-200 dark:border-indigo-700 bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 hover:bg-indigo-100 dark:hover:bg-indigo-900/60 transition shrink-0"
                    >
                      <Eye className="w-3.5 h-3.5" />
                      Diff Local vs Remote
                    </button>
                  </div>
                ))}
              </div>
            )}

            {incoming.commits.length > 0 && (
              <div className="border-t border-slate-100 dark:border-slate-800 px-4 py-3 bg-slate-50/70 dark:bg-slate-950/50 space-y-1.5">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                  Incoming Commits ({incoming.commits.length})
                </p>
                {incoming.commits.map((c) => (
                  <div key={c.hash} className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300">
                    <code className="font-mono text-indigo-600 dark:text-indigo-400 bg-indigo-50 dark:bg-indigo-950/60 px-1.5 py-0.5 rounded">
                      {c.short_hash}
                    </code>
                    <span className="font-medium truncate">{c.message}</span>
                    <span className="text-slate-400 shrink-0">— {c.author}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Configured Remotes */}
        <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <FolderGit2 className="w-4 h-4 text-slate-600 dark:text-slate-400" />
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Configured Git Remotes
              </h3>
            </div>
            <button
              onClick={() => onCreateLocalRemote('origin')}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 transition"
            >
              <HardDrive className="w-3.5 h-3.5" />
              Create Local Bare Remote
            </button>
          </div>

          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {repo.remotes.length === 0 ? (
              <div className="p-6 text-center text-sm text-slate-400">
                No Git remotes configured yet. Add a GitHub/GitLab URL below or create a local bare remote for testing.
              </div>
            ) : (
              repo.remotes.map((r) => (
                <div key={r.name} className="px-4 py-3 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <span className="text-xs font-bold uppercase tracking-wide text-indigo-700 dark:text-indigo-300 bg-indigo-50 dark:bg-indigo-950/60 px-2 py-0.5 rounded">
                      {r.name}
                    </span>
                    <p className="text-xs font-mono text-slate-600 dark:text-slate-400 truncate mt-1">
                      {r.fetch_url}
                    </p>
                  </div>
                  <button
                    onClick={() => onRemoveRemote(r.name)}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/50 transition"
                    title={`Remove remote ${r.name}`}
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ))
            )}
          </div>

          <form
            onSubmit={handleAddRemote}
            className="p-4 bg-slate-50 dark:bg-slate-950/50 border-t border-slate-200 dark:border-slate-800 flex flex-wrap gap-2"
          >
            <input
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="origin"
              className="w-28 text-xs px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
            />
            <input
              type="text"
              value={newUrl}
              onChange={(e) => setNewUrl(e.target.value)}
              placeholder="https://github.com/org/docs-repo.git or local bare path"
              className="flex-1 min-w-[220px] text-xs px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
            />
            <button
              type="submit"
              disabled={adding || !newName.trim() || !newUrl.trim()}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 text-xs font-semibold hover:bg-slate-800 dark:hover:bg-white disabled:opacity-50 transition"
            >
              <Plus className="w-3.5 h-3.5" />
              Save Remote
            </button>
          </form>
        </div>

        {/* Live Git Output Log */}
        {syncLog.length > 0 && (
          <div className="bg-slate-900 text-slate-100 rounded-xl overflow-hidden border border-slate-800">
            <div className="px-4 py-2 bg-slate-800/80 text-xs font-semibold text-slate-300 flex items-center gap-2">
              <Terminal className="w-3.5 h-3.5" />
              Git Sync Activity Log
            </div>
            <pre className="p-4 text-xs font-mono whitespace-pre-wrap text-slate-200 max-h-56 overflow-auto space-y-1">
              {syncLog.join('\n\n')}
            </pre>
          </div>
        )}
      </div>
    </div>
  )
}
