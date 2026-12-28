import React, { useState } from 'react'
import { FolderOpen, FolderSearch, GitBranch, Loader2, Sparkles, X } from 'lucide-react'
import { api } from '../api'

interface RepoModalProps {
  currentPath: string
  onClose: () => void
  onOpenRepo: (path: string, initIfNeeded: boolean, name?: string) => Promise<void>
  onCloneRepo: (url: string, targetPath: string) => Promise<void>
  onLaunchDemo: (overwrite: boolean) => Promise<void>
}

export function RepoModal({
  currentPath,
  onClose,
  onOpenRepo,
  onCloneRepo,
  onLaunchDemo,
}: RepoModalProps) {
  const [tab, setTab] = useState<'open' | 'clone' | 'demo'>('open')
  const [projectName, setProjectName] = useState('')
  const [pathInput, setPathInput] = useState(currentPath)
  const [initIfNeeded, setInitIfNeeded] = useState(true)
  const [cloneUrl, setCloneUrl] = useState('')
  const [cloneTarget, setCloneTarget] = useState('')
  const [busy, setBusy] = useState(false)
  const [picking, setPicking] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const handleBrowse = async (target: 'open' | 'clone') => {
    setPicking(true)
    setErr(null)
    try {
      const initial = target === 'open' ? pathInput : cloneTarget || currentPath
      const res = await api.pickFolder(initial)
      if (res.path) {
        if (target === 'open') setPathInput(res.path)
        else setCloneTarget(res.path)
      }
    } catch {
      // Non-Windows or picker unavailable: user can still type path manually
    } finally {
      setPicking(false)
    }
  }

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setErr(null)
    try {
      await fn()
      onClose()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-2xl border border-slate-200 dark:border-slate-700 w-full max-w-lg overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
          <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
            Add or Open Project
          </h3>
          <button
            onClick={onClose}
            className="p-1 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="px-5 pt-4 flex gap-1 border-b border-slate-200 dark:border-slate-800">
          {[
            { id: 'open', label: 'Open / Create Folder', Icon: FolderOpen },
            { id: 'clone', label: 'Clone Remote', Icon: GitBranch },
            { id: 'demo', label: 'Demo Workspace', Icon: Sparkles },
          ].map(({ id, label, Icon }) => (
            <button
              key={id}
              onClick={() => {
                setTab(id as 'open' | 'clone' | 'demo')
                setErr(null)
              }}
              className={`inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold border-b-2 -mb-px transition ${
                tab === id
                  ? 'border-indigo-600 dark:border-indigo-400 text-indigo-700 dark:text-indigo-300'
                  : 'border-transparent text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </button>
          ))}
        </div>

        <div className="p-5 space-y-4">
          {err && (
            <div className="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800 text-xs text-rose-700 dark:text-rose-300">
              {err}
            </div>
          )}

          {tab === 'open' && (
            <div className="space-y-3">
              <label className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                Project Display Name (optional)
                <input
                  type="text"
                  value={projectName}
                  onChange={(e) => setProjectName(e.target.value)}
                  placeholder="e.g., Legal Contracts, Marketing Q1"
                  className="mt-1 w-full text-xs px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                />
              </label>
              <label className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                Local Folder Path (existing or new folder)
                <div className="mt-1 flex gap-1.5">
                  <input
                    type="text"
                    value={pathInput}
                    onChange={(e) => setPathInput(e.target.value)}
                    placeholder="C:\Documents\MyProjectDocs"
                    className="flex-1 text-xs font-mono px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                  />
                  <button
                    type="button"
                    onClick={() => handleBrowse('open')}
                    disabled={picking || busy}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-xs font-medium text-slate-700 dark:text-slate-200 disabled:opacity-50 transition shrink-0"
                    title="Browse for folder"
                  >
                    {picking ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FolderSearch className="w-3.5 h-3.5" />}
                    Browse…
                  </button>
                </div>
              </label>
              <label className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-400">
                <input
                  type="checkbox"
                  checked={initIfNeeded}
                  onChange={(e) => setInitIfNeeded(e.target.checked)}
                  className="rounded border-slate-300 dark:border-slate-600 text-indigo-600"
                />
                Create folder & initialize DocGit repository if not already tracked
              </label>
              <button
                disabled={busy || !pathInput.trim()}
                onClick={() => run(() => onOpenRepo(pathInput.trim(), initIfNeeded, projectName.trim() || undefined))}
                className="w-full inline-flex items-center justify-center gap-2 py-2.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 disabled:opacity-50 transition"
              >
                {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Add & Switch to Project
              </button>
            </div>
          )}

          {tab === 'clone' && (
            <div className="space-y-3">
              <label className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                Remote Git URL (GitHub, GitLab, SSH, or local bare repo)
                <input
                  type="text"
                  value={cloneUrl}
                  onChange={(e) => setCloneUrl(e.target.value)}
                  placeholder="https://github.com/org/team-docs.git"
                  className="mt-1 w-full text-xs font-mono px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                />
              </label>
              <label className="block text-xs font-medium text-slate-700 dark:text-slate-300">
                Destination Folder Path
                <div className="mt-1 flex gap-1.5">
                  <input
                    type="text"
                    value={cloneTarget}
                    onChange={(e) => setCloneTarget(e.target.value)}
                    placeholder="C:\Projeler\team-docs"
                    className="flex-1 text-xs font-mono px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                  />
                  <button
                    type="button"
                    onClick={() => handleBrowse('clone')}
                    disabled={picking || busy}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-xs font-medium text-slate-700 dark:text-slate-200 disabled:opacity-50 transition shrink-0"
                    title="Browse for destination folder"
                  >
                    {picking ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FolderSearch className="w-3.5 h-3.5" />}
                    Browse…
                  </button>
                </div>
              </label>
              <button
                disabled={busy || !cloneUrl.trim() || !cloneTarget.trim()}
                onClick={() => run(() => onCloneRepo(cloneUrl.trim(), cloneTarget.trim()))}
                className="w-full inline-flex items-center justify-center gap-2 py-2.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 disabled:opacity-50 transition"
              >
                {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Clone & Switch to Project
              </button>
            </div>
          )}

          {tab === 'demo' && (
            <div className="space-y-3">
              <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                Generates a sample repository with real <code className="font-mono">.docx</code> (with embedded chart picture & styled table),{' '}
                <code className="font-mono">.xlsx</code>, <code className="font-mono">.pdf</code>, and{' '}
                <code className="font-mono">.pptx</code> documents across multiple commits and a connected local Git remote.
              </p>
              <div className="flex gap-2">
                <button
                  disabled={busy}
                  onClick={() => run(() => onLaunchDemo(false))}
                  className="flex-1 inline-flex items-center justify-center gap-2 py-2.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 disabled:opacity-50 transition"
                >
                  {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
                  Open Demo Project
                </button>
                <button
                  disabled={busy}
                  onClick={() => run(() => onLaunchDemo(true))}
                  className="px-3.5 py-2.5 rounded-lg border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 text-xs font-semibold hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-50 transition"
                >
                  Reset Fresh
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
