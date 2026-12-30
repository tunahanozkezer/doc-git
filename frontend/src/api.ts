import type {
  CommitInfo,
  CompareSessionResponse,
  DiffPayload,
  DocumentGroup,
  ProjectInfo,
  RepoStatus,
  RevertTarget,
  RichHtmlDiffPayload,
  VisualDiffPayload,
} from './types'

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const method = (options?.method ?? 'GET').toUpperCase()
  const maxAttempts = method === 'GET' ? 3 : 1
  let lastError: unknown = null

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    let res: Response
    try {
      res = await fetch(url, {
        cache: 'no-store',
        headers: options?.body instanceof FormData ? undefined : { 'Content-Type': 'application/json' },
        ...options,
      })
    } catch (err) {
      lastError = err
      if (attempt < maxAttempts - 1) {
        await new Promise((r) => setTimeout(r, 300 * (attempt + 1)))
        continue
      }
      throw err
    }

    if (!res.ok) {
      let msg = `Request failed (${res.status})`
      try {
        const err = await res.json()
        if (err?.detail) msg = String(err.detail)
      } catch {
        // ignore json parse errors
      }
      throw new Error(msg)
    }
    return res.json() as Promise<T>
  }

  throw lastError instanceof Error ? lastError : new Error('Request failed')
}

