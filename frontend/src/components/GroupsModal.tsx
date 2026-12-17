import React, { useState } from 'react'
import { FolderKanban, Plus, Trash2, X } from 'lucide-react'
import type { DocumentGroup, TrackedFile } from '../types'

interface GroupsModalProps {
  groups: DocumentGroup[]
  files: TrackedFile[]
  onClose: () => void
  onSave: (groups: DocumentGroup[]) => Promise<void>
}

export function GroupsModal({ groups, files, onClose, onSave }: GroupsModalProps) {
  const [draft, setDraft] = useState<DocumentGroup[]>(groups)
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [selectedFiles, setSelectedFiles] = useState<string[]>([])
  const [saving, setSaving] = useState(false)

  const toggleFile = (path: string) => {
    setSelectedFiles((prev) =>
      prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path]
    )
  }

  const addGroup = () => {
    if (!name.trim()) return
    const id = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-') + '-' + Date.now().toString(36)
    setDraft((prev) => [
      ...prev,
      { id, name: name.trim(), description: desc.trim(), files: selectedFiles },
    ])
    setName('')
    setDesc('')
    setSelectedFiles([])
  }

  const removeGroup = (id: string) => {
    setDraft((prev) => prev.filter((g) => g.id !== id))
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      await onSave(draft)
      onClose()
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-white dark:bg-slate-900 rounded-2xl shadow-2xl border border-slate-200 dark:border-slate-700 w-full max-w-xl overflow-hidden flex flex-col max-h-[85vh]">
        <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FolderKanban className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Related Document Groups
            </h3>
          </div>
          <button
            onClick={onClose}
            className="p-1 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 overflow-auto space-y-5 flex-1">
          <div className="space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              Configured Groups ({draft.length})
            </p>
            {draft.length === 0 ? (
              <p className="text-xs text-slate-400 italic">
                No groups yet. Link related .docx, .xlsx, and .pdf files into a package below.
              </p>
            ) : (
              draft.map((g) => (
                <div
                  key={g.id}
                  className="p-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/60 flex items-start justify-between gap-3"
                >
                  <div>
                    <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">{g.name}</p>
                    {g.description && <p className="text-xs text-slate-500 dark:text-slate-400">{g.description}</p>}
                    <div className="flex flex-wrap gap-1 mt-2">
                      {g.files.map((f) => (
                        <span
                          key={f}
                          className="text-[11px] px-2 py-0.5 rounded bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300"
                        >
                          {f}
                        </span>
                      ))}
                    </div>
                  </div>
                  <button
                    onClick={() => removeGroup(g.id)}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/50"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ))
            )}
          </div>

          <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-700 space-y-3">
            <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">
              Create New Related Document Group
            </p>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Group name (e.g., Q4 Financial Package)"
              className="w-full text-xs px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
            />
            <input
              type="text"
              value={desc}
              onChange={(e) => setDesc(e.target.value)}
              placeholder="Short description (optional)"
              className="w-full text-xs px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
            />
            <div className="max-h-36 overflow-auto border border-slate-200 dark:border-slate-700 rounded-lg divide-y divide-slate-100 dark:divide-slate-800">
              {files.map((f) => (
                <label
                  key={f.path}
                  className="flex items-center gap-2 px-3 py-1.5 text-xs hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer"
                >
                  <input
                    type="checkbox"
                    checked={selectedFiles.includes(f.path)}
                    onChange={() => toggleFile(f.path)}
                    className="rounded border-slate-300 dark:border-slate-600 text-indigo-600"
                  />
                  <span className="truncate text-slate-700 dark:text-slate-300">{f.path}</span>
                </label>
              ))}
            </div>
            <button
              onClick={addGroup}
              disabled={!name.trim()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 text-xs font-semibold hover:bg-slate-800 dark:hover:bg-white disabled:opacity-50"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Group
            </button>
          </div>
        </div>

        <div className="px-5 py-3.5 border-t border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-950/60 flex justify-end gap-2">
          <button
            onClick={onClose}
            className="px-3.5 py-2 rounded-lg text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-200/70 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            disabled={saving}
            onClick={handleSave}
            className="px-4 py-2 rounded-lg text-xs font-semibold bg-indigo-600 text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {saving ? 'Saving…' : 'Save Groups'}
          </button>
        </div>
      </div>
    </div>
  )
}