export const api = {
  getRepo: () => request<RepoStatus>('/api/repo'),

  openRepo: (path: string, initIfNeeded = false, name?: string) =>
    request<RepoStatus>('/api/repo/open', {
      method: 'POST',
      body: JSON.stringify({ path, init_if_needed: initIfNeeded, name: name || null }),
    }),

  getProjects: () =>
    request<{ active_path: string; projects: ProjectInfo[] }>('/api/projects'),

  switchProject: (payload: { id?: string; path?: string }) =>
    request<{ repo: RepoStatus; projects: ProjectInfo[] }>('/api/projects/switch', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  removeProject: (projectId: string) =>
    request<{ projects: ProjectInfo[] }>(`/api/projects/${encodeURIComponent(projectId)}`, {
      method: 'DELETE',
    }),

  initRepo: (path?: string) =>
    request<RepoStatus>('/api/repo/init', {
      method: 'POST',
      body: JSON.stringify({ path: path || '' }),
    }),

  cloneRepo: (url: string, targetPath: string) =>
    request<{ clone: { path: string; output: string }; repo: RepoStatus }>('/api/repo/clone', {
      method: 'POST',
      body: JSON.stringify({ url, target_path: targetPath }),
    }),

  setupDemo: (overwrite = false) =>
    request<{ demo: { repo_path: string; remote_path: string }; repo: RepoStatus }>('/api/repo/demo', {
      method: 'POST',
      body: JSON.stringify({ overwrite }),
    }),

  getCommits: (file?: string, limit = 80, allBranches = true) => {
    const params = new URLSearchParams({
      limit: String(limit),
      all_branches: allBranches ? 'true' : 'false',
    })
    if (file) params.set('file', file)
    return request<{ commits: CommitInfo[]; head_hash?: string | null; is_detached?: boolean }>(
      `/api/commits?${params.toString()}`
    )
  },

  getDiff: (path: string, base: string, compare: string) => {
    const params = new URLSearchParams({ path, base, compare })
    return request<DiffPayload>(`/api/diff?${params.toString()}`)
  },

  getVisualDiff: (path: string, base: string, compare: string, dpi = 120) => {
    const params = new URLSearchParams({ path, base, compare, dpi: String(dpi) })
    return request<VisualDiffPayload>(`/api/visual/diff?${params.toString()}`)
  },

  getRichHtmlDiff: (path: string, base: string, compare: string) => {
    const params = new URLSearchParams({ path, base, compare })
    return request<RichHtmlDiffPayload>(`/api/rich-diff?${params.toString()}`)
  },

  stage: (paths?: string[]) =>
    request<RepoStatus>('/api/stage', {
      method: 'POST',
      body: JSON.stringify({ paths: paths ?? null }),
    }),

  unstage: (paths?: string[]) =>
    request<RepoStatus>('/api/unstage', {
      method: 'POST',
      body: JSON.stringify({ paths: paths ?? null }),
    }),

  commit: (message: string, stageAll = false, amend = false) =>
    request<{
      commit: { hash: string; short_hash: string; message: string; amended?: boolean }
      repo: RepoStatus
    }>('/api/commit', {
      method: 'POST',
      body: JSON.stringify({ message, stage_all: stageAll, amend }),
    }),

  discard: (path: string) =>
    request<RepoStatus>('/api/discard', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),

  restore: (path: string, ref: string) =>
    request<{ restored: { path: string; restored_from: string }; repo: RepoStatus }>('/api/restore', {
      method: 'POST',
      body: JSON.stringify({ path, ref }),
    }),

  revertChange: (path: string, base: string, target: RevertTarget) =>
    request<{
      reverted: { path: string; base: string; summary: string; size_bytes: number }
      repo: RepoStatus
    }>('/api/revert-change', {
      method: 'POST',
      body: JSON.stringify({ path, base, target }),
    }),

  stageChange: (path: string, target: RevertTarget) =>
    request<{
      staged: { path: string; summary: string; size_bytes: number }
      repo: RepoStatus
    }>('/api/stage-change', {
      method: 'POST',
      body: JSON.stringify({ path, target }),
    }),

  unstageChange: (path: string, target: RevertTarget) =>
    request<{
      unstaged: { path: string; summary: string; size_bytes: number }
      repo: RepoStatus
    }>('/api/unstage-change', {
      method: 'POST',
      body: JSON.stringify({ path, target }),
    }),

  upload: (files: FileList | File[], subdir = '') => {
    const fd = new FormData()
    Array.from(files).forEach((f) => fd.append('files', f))
    fd.append('subdir', subdir)
    return request<{ uploaded: { path: string; size_bytes: number }[]; repo: RepoStatus }>('/api/upload', {
      method: 'POST',
      body: fd,
    })
  },

  downloadUrl: (path: string, ref: string) => {
    const params = new URLSearchParams({ path, ref })
    return `/api/download?${params.toString()}`
  },

  createBranch: (name: string, checkout = true) =>
    request<{ branch: { branch: string }; repo: RepoStatus }>('/api/branches', {
      method: 'POST',
      body: JSON.stringify({ name, checkout }),
    }),

  checkoutBranch: (name: string) =>
    request<{ branch: { branch: string; head_hash?: string | null; is_detached?: boolean }; repo: RepoStatus }>(
      '/api/branches/checkout',
      {
        method: 'POST',
        body: JSON.stringify({ name }),
      }
    ),

  checkoutRef: (target: string) =>
    request<{
      checkout: { target: string; branch: string; head_hash?: string | null; is_detached?: boolean }
      repo: RepoStatus
    }>('/api/checkout', {
      method: 'POST',
      body: JSON.stringify({ target }),
    }),

  addRemote: (name: string, url: string) =>
    request<{ repo: RepoStatus }>('/api/remotes', {
      method: 'POST',
      body: JSON.stringify({ name, url }),
    }),

  removeRemote: (name: string) =>
    request<{ repo: RepoStatus }>(`/api/remotes/${encodeURIComponent(name)}`, {
      method: 'DELETE',
    }),

  createLocalBareRemote: (name = 'origin', path?: string) =>
    request<{ remote: { name: string; url: string }; repo: RepoStatus }>('/api/remotes/local-bare', {
      method: 'POST',
      body: JSON.stringify({ name, path: path || null }),
    }),

  fetchRemote: (remote = 'origin') =>
    request<{
      result: {
        remote: string
        output: string
        incoming_commits: CommitInfo[]
        incoming_files: { status: string; path: string; name: string; category: string }[]
        remote_ref: string | null
      }
      repo: RepoStatus
    }>('/api/fetch', {
      method: 'POST',
      body: JSON.stringify({ remote }),
    }),

  pullRemote: (remote = 'origin', branch?: string) =>
    request<{ result: { remote: string; branch: string; output: string }; repo: RepoStatus }>('/api/pull', {
      method: 'POST',
      body: JSON.stringify({ remote, branch: branch || null }),
    }),

  pushRemote: (
    remote = 'origin',
    branch?: string,
    options?: { force?: boolean; forceWithLease?: boolean }
  ) =>
    request<{
      result: {
        remote: string
        branch: string
        force?: boolean
        force_with_lease?: boolean
        output: string
      }
      repo: RepoStatus
    }>('/api/push', {
      method: 'POST',
      body: JSON.stringify({
        remote,
        branch: branch || null,
        force: options?.force ?? false,
        force_with_lease: options?.forceWithLease ?? false,
      }),
    }),

  pickFolder: (initialDir?: string) =>
    request<{ path: string | null; cancelled: boolean }>('/api/system/pick-folder', {
      method: 'POST',
      body: JSON.stringify({ initial_dir: initialDir || null }),
    }),

  saveGroups: (groups: DocumentGroup[]) =>
    request<{ groups: DocumentGroup[]; repo: RepoStatus }>('/api/groups', {
      method: 'POST',
      body: JSON.stringify({ groups }),
    }),

  createCompareSession: (baseFile: File, compareFile: File) => {
    const fd = new FormData()
    fd.append('base_file', baseFile)
    fd.append('compare_file', compareFile)
    return request<CompareSessionResponse>('/api/compare/session', {
      method: 'POST',
      body: fd,
    })
  },

  getCompareDiff: (sessionId: string, swapped = false) =>
    request<DiffPayload>(
      `/api/compare/diff/${encodeURIComponent(sessionId)}?swapped=${swapped ? 'true' : 'false'}`
    ),

  getCompareVisualDiff: (sessionId: string, swapped = false, dpi = 120) =>
    request<VisualDiffPayload>(
      `/api/compare/visual/${encodeURIComponent(sessionId)}?swapped=${swapped ? 'true' : 'false'}&dpi=${dpi}`
    ),

  getCompareRichHtmlDiff: (sessionId: string, swapped = false) =>
    request<RichHtmlDiffPayload>(
      `/api/compare/rich-diff/${encodeURIComponent(sessionId)}?swapped=${swapped ? 'true' : 'false'}`
    ),

  deleteCompareSession: (sessionId: string) =>
    request<{ deleted: boolean }>(`/api/compare/session/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
    }),
}
