import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeftRight,
  Check,
  ChevronDown,
  CloudDownload,
  CloudUpload,
  Copy,
  FileDiff,
  Files,
  FolderGit2,
  FolderKanban,
  GitBranch,
  GitPullRequestArrow,
  History,
  Loader2,
  Minus,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Sun,
  Upload,
  X,
} from 'lucide-react'
import { api } from './api'
import { ConfirmModal, type ConfirmOptions } from './components/ConfirmModal'
import { DiffViewer } from './components/DiffViewer'
import { FileCategoryIcon, formatBytes, StatusPill } from './components/FileBadge'
import { GroupsModal } from './components/GroupsModal'
import { HistoryView } from './components/HistoryView'
import { ProjectSwitcher } from './components/ProjectSwitcher'
import { QuickCompareView } from './components/QuickCompareView'
import { RepoModal } from './components/RepoModal'
import { SyncPanel } from './components/SyncPanel'
import type { ChangeItem, CommitInfo, DocumentGroup, ProjectInfo, RepoStatus, RevertTarget } from './types'

type SidebarTab = 'changes' | 'docs' | 'history' | 'sync'

interface Toast {
  id: number
  kind: 'success' | 'error' | 'info'
  message: string
}

export default function App() {
  // Theme state (persisted in localStorage, respects OS preference on first visit)
  const [darkMode, setDarkMode] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem('docgit-theme')
      if (saved === 'dark') return true
      if (saved === 'light') return false
      return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false
    } catch {
      return false
    }
  })

  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode)
    try {
      localStorage.setItem('docgit-theme', darkMode ? 'dark' : 'light')
    } catch {
      // ignore storage errors
    }
  }, [darkMode])

  const [repo, setRepo] = useState<RepoStatus | null>(null)
  const [projects, setProjects] = useState<ProjectInfo[]>([])
  const [commits, setCommits] = useState<CommitInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [tab, setTab] = useState<SidebarTab>('changes')
  const [quickCompareMode, setQuickCompareMode] = useState(false)
  const [quickCompareMounted, setQuickCompareMounted] = useState(false)

  const toggleQuickCompare = useCallback((next?: boolean) => {
    setQuickCompareMode((prev) => {
      const target = typeof next === 'boolean' ? next : !prev
      if (target) setQuickCompareMounted(true)
      return target
    })
  }, [])

  // Selected document & diff refs
  const [selectedFile, setSelectedFile] = useState<string | null>(null)
  const [selectedChangeSection, setSelectedChangeSection] = useState<'unstaged' | 'staged' | null>(null)
  const [baseRef, setBaseRef] = useState<string>('HEAD')
  const [compareRef, setCompareRef] = useState<string>('WORKING')
  const [mainView, setMainView] = useState<'diff' | 'history' | 'sync'>('diff')
  const [historyFilterFile, setHistoryFilterFile] = useState<string | null>(null)
  const [showAllBranches, setShowAllBranches] = useState<boolean>(true)
  const showAllBranchesRef = useRef<boolean>(true)
  showAllBranchesRef.current = showAllBranches
  const [selectedCommitHash, setSelectedCommitHash] = useState<string | null>(null)
  const [checkingOutTarget, setCheckingOutTarget] = useState<string | null>(null)
  const [refreshToken, setRefreshToken] = useState<number>(0)
  const [liveConnected, setLiveConnected] = useState<boolean>(false)

  const selectedFileRef = useRef<string | null>(null)
  selectedFileRef.current = selectedFile
  const compareRefRef = useRef<string>('WORKING')
  compareRefRef.current = compareRef

  // Group filter
  const [activeGroupId, setActiveGroupId] = useState<string | null>(null)

  // Split ratio (%) for Unstaged vs Staged sidebar panes (persisted in localStorage)
  const [unstagedSplitPct, setUnstagedSplitPct] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem('docgit-unstaged-split'))
      if (Number.isFinite(saved) && saved >= 12 && saved <= 88) return saved
    } catch {
      // ignore storage errors
    }
    return 50
  })
  const [isResizingSplit, setIsResizingSplit] = useState(false)
  const changesSplitContainerRef = useRef<HTMLDivElement | null>(null)

  const updateSplitFromClientY = useCallback((clientY: number) => {
    const container = changesSplitContainerRef.current
    if (!container) return
    const rect = container.getBoundingClientRect()
    const handleHeight = 10
    const usable = rect.height - handleHeight
    if (usable <= 0) return
    const minPanePx = 44
    const minPct = Math.min(45, Math.max(12, (minPanePx / usable) * 100))
    const topPx = clientY - rect.top - handleHeight / 2
    const rawPct = (topPx / usable) * 100
    const clamped = Math.max(minPct, Math.min(100 - minPct, Math.round(rawPct * 10) / 10))
    setUnstagedSplitPct(clamped)
  }, [])

  useEffect(() => {
    if (!isResizingSplit) return
    const prevCursor = document.body.style.cursor
    const prevSelect = document.body.style.userSelect
    document.body.style.cursor = 'row-resize'
    document.body.style.userSelect = 'none'
    return () => {
      document.body.style.cursor = prevCursor
      document.body.style.userSelect = prevSelect
    }
  }, [isResizingSplit])

  useEffect(() => {
    try {
      localStorage.setItem('docgit-unstaged-split', String(unstagedSplitPct))
    } catch {
      // ignore storage errors
    }
  }, [unstagedSplitPct])

  // Horizontal width & collapsed state for the left sidebar menu (persisted in localStorage)
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem('docgit-sidebar-width'))
      if (Number.isFinite(saved) && saved >= 220 && saved <= 640) return saved
    } catch {
      // ignore storage errors
    }
    return 320
  })
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem('docgit-sidebar-collapsed') === 'true'
    } catch {
      return false
    }
  })
  const [isResizingSidebar, setIsResizingSidebar] = useState(false)

  useEffect(() => {
    if (!isResizingSidebar) return
    const prevCursor = document.body.style.cursor
    const prevSelect = document.body.style.userSelect
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    return () => {
      document.body.style.cursor = prevCursor
      document.body.style.userSelect = prevSelect
    }
  }, [isResizingSidebar])

  useEffect(() => {
    try {
      localStorage.setItem('docgit-sidebar-width', String(sidebarWidth))
    } catch {
      // ignore storage errors
    }
  }, [sidebarWidth])

  useEffect(() => {
    try {
      localStorage.setItem('docgit-sidebar-collapsed', sidebarCollapsed ? 'true' : 'false')
    } catch {
      // ignore storage errors
    }
  }, [sidebarCollapsed])

  // Commit box
  const [commitMsg, setCommitMsg] = useState('')
  const [commitDesc, setCommitDesc] = useState('')
  const [amendMode, setAmendMode] = useState(false)
  const [committing, setCommitting] = useState(false)

  // Modals & Popovers
  const [showRepoModal, setShowRepoModal] = useState(false)
  const [showGroupsModal, setShowGroupsModal] = useState(false)
  const [showBranchPopover, setShowBranchPopover] = useState(false)
  const [showPushMenu, setShowPushMenu] = useState(false)
  const [newBranchName, setNewBranchName] = useState('')
  const lastLocalWriteRef = useRef<number>(0)

  // Sync & Upload state
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [syncLog, setSyncLog] = useState<string[]>([])
  const [dragOver, setDragOver] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  // In-app native-feeling confirm dialog & file context menu
  const [confirmState, setConfirmState] = useState<{
    options: ConfirmOptions
    resolve: (ok: boolean) => void
  } | null>(null)
  const [fileCtxMenu, setFileCtxMenu] = useState<{
    x: number
    y: number
    change: ChangeItem
    section: 'unstaged' | 'staged'
  } | null>(null)

  const askConfirm = useCallback((options: ConfirmOptions): Promise<boolean> => {
    return new Promise((resolve) => {
      setConfirmState({ options, resolve })
    })
  }, [])

  const resolveConfirm = useCallback((ok: boolean) => {
    setConfirmState((prev) => {
      if (prev) prev.resolve(ok)
      return null
    })
  }, [])

  // Toasts
  const [toasts, setToasts] = useState<Toast[]>([])
  const notify = useCallback((message: string, kind: 'success' | 'error' | 'info' = 'info') => {
    const id = Date.now() + Math.random()
    setToasts((prev) => [...prev, { id, kind, message }])
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id))
    }, 4500)
  }, [])

  const loadProjects = useCallback(async () => {
    try {
      const res = await api.getProjects()
      setProjects(res.projects)
    } catch {
      // ignore non-fatal registry errors
    }
  }, [])

  const loadRepo = useCallback(
    async (selectFirstIfEmpty = false) => {
      try {
        const [status, projRes] = await Promise.all([api.getRepo(), api.getProjects()])
        setRepo(status)
        setProjects(projRes.projects)
        if (status.is_git_repo) {
          const hist = await api.getCommits(undefined, 100, showAllBranchesRef.current)
          setCommits(hist.commits)

          if (selectFirstIfEmpty) {
            const visibleChanges = status.changes.filter((c) => !c.is_meta)
            const firstUnstaged = visibleChanges.find((c) => c.unstaged)
            const firstStaged = visibleChanges.find((c) => c.staged)
            if (firstUnstaged) {
              setSelectedFile(firstUnstaged.path)
              setSelectedChangeSection('unstaged')
              setBaseRef(
                firstUnstaged.staged
                  ? 'STAGED'
                  : firstUnstaged.unstaged_status === 'untracked' || !status.has_commits
                    ? 'EMPTY'
                    : 'HEAD'
              )
              setCompareRef('WORKING')
              setMainView('diff')
            } else if (firstStaged) {
              setSelectedFile(firstStaged.path)
              setSelectedChangeSection('staged')
              setBaseRef(firstStaged.staged_status === 'added' || !status.has_commits ? 'EMPTY' : 'HEAD')
              setCompareRef('STAGED')
              setMainView('diff')
            } else if (status.files.length > 0) {
              setSelectedFile(status.files[0].path)
              setSelectedChangeSection(null)
              setBaseRef(hist.commits[1]?.hash ?? 'EMPTY')
              setCompareRef(hist.commits[0]?.hash ?? 'WORKING')
              setMainView('diff')
            } else {
              setSelectedFile(null)
              setSelectedChangeSection(null)
            }
          }
        } else {
          setCommits([])
          setSelectedFile(null)
        }
      } catch (err) {
        notify(err instanceof Error ? err.message : String(err), 'error')
      } finally {
        setLoading(false)
      }
    },
    [notify]
  )

  const handleToggleAllBranches = useCallback(
    async (all: boolean) => {
      setShowAllBranches(all)
      showAllBranchesRef.current = all
      if (!repo?.is_git_repo) return
      try {
        const hist = await api.getCommits(undefined, 100, all)
        setCommits(hist.commits)
      } catch (err) {
        notify(err instanceof Error ? err.message : String(err), 'error')
      }
    },
    [repo?.is_git_repo, notify]
  )

  useEffect(() => {
    loadRepo(true)
  }, [loadRepo])

  // Native desktop GUI hardening: suppress browser right-click menu, browser shortcuts, and accidental drop-navigation
  useEffect(() => {
    const isEditable = (target: EventTarget | null): boolean => {
      if (!(target instanceof HTMLElement)) return false
      const tag = target.tagName
      return tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable
    }

    const onContextMenu = (e: MouseEvent) => {
      // Allow standard Cut/Copy/Paste only inside text inputs and textareas
      if (isEditable(e.target)) return
      e.preventDefault()
    }

    const onKeyDown = (e: KeyboardEvent) => {
      const ctrl = e.ctrlKey || e.metaKey
      const key = e.key.toLowerCase()
      // Block browser DevTools, print, save webpage, view source, focus address bar, browser back/forward
      if (
        e.key === 'F12' ||
        e.key === 'F6' ||
        (ctrl && e.shiftKey && (key === 'i' || key === 'j' || key === 'c')) ||
        (ctrl && (key === 'u' || key === 'p' || key === 's' || key === 'l')) ||
        (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight'))
      ) {
        e.preventDefault()
        e.stopPropagation()
        return
      }
      // Convert F5 / Ctrl+R into a smooth in-app refresh instead of a browser page reload flash
      if (e.key === 'F5' || (ctrl && key === 'r')) {
        e.preventDefault()
        loadRepo(false)
        setRefreshToken((t) => t + 1)
      }
    }

    const preventNavDrop = (e: DragEvent) => {
      e.preventDefault()
    }

    window.addEventListener('contextmenu', onContextMenu)
    window.addEventListener('keydown', onKeyDown, true)
    window.addEventListener('dragover', preventNavDrop)
    window.addEventListener('drop', preventNavDrop)
    return () => {
      window.removeEventListener('contextmenu', onContextMenu)
      window.removeEventListener('keydown', onKeyDown, true)
      window.removeEventListener('dragover', preventNavDrop)
      window.removeEventListener('drop', preventNavDrop)
    }
  }, [loadRepo])

  // Keep native window title synced with active project name
  useEffect(() => {
    const activeName =
      projects.find((p) => p.active)?.name || repo?.name
    document.title = activeName ? `DocGit — ${activeName}` : 'DocGit'
  }, [projects, repo?.name])

  // Close sidebar file context menu on outside click or Escape
  useEffect(() => {
    if (!fileCtxMenu) return
    const close = () => setFileCtxMenu(null)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFileCtxMenu(null)
    }
    window.addEventListener('mousedown', close)
    window.addEventListener('scroll', close, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('mousedown', close)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('keydown', onKey)
    }
  }, [fileCtxMenu])

  // Real-time local file watcher (SSE) + window focus backup
  useEffect(() => {
    const repoPath = repo?.path
    if (!repoPath || !repo?.is_git_repo) {
      setLiveConnected(false)
      return
    }

    let es: EventSource | null = null
    let reconnectTimer: number | null = null
    let disposed = false

    const connect = () => {
      if (disposed) return
      es = new EventSource('/api/events')
      es.onopen = () => {
        if (!disposed) setLiveConnected(true)
      }
      es.onmessage = (ev) => {
        if (disposed) return
        try {
          const msg = JSON.parse(ev.data) as {
            type: string
            paths?: string[]
          }
          if (msg.type === 'connected') {
            setLiveConnected(true)
          } else if (msg.type === 'fs_change') {
            const changedPaths = msg.paths ?? []
            loadRepo(false)
            setRefreshToken((t) => t + 1)

            // If user saved the currently open document locally, ensure we compare against WORKING
            const cur = selectedFileRef.current
            if (cur && changedPaths.includes(cur)) {
              if (compareRefRef.current !== 'WORKING') {
                setBaseRef('HEAD')
                setCompareRef('WORKING')
              }
            } else if (!cur && changedPaths.length > 0) {
              const docPath = changedPaths.find((p) => !p.startsWith('.git'))
              if (docPath) {
                setSelectedFile(docPath)
                setBaseRef('HEAD')
                setCompareRef('WORKING')
                setMainView('diff')
              }
            }

            const visibleEdited = changedPaths.filter((p) => !p.startsWith('.git'))
            if (visibleEdited.length > 0 && Date.now() - lastLocalWriteRef.current > 2000) {
              const summary =
                visibleEdited.length === 1
                  ? visibleEdited[0]
                  : `${visibleEdited[0]} (+${visibleEdited.length - 1} more)`
              notify(`Live update detected: ${summary}`, 'info')
            }
          } else if (msg.type === 'project_switched') {
            es?.close()
            if (!disposed) reconnectTimer = window.setTimeout(connect, 300)
          }
        } catch {
          // ignore non-json keepalive
        }
      }
      es.onerror = () => {
        setLiveConnected(false)
        es?.close()
        if (!disposed) {
          reconnectTimer = window.setTimeout(connect, 2000)
        }
      }
    }

    connect()

    let lastFocusRefresh = 0
    const onWindowFocus = () => {
      const now = Date.now()
      // Avoid redundant git/diff churn on frequent Alt-Tab switches when live SSE is active
      if (now - lastFocusRefresh < 6000) return
      lastFocusRefresh = now
      loadRepo(false)
      if (!es || es.readyState !== EventSource.OPEN) {
        setRefreshToken((t) => t + 1)
      }
    }
    window.addEventListener('focus', onWindowFocus)

    return () => {
      disposed = true
      setLiveConnected(false)
      es?.close()
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      window.removeEventListener('focus', onWindowFocus)
    }
  }, [repo?.path, repo?.is_git_repo, loadRepo, notify])

  const visibleChanges = useMemo(
    () => (repo?.changes ?? []).filter((c) => !c.is_meta),
    [repo]
  )

  const activeGroup = useMemo(
    () => repo?.groups.find((g) => g.id === activeGroupId) ?? null,
    [repo, activeGroupId]
  )

  const filteredFiles = useMemo(() => {
    const all = repo?.files ?? []
    if (!activeGroup) return all
    return all.filter((f) => activeGroup.files.includes(f.path))
  }, [repo, activeGroup])

  const filteredChanges = useMemo(() => {
    if (!activeGroup) return visibleChanges
    return visibleChanges.filter((c) => activeGroup.files.includes(c.path))
  }, [visibleChanges, activeGroup])

  const unstagedChanges = useMemo(
    () => filteredChanges.filter((c) => c.unstaged),
    [filteredChanges]
  )

  const stagedChanges = useMemo(
    () => filteredChanges.filter((c) => c.staged),
    [filteredChanges]
  )

  const totalStagedCount = useMemo(
    () => visibleChanges.filter((c) => c.staged).length,
    [visibleChanges]
  )

  const totalUnstagedCount = useMemo(
    () => visibleChanges.filter((c) => c.unstaged).length,
    [visibleChanges]
  )

  const remoteRefs = useMemo(
    () => (repo?.branches ?? []).filter((b) => b.is_remote).map((b) => b.name),
    [repo]
  )

  const fileCommits = useMemo(() => {
    if (!selectedFile) return commits
    const matching = commits.filter((c) => c.files.some((f) => f.path === selectedFile))
    return matching.length > 0 ? matching : commits
  }, [commits, selectedFile])

  const filteredHistoryCommits = useMemo(() => {
    if (!historyFilterFile) return commits
    return commits.filter((c) => c.files.some((f) => f.path === historyFilterFile))
  }, [commits, historyFilterFile])

  const openDiffForChange = (
    path: string,
    status: string,
    section: 'unstaged' | 'staged' = 'unstaged',
    changeItem?: ChangeItem
  ) => {
    setSelectedFile(path)
    setSelectedChangeSection(section)
    if (section === 'staged') {
      const stagedSt = changeItem?.staged_status ?? status
      setBaseRef(stagedSt === 'added' || !repo?.has_commits ? 'EMPTY' : 'HEAD')
      setCompareRef('STAGED')
    } else {
      const unstagedSt = changeItem?.unstaged_status ?? status
      if (changeItem?.staged) {
        setBaseRef('STAGED')
      } else {
        setBaseRef(unstagedSt === 'untracked' || !repo?.has_commits ? 'EMPTY' : 'HEAD')
      }
      setCompareRef('WORKING')
    }
    setMainView('diff')
  }

  const openDiffForDoc = (path: string) => {
    setSelectedFile(path)
    const isChanged = visibleChanges.some((c) => c.path === path)
    if (isChanged) {
      const ch = visibleChanges.find((c) => c.path === path)!
      setBaseRef(ch.status === 'untracked' || !repo?.has_commits ? 'EMPTY' : 'HEAD')
      setCompareRef('WORKING')
    } else {
      const docCommits = commits.filter((c) => c.files.some((f) => f.path === path))
      if (docCommits.length >= 2) {
        setBaseRef(docCommits[1].hash)
        setCompareRef(docCommits[0].hash)
      } else if (docCommits.length === 1) {
        setBaseRef('EMPTY')
        setCompareRef(docCommits[0].hash)
      } else {
        setBaseRef('HEAD')
        setCompareRef('WORKING')
      }
    }
    setMainView('diff')
  }

  const handleSwitchProject = async (project: ProjectInfo) => {
    setLoading(true)
    try {
      const res = await api.switchProject({ id: project.id })
      setRepo(res.repo)
      setProjects(res.projects)
      setActiveGroupId(null)
      setHistoryFilterFile(null)
      setSyncLog([])
      setSelectedFile(null)
      setTab('changes')
      setQuickCompareMode(false)
      await loadRepo(true)
      notify(`Switched to project "${project.name}"`, 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
      setLoading(false)
    }
  }

  const handleRemoveProject = async (projectId: string) => {
    try {
      const res = await api.removeProject(projectId)
      setProjects(res.projects)
      notify('Removed project from switcher (files kept on disk).', 'info')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const syncSelectedFileAfterStatusChange = useCallback(
    (
      nextRepo: RepoStatus,
      affectedPath?: string,
      preferSection?: 'unstaged' | 'staged' | null
    ) => {
      if (!selectedFile) return
      if (affectedPath && affectedPath !== selectedFile) return

      const updated = nextRepo.changes.find((c) => c.path === selectedFile)
      if (!updated) {
        // File has no remaining changes (completely clean)
        setSelectedChangeSection(null)
        setBaseRef(nextRepo.has_commits ? 'HEAD' : 'EMPTY')
        setCompareRef('WORKING')
        return
      }

      const desiredSection = preferSection ?? selectedChangeSection
      if (desiredSection === 'staged' && updated.staged) {
        setSelectedChangeSection('staged')
        setBaseRef(updated.staged_status === 'added' || !nextRepo.has_commits ? 'EMPTY' : 'HEAD')
        setCompareRef('STAGED')
      } else if (desiredSection === 'unstaged' && updated.unstaged) {
        setSelectedChangeSection('unstaged')
        setBaseRef(
          updated.staged
            ? 'STAGED'
            : updated.unstaged_status === 'untracked' || !nextRepo.has_commits
              ? 'EMPTY'
              : 'HEAD'
        )
        setCompareRef('WORKING')
      } else if (updated.unstaged) {
        setSelectedChangeSection('unstaged')
        setBaseRef(
          updated.staged
            ? 'STAGED'
            : updated.unstaged_status === 'untracked' || !nextRepo.has_commits
              ? 'EMPTY'
              : 'HEAD'
        )
        setCompareRef('WORKING')
      } else if (updated.staged) {
        setSelectedChangeSection('staged')
        setBaseRef(updated.staged_status === 'added' || !nextRepo.has_commits ? 'EMPTY' : 'HEAD')
        setCompareRef('STAGED')
      }
    },
    [selectedFile, selectedChangeSection]
  )

  const handleStageFile = async (path: string) => {
    try {
      const next = await api.stage([path])
      setRepo(next)
      syncSelectedFileAfterStatusChange(next, path, 'staged')
      setRefreshToken((t) => t + 1)
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleUnstageFile = async (path: string) => {
    try {
      const next = await api.unstage([path])
      setRepo(next)
      syncSelectedFileAfterStatusChange(next, path, 'unstaged')
      setRefreshToken((t) => t + 1)
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleStageAll = async () => {
    try {
      const paths = activeGroup
        ? unstagedChanges.map((c) => c.path)
        : unstagedChanges.length < visibleChanges.length
          ? unstagedChanges.map((c) => c.path)
          : undefined
      const next = await api.stage(paths)
      setRepo(next)
      syncSelectedFileAfterStatusChange(next, undefined, 'staged')
      setRefreshToken((t) => t + 1)
      notify(activeGroup ? `Staged "${activeGroup.name}" documents` : 'Staged all unstaged changes', 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleUnstageAll = async () => {
    try {
      const paths = activeGroup ? stagedChanges.map((c) => c.path) : undefined
      const next = await api.unstage(paths)
      setRepo(next)
      syncSelectedFileAfterStatusChange(next, undefined, 'unstaged')
      setRefreshToken((t) => t + 1)
      notify(activeGroup ? `Unstaged "${activeGroup.name}" documents` : 'Unstaged all changes', 'info')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleCommit = async (stageAll = false) => {
    const subject = commitMsg.trim()
    const desc = commitDesc.trim()
    const fullMessage = desc ? `${subject}\n\n${desc}` : subject
    if (!amendMode && !subject) {
      notify('Enter a commit subject first.', 'error')
      return
    }
    setCommitting(true)
    try {
      const res = await api.commit(fullMessage, stageAll, amendMode)
      const wasAmend = amendMode
      setCommitMsg('')
      setCommitDesc('')
      setAmendMode(false)
      setRepo(res.repo)
      const hist = await api.getCommits(undefined, 100, showAllBranchesRef.current)
      setCommits(hist.commits)
      loadProjects()
      notify(
        `${wasAmend ? 'Amended' : 'Committed'} ${res.commit.short_hash}: ${res.commit.message}`,
        'success'
      )
      if (selectedFile) {
        const remaining = res.repo.changes.find((c) => c.path === selectedFile)
        if (remaining?.unstaged) {
          setSelectedChangeSection('unstaged')
          setBaseRef('HEAD')
          setCompareRef('WORKING')
        } else {
          setSelectedChangeSection(null)
          setBaseRef(hist.commits[0]?.parent ?? 'EMPTY')
          setCompareRef(hist.commits[0]?.hash ?? 'HEAD')
        }
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    } finally {
      setCommitting(false)
    }
  }

  const handleUpload = async (fileList: FileList | File[]) => {
    if (!fileList || fileList.length === 0) return
    try {
      const res = await api.upload(fileList)
      setRepo(res.repo)
      loadProjects()
      const names = res.uploaded.map((u) => u.path)
      notify(`Imported ${names.length} document(s): ${names.join(', ')}`, 'success')
      if (names[0]) {
        const ch = res.repo.changes.find((c) => c.path === names[0])
        openDiffForChange(names[0], ch?.status ?? 'modified')
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleFetch = async (remote?: string) => {
    const r = remote || repo?.remotes[0]?.name || 'origin'
    setBusyAction('fetch')
    try {
      const res = await api.fetchRemote(r)
      setRepo(res.repo)
      const incCount = res.result.incoming_commits.length
      setSyncLog((prev) => [`$ git fetch ${r}\n${res.result.output}`, ...prev].slice(0, 12))
      notify(
        incCount > 0
          ? `Fetched from ${r}: ${incCount} incoming commit(s) ready to inspect or pull!`
          : `Fetched from ${r}: already up to date.`,
        'success'
      )
      if (incCount > 0) {
        setTab('sync')
        setMainView('sync')
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handlePull = async (remote?: string) => {
    const r = remote || repo?.remotes[0]?.name || 'origin'
    setBusyAction('pull')
    try {
      const res = await api.pullRemote(r)
      setRepo(res.repo)
      const hist = await api.getCommits(undefined, 100, showAllBranchesRef.current)
      setCommits(hist.commits)
      loadProjects()
      setSyncLog((prev) => [`$ git pull ${r} ${res.result.branch}\n${res.result.output}`, ...prev].slice(0, 12))
      notify(`Pulled latest documents from ${r}/${res.result.branch}`, 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handlePush = async (
    remote?: string,
    options?: { force?: boolean; forceWithLease?: boolean }
  ) => {
    const r = remote || repo?.remotes[0]?.name || 'origin'
    const branch = repo?.branch || 'current branch'
    setShowPushMenu(false)

    if (options?.forceWithLease) {
      const ok = await askConfirm({
        title: 'Force Push (--force-with-lease)',
        message: `Force push "${branch}" to "${r}"?`,
        detail:
          'This rewrites remote history (for example after amending a commit) while refusing to overwrite if teammates pushed newer commits.',
        confirmLabel: 'Force Push',
        danger: true,
      })
      if (!ok) return
    } else if (options?.force) {
      const ok = await askConfirm({
        title: 'Force Push (--force)',
        message: `Force push "${branch}" to "${r}"?`,
        detail: 'WARNING: This unconditionally overwrites the remote branch history.',
        confirmLabel: 'Force Push',
        danger: true,
      })
      if (!ok) return
    }

    setBusyAction('push')
    try {
      const res = await api.pushRemote(r, undefined, options)
      setRepo(res.repo)
      const flag = options?.forceWithLease
        ? ' --force-with-lease'
        : options?.force
          ? ' --force'
          : ''
      setSyncLog((prev) =>
        [`$ git push${flag} -u ${r} ${res.result.branch}\n${res.result.output}`, ...prev].slice(0, 12)
      )
      notify(
        flag
          ? `Force pushed (${flag.trim()}) ${res.result.branch} to ${r}`
          : `Pushed ${res.result.branch} to ${r}`,
        'success'
      )
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handleCreateBranch = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newBranchName.trim()) return
    await createBranchByName(newBranchName.trim())
    setNewBranchName('')
    setShowBranchPopover(false)
  }

  const createBranchByName = async (name: string) => {
    try {
      lastLocalWriteRef.current = Date.now()
      const res = await api.createBranch(name, true)
      setRepo(res.repo)
      const hist = await api.getCommits(undefined, 100, showAllBranches)
      setCommits(hist.commits)
      setRefreshToken((t) => t + 1)
      loadProjects()
      notify(`Switched to new branch "${res.branch.branch}"`, 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleCheckoutBranch = async (name: string) => {
    setCheckingOutTarget(name)
    try {
      lastLocalWriteRef.current = Date.now()
      const res = await api.checkoutBranch(name)
      setRepo(res.repo)
      const hist = await api.getCommits(undefined, 100, showAllBranches)
      setCommits(hist.commits)
      setShowBranchPopover(false)
      setRefreshToken((t) => t + 1)
      loadProjects()
      notify(`Switched to branch "${res.branch.branch}"`, 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    } finally {
      setCheckingOutTarget(null)
    }
  }

  const handleCheckoutCommit = async (commit: CommitInfo, preferredBranch?: string) => {
    const isCurrentlyDetached = Boolean(repo?.is_detached)
    const headHash = repo?.head_hash ?? null

    // If commit is a local branch tip, prefer checking out that local branch to avoid detaching unnecessarily
    const target = preferredBranch ?? commit.hash
    if (preferredBranch && !isCurrentlyDetached && repo?.branch === preferredBranch) {
      notify(`Already on branch "${preferredBranch}".`, 'info')
      return
    }
    if (!preferredBranch && headHash === commit.hash) {
      notify(`Already checked out at commit ${commit.short_hash}.`, 'info')
      return
    }

    setCheckingOutTarget(target)
    try {
      lastLocalWriteRef.current = Date.now()
      const res = await api.checkoutRef(target)
      setRepo(res.repo)
      const hist = await api.getCommits(undefined, 100, showAllBranches)
      setCommits(hist.commits)
      setRefreshToken((t) => t + 1)
      loadProjects()
      if (res.checkout.is_detached) {
        notify(`Checked out commit ${commit.short_hash} (${commit.message}) — Detached HEAD`, 'success')
      } else {
        notify(`Checked out branch "${res.checkout.branch}" (${commit.short_hash})`, 'success')
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    } finally {
      setCheckingOutTarget(null)
    }
  }

  const handleLaunchDemo = async (overwrite = false) => {
    setBusyAction('demo')
    try {
      const res = await api.setupDemo(overwrite)
      setRepo(res.repo)
      await loadRepo(true)
      setTab('changes')
      notify('Demo project ready! Try Visual Page mode or Fetch incoming remote updates.', 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    } finally {
      setBusyAction(null)
    }
  }

  const handleRestoreVersion = async (path: string, ref: string) => {
    try {
      lastLocalWriteRef.current = Date.now()
      const res = await api.restore(path, ref)
      setRepo(res.repo)
      setBaseRef('HEAD')
      setCompareRef('WORKING')
      setRefreshToken((t) => t + 1)
      loadProjects()
      notify(`Restored ${path} from ${ref}`, 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleRevertChange = async (path: string, base: string, target: RevertTarget) => {
    try {
      lastLocalWriteRef.current = Date.now()
      const res = await api.revertChange(path, base, target)
      setRepo(res.repo)
      syncSelectedFileAfterStatusChange(res.repo, path, 'unstaged')
      setRefreshToken((t) => t + 1)
      loadProjects()
      notify(`${res.reverted.summary} (${base})`, 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleStageChange = async (path: string, target: RevertTarget) => {
    try {
      lastLocalWriteRef.current = Date.now()
      const res = await api.stageChange(path, target)
      setRepo(res.repo)
      syncSelectedFileAfterStatusChange(res.repo, path, 'unstaged')
      setRefreshToken((t) => t + 1)
      loadProjects()
      notify(res.staged.summary, 'success')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleUnstageChange = async (path: string, target: RevertTarget) => {
    try {
      lastLocalWriteRef.current = Date.now()
      const res = await api.unstageChange(path, target)
      setRepo(res.repo)
      syncSelectedFileAfterStatusChange(res.repo, path, 'staged')
      setRefreshToken((t) => t + 1)
      loadProjects()
      notify(res.unstaged.summary, 'info')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const handleDiscard = async (path: string) => {
    const ok = await askConfirm({
      title: 'Discard Local Changes',
      message: `Discard all uncommitted changes to "${path}"?`,
      detail: 'The document will be reverted to match HEAD (or removed if untracked).',
      confirmLabel: 'Discard Changes',
      danger: true,
    })
    if (!ok) return
    try {
      const next = await api.discard(path)
      setRepo(next)
      syncSelectedFileAfterStatusChange(next, path, null)
      setRefreshToken((t) => t + 1)
      loadProjects()
      notify(`Discarded local changes to ${path}`, 'info')
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  const incomingCount = repo?.incoming?.commits?.length ?? 0

  return (
    <div className="h-screen flex flex-col bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100 overflow-hidden">
      {/* Top Navigation Bar */}
      <header className="h-14 shrink-0 bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-4 flex items-center justify-between gap-3 z-20">
        <div className="flex items-center gap-3 min-w-0">
          {/* Brand + Sidebar Collapse/Expand Toggle */}
          <div className="flex items-center gap-2 shrink-0">
            {repo?.is_git_repo && !quickCompareMode && (
              <button
                type="button"
                onClick={() => setSidebarCollapsed((c) => !c)}
                className="p-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300 transition"
                title={sidebarCollapsed ? 'Expand sidebar menu' : 'Collapse sidebar menu'}
              >
                {sidebarCollapsed ? (
                  <PanelLeftOpen className="w-4 h-4" />
                ) : (
                  <PanelLeftClose className="w-4 h-4" />
                )}
              </button>
            )}
            <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-indigo-600 to-violet-600 text-white flex items-center justify-center shadow-sm">
              <FileDiff className="w-4 h-4" />
            </div>
            <span className="font-bold tracking-tight text-slate-900 dark:text-white text-sm">
              DocGit
            </span>
          </div>

          <span className="text-slate-300 dark:text-slate-700">/</span>

          {/* Multi-Project Quick Switcher Dropdown */}
          <ProjectSwitcher
            projects={projects}
            activePath={repo?.path ?? ''}
            activeName={
              projects.find((p) => p.active)?.name || repo?.name || repo?.path || 'Select Project'
            }
            onSwitch={handleSwitchProject}
            onRemove={handleRemoveProject}
            onAddProject={() => setShowRepoModal(true)}
          />

          {/* Branch Selector */}
          {repo?.is_git_repo && (
            <div className="relative">
              <button
                onClick={() => setShowBranchPopover((v) => !v)}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium transition ${
                  repo.is_detached
                    ? 'border-amber-300 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900/50'
                    : 'border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200'
                }`}
                title={repo.is_detached ? 'Detached HEAD — click to switch branch or create a branch here' : `Current branch: ${repo.branch}`}
              >
                <GitBranch className={`w-3.5 h-3.5 ${repo.is_detached ? 'text-amber-600 dark:text-amber-400' : 'text-violet-600 dark:text-violet-400'}`} />
                <span>{repo.branch}</span>
              </button>

              {showBranchPopover && (
                <div className="absolute left-0 mt-1.5 w-64 bg-white dark:bg-slate-900 rounded-xl shadow-xl border border-slate-200 dark:border-slate-700 p-3 z-40 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                      Branches
                    </span>
                    <button onClick={() => setShowBranchPopover(false)} className="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200">
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                  <div className="max-h-40 overflow-auto space-y-1">
                    {repo.branches
                      .filter((b) => !b.is_remote)
                      .map((b) => (
                        <button
                          key={b.name}
                          onClick={() => !b.current && handleCheckoutBranch(b.name)}
                          className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg text-xs text-left ${
                            b.current
                              ? 'bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 font-semibold'
                              : 'hover:bg-slate-50 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-300'
                          }`}
                        >
                          <span className="truncate">{b.name}</span>
                          {b.current && <Check className="w-3.5 h-3.5" />}
                        </button>
                      ))}
                  </div>
                  <form onSubmit={handleCreateBranch} className="pt-2 border-t border-slate-100 dark:border-slate-800 flex gap-1.5">
                    <input
                      type="text"
                      value={newBranchName}
                      onChange={(e) => setNewBranchName(e.target.value)}
                      placeholder="new-branch-name"
                      className="flex-1 text-xs px-2 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
                    />
                    <button
                      type="submit"
                      className="px-2.5 py-1.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700"
                    >
                      <Plus className="w-3.5 h-3.5" />
                    </button>
                  </form>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Right Sync Toolbar + Quick Compare + Dark Theme Toggle */}
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => toggleQuickCompare()}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-semibold transition ${
              quickCompareMode
                ? 'bg-violet-600 hover:bg-violet-700 border-violet-600 text-white shadow-sm'
                : 'border-violet-200 dark:border-violet-800/80 bg-violet-50/70 dark:bg-violet-950/40 hover:bg-violet-100 dark:hover:bg-violet-950/70 text-violet-700 dark:text-violet-300'
            }`}
            title="Compare any two documents (v1 vs v2) outside of Git version control"
          >
            <ArrowLeftRight className="w-3.5 h-3.5" />
            Quick Compare
          </button>

          {repo?.is_git_repo && !quickCompareMode && (
            <>
              <div className="h-5 w-px bg-slate-200 dark:bg-slate-700 mx-0.5" />
              <button
                onClick={() => handleFetch()}
                disabled={busyAction !== null || repo.remotes.length === 0}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-sky-50 dark:hover:bg-sky-950/50 hover:border-sky-200 dark:hover:border-sky-700 hover:text-sky-700 dark:hover:text-sky-300 text-xs font-semibold text-slate-700 dark:text-slate-200 disabled:opacity-45 transition"
                title="Fetch latest documents from remote"
              >
                {busyAction === 'fetch' ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <CloudDownload className="w-3.5 h-3.5" />
                )}
                Fetch
                {incomingCount > 0 && (
                  <span className="px-1.5 py-0.2 rounded-full bg-sky-600 text-white text-[10px]">
                    {incomingCount}
                  </span>
                )}
              </button>

              <button
                onClick={() => handlePull()}
                disabled={busyAction !== null || repo.remotes.length === 0}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-indigo-50 dark:hover:bg-indigo-950/50 hover:border-indigo-200 dark:hover:border-indigo-700 hover:text-indigo-700 dark:hover:text-indigo-300 text-xs font-semibold text-slate-700 dark:text-slate-200 disabled:opacity-45 transition"
                title="Pull remote changes into workspace"
              >
                {busyAction === 'pull' ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <GitPullRequestArrow className="w-3.5 h-3.5" />
                )}
                Pull
                {repo.behind > 0 && (
                  <span className="px-1.5 py-0.2 rounded-full bg-indigo-600 text-white text-[10px]">
                    ↓{repo.behind}
                  </span>
                )}
              </button>

              <div className="relative inline-flex rounded-lg shadow-sm">
                <button
                  onClick={() => handlePush()}
                  disabled={busyAction !== null || repo.remotes.length === 0 || !repo.has_commits}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-l-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold disabled:opacity-45 transition"
                  title="Push local commits to remote"
                >
                  {busyAction === 'push' ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <CloudUpload className="w-3.5 h-3.5" />
                  )}
                  Push
                  {repo.ahead > 0 && (
                    <span className="px-1.5 py-0.2 rounded-full bg-white/20 text-white text-[10px]">
                      ↑{repo.ahead}
                    </span>
                  )}
                </button>
                <button
                  onClick={() => setShowPushMenu((v) => !v)}
                  disabled={busyAction !== null || repo.remotes.length === 0 || !repo.has_commits}
                  className="px-1.5 py-1.5 rounded-r-lg bg-indigo-600 hover:bg-indigo-700 border-l border-indigo-500 text-white disabled:opacity-45 transition"
                  title="More push options (Force Push)"
                >
                  <ChevronDown className="w-3.5 h-3.5" />
                </button>

                {showPushMenu && (
                  <div className="absolute right-0 top-full mt-1.5 w-64 bg-white dark:bg-slate-900 rounded-xl shadow-xl border border-slate-200 dark:border-slate-700 p-1.5 z-40 space-y-1">
                    <button
                      onClick={() => handlePush(undefined, { forceWithLease: true })}
                      className="w-full text-left px-2.5 py-2 rounded-lg hover:bg-amber-50 dark:hover:bg-amber-950/50 transition"
                    >
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-700 dark:text-amber-300">
                        <AlertTriangle className="w-3.5 h-3.5" />
                        Force Push (--force-with-lease)
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
                        Safer force push after amend; blocks if remote has new commits.
                      </p>
                    </button>
                    <button
                      onClick={() => handlePush(undefined, { force: true })}
                      className="w-full text-left px-2.5 py-2 rounded-lg hover:bg-rose-50 dark:hover:bg-rose-950/50 transition"
                    >
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-rose-700 dark:text-rose-300">
                        <AlertTriangle className="w-3.5 h-3.5" />
                        Force Push (--force)
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
                        Unconditionally overwrite the remote branch history.
                      </p>
                    </button>
                  </div>
                )}
              </div>

              <button
                onClick={() => {
                  loadRepo(false)
                  setRefreshToken((t) => t + 1)
                }}
                className="p-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 text-slate-500 dark:text-slate-400 transition"
                title="Refresh repository status and current diff"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>

              <span
                className={`hidden md:inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-[11px] font-medium ${
                  liveConnected
                    ? 'bg-emerald-50 dark:bg-emerald-950/50 border-emerald-200 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300'
                    : 'bg-slate-100 dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-400'
                }`}
                title={
                  liveConnected
                    ? 'Live watching local files — edits appear immediately'
                    : 'Connecting to live file watcher…'
                }
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    liveConnected ? 'bg-emerald-500 animate-pulse' : 'bg-slate-400'
                  }`}
                />
                Live
              </span>
            </>
          )}

          {/* Dark / Light Theme Toggle */}
          <button
            onClick={() => setDarkMode((d) => !d)}
            className="p-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-amber-300 transition"
            title={darkMode ? 'Switch to Light Theme' : 'Switch to Dark Theme'}
          >
            {darkMode ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>
        </div>
      </header>

      {/* Standalone Quick Compare Module (mounted on first open and preserved across switches) */}
      {quickCompareMounted && (
        <div className={quickCompareMode ? 'flex-1 flex min-h-0' : 'hidden'}>
          <QuickCompareView
            hasGitRepo={Boolean(repo?.is_git_repo)}
            onBackToRepo={() => toggleQuickCompare(false)}
          />
        </div>
      )}

      {/* Body (Version Track Workspace) */}
      <div className={quickCompareMode ? 'hidden' : 'flex-1 flex flex-col min-h-0'}>
      {loading ? (
        <div className="flex-1 flex items-center justify-center text-slate-500 dark:text-slate-400 gap-2">
          <Loader2 className="w-5 h-5 animate-spin text-indigo-600 dark:text-indigo-400" />
          <span className="text-sm">Loading DocGit project…</span>
        </div>
      ) : !repo?.is_git_repo ? (
        <div className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-xl w-full bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-sm p-8 text-center space-y-6">
            <div className="w-14 h-14 mx-auto rounded-2xl bg-gradient-to-br from-indigo-600 to-violet-600 text-white flex items-center justify-center shadow-md">
              <FileDiff className="w-7 h-7" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-slate-900 dark:text-white">Welcome to DocGit</h1>
              <p className="text-sm text-slate-500 dark:text-slate-400 mt-2 leading-relaxed">
                Git-backed version tracking for <code className="font-mono">.docx</code>,{' '}
                <code className="font-mono">.pdf</code>, <code className="font-mono">.xlsx</code>,{' '}
                <code className="font-mono">.pptx</code>, <code className="font-mono">.odt</code>, and more — preserving tables, pictures & layout with real Git push/fetch.
              </p>
              <p className="text-xs font-mono text-slate-400 mt-2">Current folder: {repo?.path}</p>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <button
                onClick={() => handleLaunchDemo(false)}
                disabled={busyAction !== null}
                className="inline-flex items-center justify-center gap-2 px-4 py-3 rounded-xl bg-indigo-600 text-white text-sm font-semibold hover:bg-indigo-700 shadow-sm transition"
              >
                {busyAction === 'demo' ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Sparkles className="w-4 h-4" />
                )}
                Launch Demo Project
              </button>
              <button
                onClick={async () => {
                  try {
                    const next = await api.initRepo()
                    setRepo(next)
                    await loadProjects()
                    notify('Initialized DocGit repository in current folder.', 'success')
                  } catch (err) {
                    notify(err instanceof Error ? err.message : String(err), 'error')
                  }
                }}
                className="inline-flex items-center justify-center gap-2 px-4 py-3 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 text-sm font-semibold hover:bg-slate-50 dark:hover:bg-slate-700 transition"
              >
                <FolderGit2 className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
                Initialize Current Folder
              </button>
            </div>

            <button
              type="button"
              onClick={() => toggleQuickCompare(true)}
              className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl border border-violet-200 dark:border-violet-800 bg-violet-50/70 dark:bg-violet-950/40 hover:bg-violet-100 dark:hover:bg-violet-950/70 text-violet-700 dark:text-violet-300 text-sm font-semibold transition"
            >
              <ArrowLeftRight className="w-4 h-4" />
              Quick Compare Two Documents (No Git)
            </button>

            <button
              onClick={() => setShowRepoModal(true)}
              className="text-xs font-medium text-indigo-600 dark:text-indigo-400 hover:underline"
            >
              Or open another local folder / clone an existing Git remote →
            </button>
          </div>
        </div>
      ) : (
        <div className="flex-1 flex min-h-0">
          {/* Left Sidebar (Expanded or Collapsed Rail) */}
          {sidebarCollapsed ? (
            <aside className="w-12 shrink-0 bg-white dark:bg-slate-900 border-r border-slate-200 dark:border-slate-800 flex flex-col items-center py-2 gap-1.5 min-h-0 select-none">
              <button
                type="button"
                onClick={() => setSidebarCollapsed(false)}
                className="p-2 rounded-lg text-slate-500 dark:text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-300 hover:bg-indigo-50 dark:hover:bg-indigo-950/60 transition"
                title="Expand sidebar menu"
              >
                <PanelLeftOpen className="w-4 h-4" />
              </button>
              <div className="w-6 border-t border-slate-200 dark:border-slate-800 my-0.5" />
              {[
                { id: 'changes', label: 'Changes', Icon: FileDiff, badge: visibleChanges.length },
                { id: 'docs', label: 'Docs', Icon: Files, badge: repo.files.length },
                { id: 'history', label: 'History', Icon: History, badge: 0 },
                { id: 'sync', label: 'Sync', Icon: CloudUpload, badge: incomingCount },
              ].map(({ id, label, Icon, badge }) => {
                const active = tab === id
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => {
                      setTab(id as SidebarTab)
                      setSidebarCollapsed(false)
                      if (id === 'history') setMainView('history')
                      else if (id === 'sync') setMainView('sync')
                      else setMainView('diff')
                    }}
                    className={`relative p-2 rounded-lg transition ${
                      active
                        ? 'bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 ring-1 ring-indigo-200 dark:ring-indigo-800'
                        : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800'
                    }`}
                    title={`${label} (click to expand)`}
                  >
                    <Icon className="w-4 h-4" />
                    {badge > 0 && (
                      <span
                        className={`absolute -top-0.5 -right-0.5 min-w-[15px] h-[15px] px-1 flex items-center justify-center text-[9px] rounded-full font-bold ${
                          id === 'sync'
                            ? 'bg-sky-500 text-white'
                            : 'bg-indigo-600 text-white'
                        }`}
                      >
                        {badge > 99 ? '99+' : badge}
                      </span>
                    )}
                  </button>
                )
              })}
            </aside>
          ) : (
            <>
              <aside
                style={{ width: `${sidebarWidth}px` }}
                className="shrink-0 bg-white dark:bg-slate-900 flex flex-col min-h-0 overflow-hidden"
              >
                <div className="grid grid-cols-4 border-b border-slate-200 dark:border-slate-800 p-1.5 gap-1 bg-slate-50/70 dark:bg-slate-950/60">
                  {[
                    { id: 'changes', label: 'Changes', Icon: FileDiff, badge: visibleChanges.length },
                    { id: 'docs', label: 'Docs', Icon: Files, badge: repo.files.length },
                    { id: 'history', label: 'History', Icon: History, badge: 0 },
                    { id: 'sync', label: 'Sync', Icon: CloudUpload, badge: incomingCount },
                  ].map(({ id, label, Icon, badge }) => {
                    const active = tab === id
                    return (
                      <button
                        key={id}
                        onClick={() => {
                          if (active) {
                            setSidebarCollapsed(true)
                            return
                          }
                          setTab(id as SidebarTab)
                          if (id === 'history') setMainView('history')
                          else if (id === 'sync') setMainView('sync')
                          else setMainView('diff')
                        }}
                        title={active ? `Click again to collapse sidebar` : label}
                        className={`flex flex-col items-center justify-center py-1.5 px-1 rounded-lg text-[11px] font-semibold transition relative ${
                          active
                            ? 'bg-white dark:bg-slate-800 text-indigo-700 dark:text-indigo-300 shadow-sm border border-slate-200/80 dark:border-slate-700'
                            : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-slate-200'
                        }`}
                      >
                        <Icon className="w-3.5 h-3.5 mb-0.5" />
                    <span>{label}</span>
                    {badge > 0 && (
                      <span
                        className={`absolute top-1 right-1.5 text-[9px] px-1 rounded-full font-bold ${
                          id === 'sync'
                            ? 'bg-sky-500 text-white'
                            : active
                              ? 'bg-indigo-100 dark:bg-indigo-900 text-indigo-700 dark:text-indigo-200'
                              : 'bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300'
                        }`}
                      >
                        {badge}
                      </span>
                    )}
                  </button>
                )
              })}
            </div>

            {/* Related Document Groups Strip */}
            {(tab === 'changes' || tab === 'docs') && (
              <div className="px-3 py-2 border-b border-slate-100 dark:border-slate-800 flex items-center gap-1.5 overflow-x-auto bg-white dark:bg-slate-900">
                <button
                  onClick={() => setActiveGroupId(null)}
                  className={`text-[11px] font-medium px-2 py-0.5 rounded-full shrink-0 border transition ${
                    activeGroupId === null
                      ? 'bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 border-slate-900 dark:border-slate-100'
                      : 'bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-700'
                  }`}
                >
                  All
                </button>
                {repo.groups.map((g) => (
                  <button
                    key={g.id}
                    onClick={() => setActiveGroupId(activeGroupId === g.id ? null : g.id)}
                    className={`text-[11px] font-medium px-2 py-0.5 rounded-full shrink-0 border transition ${
                      activeGroupId === g.id
                        ? 'bg-indigo-600 text-white border-indigo-600'
                        : 'bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-700'
                    }`}
                    title={g.description || g.name}
                  >
                    {g.name}
                  </button>
                ))}
                <button
                  onClick={() => setShowGroupsModal(true)}
                  className="ml-auto p-1 rounded-md text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400 hover:bg-indigo-50 dark:hover:bg-indigo-950/60 shrink-0"
                  title="Manage Related Document Groups"
                >
                  <FolderKanban className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            {/* Drag-and-Drop Document Import Zone */}
            {(tab === 'changes' || tab === 'docs') && (
              <div
                onDragOver={(e) => {
                  e.preventDefault()
                  setDragOver(true)
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault()
                  setDragOver(false)
                  if (e.dataTransfer.files?.length) handleUpload(e.dataTransfer.files)
                }}
                onClick={() => fileInputRef.current?.click()}
                className={`mx-3 mt-2.5 px-3 py-2 rounded-xl border border-dashed text-center cursor-pointer transition ${
                  dragOver
                    ? 'border-indigo-500 bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300'
                    : 'border-slate-300 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/50 hover:border-indigo-400 dark:hover:border-indigo-500 hover:bg-indigo-50/40 dark:hover:bg-indigo-950/30 text-slate-500 dark:text-slate-400'
                }`}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept=".docx,.pdf,.xlsx,.xlsm,.pptx,.odt,.ods,.odp,.csv,.tsv,.rtf,.md,.txt,.json,.xml,.html"
                  className="hidden"
                  onChange={(e) => {
                    if (e.target.files?.length) handleUpload(e.target.files)
                    e.target.value = ''
                  }}
                />
                <div className="flex items-center justify-center gap-1.5 text-xs font-medium">
                  <Upload className="w-3.5 h-3.5 text-indigo-500 dark:text-indigo-400" />
                  <span>Drop or import .docx, .pdf, .xlsx…</span>
                </div>
              </div>
            )}

            {/* Sidebar List */}
            {tab === 'changes' ? (
              <div
                ref={changesSplitContainerRef}
                style={{ gridTemplateRows: `${unstagedSplitPct}fr 10px ${100 - unstagedSplitPct}fr` }}
                className="flex-1 grid min-h-0 overflow-hidden mt-2 border-t border-slate-200 dark:border-slate-800"
              >
                {/* TOP PANE: Unstaged */}
                <div className="min-h-0 flex flex-col overflow-hidden">
                  <div className="px-3 py-1.5 bg-slate-50/90 dark:bg-slate-900/90 border-b border-slate-200/80 dark:border-slate-800 flex items-center justify-between gap-2 shrink-0">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="text-xs font-semibold text-slate-800 dark:text-slate-100">
                        Unstaged
                      </span>
                      <span className="text-[10px] font-semibold px-1.5 py-0.2 rounded-full bg-slate-200/80 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                        {unstagedChanges.length}
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={unstagedChanges.length === 0}
                      onClick={handleStageAll}
                      className="px-2.5 py-0.5 rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-emerald-50 dark:hover:bg-emerald-950/50 hover:border-emerald-300 dark:hover:border-emerald-700 hover:text-emerald-700 dark:hover:text-emerald-300 text-[11px] font-semibold text-slate-700 dark:text-slate-200 disabled:opacity-40 disabled:pointer-events-none transition"
                      title={activeGroup ? `Stage all unstaged in "${activeGroup.name}"` : 'Stage all unstaged files'}
                    >
                      Stage{unstagedChanges.length > 1 ? ' All' : ''}
                    </button>
                  </div>

                  <div className="flex-1 overflow-auto p-1.5 space-y-0.5">
                    {unstagedChanges.length === 0 ? (
                      <div className="h-full flex flex-col items-center justify-center px-4 py-4 text-center">
                        <p className="text-[11px] text-slate-400 dark:text-slate-500">
                          No unstaged changes
                        </p>
                      </div>
                    ) : (
                      unstagedChanges.map((ch) => {
                        const active =
                          selectedFile === ch.path &&
                          selectedChangeSection === 'unstaged' &&
                          mainView === 'diff'
                        const rowStatus = ch.unstaged_status ?? ch.status
                        return (
                          <div
                            key={`unstaged:${ch.path}`}
                            onClick={() => openDiffForChange(ch.path, rowStatus, 'unstaged', ch)}
                            onContextMenu={(e) => {
                              e.preventDefault()
                              e.stopPropagation()
                              setFileCtxMenu({
                                x: Math.min(e.clientX, window.innerWidth - 210),
                                y: Math.min(e.clientY, window.innerHeight - 170),
                                change: ch,
                                section: 'unstaged',
                              })
                            }}
                            className={`group flex items-center gap-2 px-2 py-1.5 rounded-lg cursor-pointer transition ${
                              active
                                ? 'bg-indigo-50 dark:bg-indigo-950/60 ring-1 ring-indigo-200 dark:ring-indigo-800'
                                : 'hover:bg-slate-50 dark:hover:bg-slate-800/70'
                            }`}
                          >
                            <FileCategoryIcon category={ch.category} className="w-3.5 h-3.5 shrink-0" />
                            <div className="min-w-0 flex-1">
                              <p className="text-xs font-medium text-slate-800 dark:text-slate-100 truncate">
                                {ch.name}
                              </p>
                              {ch.path !== ch.name && (
                                <p className="text-[10px] text-slate-400 truncate">{ch.path}</p>
                              )}
                            </div>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleStageFile(ch.path)
                              }}
                              className="opacity-0 group-hover:opacity-100 p-1 rounded text-emerald-600 dark:text-emerald-400 hover:bg-emerald-50 dark:hover:bg-emerald-950/60 transition"
                              title="Stage file"
                            >
                              <Plus className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleDiscard(ch.path)
                              }}
                              className="opacity-0 group-hover:opacity-100 p-1 rounded text-slate-400 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/50 transition"
                              title="Discard changes"
                            >
                              <RotateCcw className="w-3 h-3" />
                            </button>
                            <StatusPill status={rowStatus} />
                          </div>
                        )
                      })
                    )}
                  </div>
                </div>

                {/* Draggable Splitter between Unstaged and Staged */}
                <div
                  role="separator"
                  tabIndex={0}
                  aria-orientation="horizontal"
                  aria-label="Resize Unstaged and Staged panes"
                  aria-valuenow={Math.round(unstagedSplitPct)}
                  onPointerDown={(e) => {
                    if (e.button !== 0) return
                    e.preventDefault()
                    e.currentTarget.setPointerCapture(e.pointerId)
                    setIsResizingSplit(true)
                  }}
                  onPointerMove={(e) => {
                    if (!isResizingSplit) return
                    updateSplitFromClientY(e.clientY)
                  }}
                  onPointerUp={(e) => {
                    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                      e.currentTarget.releasePointerCapture(e.pointerId)
                    }
                    setIsResizingSplit(false)
                  }}
                  onPointerCancel={() => setIsResizingSplit(false)}
                  onDoubleClick={() => {
                    setIsResizingSplit(false)
                    setUnstagedSplitPct(50)
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'ArrowUp') {
                      e.preventDefault()
                      setUnstagedSplitPct((p) => Math.max(12, Math.round(p - 5)))
                    } else if (e.key === 'ArrowDown') {
                      e.preventDefault()
                      setUnstagedSplitPct((p) => Math.min(88, Math.round(p + 5)))
                    } else if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      setUnstagedSplitPct(50)
                    }
                  }}
                  title="Drag to resize Unstaged / Staged panes (double-click to reset to 50/50)"
                  className={`group/split h-[10px] cursor-row-resize flex items-center justify-center border-y transition-colors select-none touch-none focus:outline-none ${
                    isResizingSplit
                      ? 'bg-indigo-100 dark:bg-indigo-950/80 border-indigo-400 dark:border-indigo-600'
                      : 'bg-slate-100/90 dark:bg-slate-900/95 border-slate-200 dark:border-slate-800 hover:bg-indigo-50 dark:hover:bg-indigo-950/50 hover:border-indigo-300 dark:hover:border-indigo-700'
                  }`}
                >
                  <span
                    className={`w-10 h-1 rounded-full transition-colors ${
                      isResizingSplit
                        ? 'bg-indigo-500'
                        : 'bg-slate-300 dark:bg-slate-700 group-hover/split:bg-indigo-400 dark:group-hover/split:bg-indigo-500'
                    }`}
                  />
                </div>

                {/* BOTTOM PANE: Staged */}
                <div className="min-h-0 flex flex-col overflow-hidden">
                  <div className="px-3 py-1.5 bg-slate-50/90 dark:bg-slate-900/90 border-b border-slate-200/80 dark:border-slate-800 flex items-center justify-between gap-2 shrink-0">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="text-xs font-semibold text-slate-800 dark:text-slate-100">
                        Staged
                      </span>
                      <span
                        className={`text-[10px] font-semibold px-1.5 py-0.2 rounded-full ${
                          stagedChanges.length > 0
                            ? 'bg-emerald-100 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300'
                            : 'bg-slate-200/80 dark:bg-slate-800 text-slate-600 dark:text-slate-300'
                        }`}
                      >
                        {stagedChanges.length}
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={stagedChanges.length === 0}
                      onClick={handleUnstageAll}
                      className="px-2.5 py-0.5 rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-amber-50 dark:hover:bg-amber-950/50 hover:border-amber-300 dark:hover:border-amber-700 hover:text-amber-700 dark:hover:text-amber-300 text-[11px] font-semibold text-slate-700 dark:text-slate-200 disabled:opacity-40 disabled:pointer-events-none transition"
                      title={activeGroup ? `Unstage all staged in "${activeGroup.name}"` : 'Unstage all staged files'}
                    >
                      Unstage{stagedChanges.length > 1 ? ' All' : ''}
                    </button>
                  </div>

                  <div className="flex-1 overflow-auto p-1.5 space-y-0.5">
                    {stagedChanges.length === 0 ? (
                      <div className="h-full flex flex-col items-center justify-center px-4 py-4 text-center">
                        <p className="text-[11px] text-slate-400 dark:text-slate-500">
                          No staged changes
                        </p>
                      </div>
                    ) : (
                      stagedChanges.map((ch) => {
                        const active =
                          selectedFile === ch.path &&
                          selectedChangeSection === 'staged' &&
                          mainView === 'diff'
                        const rowStatus = ch.staged_status ?? ch.status
                        return (
                          <div
                            key={`staged:${ch.path}`}
                            onClick={() => openDiffForChange(ch.path, rowStatus, 'staged', ch)}
                            onContextMenu={(e) => {
                              e.preventDefault()
                              e.stopPropagation()
                              setFileCtxMenu({
                                x: Math.min(e.clientX, window.innerWidth - 210),
                                y: Math.min(e.clientY, window.innerHeight - 170),
                                change: ch,
                                section: 'staged',
                              })
                            }}
                            className={`group flex items-center gap-2 px-2 py-1.5 rounded-lg cursor-pointer transition ${
                              active
                                ? 'bg-emerald-50 dark:bg-emerald-950/40 ring-1 ring-emerald-300 dark:ring-emerald-800'
                                : 'hover:bg-slate-50 dark:hover:bg-slate-800/70'
                            }`}
                          >
                            <FileCategoryIcon category={ch.category} className="w-3.5 h-3.5 shrink-0" />
                            <div className="min-w-0 flex-1">
                              <p className="text-xs font-medium text-slate-800 dark:text-slate-100 truncate">
                                {ch.name}
                              </p>
                              {ch.path !== ch.name && (
                                <p className="text-[10px] text-slate-400 truncate">{ch.path}</p>
                              )}
                            </div>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleUnstageFile(ch.path)
                              }}
                              className="opacity-0 group-hover:opacity-100 p-1 rounded text-amber-600 dark:text-amber-400 hover:bg-amber-50 dark:hover:bg-amber-950/60 transition"
                              title="Unstage file"
                            >
                              <Minus className="w-3.5 h-3.5" />
                            </button>
                            <StatusPill status={rowStatus} />
                          </div>
                        )
                      })
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <div className="flex-1 overflow-auto p-2.5 space-y-1">
                {tab === 'docs' && (
                <>
                  <div className="px-1.5 py-1 flex items-center justify-between">
                    <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                      Tracked Documents ({filteredFiles.length})
                    </span>
                  </div>
                  {filteredFiles.map((f) => {
                    const active = selectedFile === f.path && mainView === 'diff'
                    return (
                      <div
                        key={f.path}
                        onClick={() => openDiffForDoc(f.path)}
                        className={`group flex items-center gap-2 px-2 py-2 rounded-lg cursor-pointer transition ${
                          active
                            ? 'bg-indigo-50 dark:bg-indigo-950/60 ring-1 ring-indigo-200 dark:ring-indigo-800'
                            : 'hover:bg-slate-50 dark:hover:bg-slate-800/70'
                        }`}
                      >
                        <FileCategoryIcon category={f.category} className="w-3.5 h-3.5" />
                        <div className="min-w-0 flex-1">
                          <p className="text-xs font-medium text-slate-800 dark:text-slate-100 truncate">
                            {f.name}
                          </p>
                          <p className="text-[10px] text-slate-400">
                            {formatBytes(f.size_bytes)}
                          </p>
                        </div>
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            setHistoryFilterFile(f.path)
                            setTab('history')
                            setMainView('history')
                          }}
                          className="opacity-0 group-hover:opacity-100 p-1 rounded text-slate-400 hover:text-indigo-600 dark:hover:text-indigo-400 hover:bg-indigo-50 dark:hover:bg-indigo-950/60 transition"
                          title="View version history of this document"
                        >
                          <History className="w-3.5 h-3.5" />
                        </button>
                        <StatusPill status={f.status} />
                      </div>
                    )
                  })}
                </>
              )}

              {tab === 'history' && (
                <div className="space-y-1">
                  <p className="px-1.5 py-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                    Commit Tree ({commits.length})
                  </p>
                  <p className="px-1.5 pb-1 text-[10px] text-slate-400">
                    Double-click any commit to check it out
                  </p>
                  {commits.map((c) => {
                    const isHead = Boolean(c.is_head || (repo.head_hash && c.hash === repo.head_hash))
                    const localRef = c.refs
                      .map((r) => (r.startsWith('HEAD -> ') ? r.slice('HEAD -> '.length).trim() : r.trim()))
                      .find(
                        (r) =>
                          r &&
                          r !== 'HEAD' &&
                          !r.startsWith('tag: ') &&
                          !r.includes('/')
                      )
                    return (
                      <button
                        key={c.hash}
                        onClick={() => {
                          setSelectedCommitHash(c.hash)
                          setMainView('history')
                        }}
                        onDoubleClick={() => handleCheckoutCommit(c, localRef)}
                        className={`w-full text-left px-2.5 py-2 rounded-lg transition space-y-0.5 ${
                          isHead
                            ? 'bg-indigo-50 dark:bg-indigo-950/60 ring-1 ring-indigo-200 dark:ring-indigo-800'
                            : 'hover:bg-slate-50 dark:hover:bg-slate-800/70'
                        }`}
                        title={
                          isHead
                            ? `Active HEAD (${c.short_hash})`
                            : `Double-click to checkout ${localRef ?? c.short_hash}`
                        }
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            {isHead && <span className="w-1.5 h-1.5 rounded-full bg-indigo-500 shrink-0" />}
                            <code className="text-[11px] font-mono font-semibold text-indigo-600 dark:text-indigo-400">
                              {c.short_hash}
                            </code>
                            {localRef && (
                              <span className="text-[9px] font-semibold px-1.5 py-0.2 rounded-full bg-emerald-50 dark:bg-emerald-950/70 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800 truncate max-w-[90px]">
                                {localRef}
                              </span>
                            )}
                          </div>
                          <span className="text-[10px] text-slate-400 shrink-0">
                            {new Date(c.date).toLocaleDateString()}
                          </span>
                        </div>
                        <p className="text-xs font-medium text-slate-800 dark:text-slate-100 truncate">
                          {c.message}
                        </p>
                        <p className="text-[10px] text-slate-400">
                          {c.files.length} document(s) • {c.author}
                        </p>
                      </button>
                    )
                  })}
                </div>
              )}

              {tab === 'sync' && (
                <div className="p-2 space-y-3 text-xs text-slate-600 dark:text-slate-300">
                  <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 space-y-1">
                    <p className="font-semibold text-slate-800 dark:text-slate-100">Sync Status</p>
                    <p>Branch: <code className="font-mono font-semibold">{repo.branch}</code></p>
                    <p>Upstream: <code className="font-mono">{repo.upstream ?? 'Not set'}</code></p>
                    <p>Ahead: {repo.ahead} • Behind: {repo.behind}</p>
                  </div>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    Use the panel on the right to manage Git remotes, fetch incoming document revisions, inspect diffs before pulling, and push your committed documents.
                  </p>
                </div>
              )}
              </div>
            )}

            {/* Commit Box */}
            {tab === 'changes' && (
              <div className="border-t border-slate-200 dark:border-slate-800 p-3 bg-slate-50/70 dark:bg-slate-950/60 space-y-2">
                <input
                  type="text"
                  value={commitMsg}
                  onChange={(e) => setCommitMsg(e.target.value)}
                  placeholder={
                    amendMode
                      ? 'Commit subject (blank keeps existing)…'
                      : 'Commit subject'
                  }
                  className="w-full text-xs px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                />
                <textarea
                  rows={2}
                  value={commitDesc}
                  onChange={(e) => setCommitDesc(e.target.value)}
                  placeholder="Description (optional)"
                  className="w-full text-xs px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 resize-none focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                />

                {repo.has_commits && (
                  <label className="flex items-center justify-between gap-2 text-[11px] text-slate-600 dark:text-slate-300 cursor-pointer select-none">
                    <span className="inline-flex items-center gap-1.5 font-medium">
                      <input
                        type="checkbox"
                        checked={amendMode}
                        onChange={(e) => {
                          const checked = e.target.checked
                          setAmendMode(checked)
                          if (checked && !commitMsg.trim() && commits[0]?.message) {
                            setCommitMsg(commits[0].message)
                          }
                        }}
                        className="rounded border-slate-300 dark:border-slate-600 text-amber-600 focus:ring-amber-500/30"
                      />
                      Amend
                    </span>
                    {commits[0] && (
                      <code className="font-mono text-[10px] text-slate-400">
                        {commits[0].short_hash}
                      </code>
                    )}
                  </label>
                )}

                {amendMode && (
                  <p className="text-[10px] text-amber-700 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800/70 rounded-md px-2 py-1 leading-snug">
                    Rewrites HEAD commit. If already pushed to remote, use <strong>Force Push</strong> afterwards.
                  </p>
                )}

                <div className="flex gap-1.5">
                  {totalStagedCount > 0 ? (
                    <>
                      <button
                        disabled={committing || (!amendMode && !commitMsg.trim())}
                        onClick={() => handleCommit(false)}
                        className={`flex-1 inline-flex items-center justify-center gap-1.5 py-2 rounded-lg text-white text-xs font-semibold disabled:opacity-45 transition ${
                          amendMode
                            ? 'bg-amber-600 hover:bg-amber-700'
                            : 'bg-emerald-600 hover:bg-emerald-700'
                        }`}
                      >
                        {committing && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                        {amendMode
                          ? `Amend Staged (${totalStagedCount})`
                          : `Commit Staged (${totalStagedCount})`}
                      </button>
                      {totalUnstagedCount > 0 && (
                        <button
                          disabled={committing || (!amendMode && !commitMsg.trim())}
                          onClick={() => handleCommit(true)}
                          className="px-2.5 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-700 text-xs font-semibold disabled:opacity-45 transition"
                          title="Stage all unstaged changes and commit everything"
                        >
                          All
                        </button>
                      )}
                    </>
                  ) : (
                    <button
                      disabled={
                        committing ||
                        (amendMode
                          ? visibleChanges.length === 0 && !commitMsg.trim()
                          : visibleChanges.length === 0 || !commitMsg.trim())
                      }
                      onClick={() => handleCommit(true)}
                      className={`flex-1 inline-flex items-center justify-center gap-1.5 py-2 rounded-lg text-white text-xs font-semibold disabled:opacity-45 transition ${
                        amendMode
                          ? 'bg-amber-600 hover:bg-amber-700'
                          : 'bg-indigo-600 hover:bg-indigo-700'
                      }`}
                    >
                      {committing && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      {amendMode
                        ? visibleChanges.length > 0
                          ? `Amend All (${visibleChanges.length})`
                          : 'Amend Commit'
                        : `Commit All (${visibleChanges.length})`}
                    </button>
                  )}
                </div>
              </div>
            )}
              </aside>

              {/* Draggable Horizontal Resizer (Left / Right) */}
              <div
                role="separator"
                tabIndex={0}
                aria-orientation="vertical"
                aria-label="Resize sidebar menu width"
                aria-valuenow={Math.round(sidebarWidth)}
                onPointerDown={(e) => {
                  if (e.button !== 0) return
                  e.preventDefault()
                  e.currentTarget.setPointerCapture(e.pointerId)
                  setIsResizingSidebar(true)
                }}
                onPointerMove={(e) => {
                  if (!isResizingSidebar) return
                  if (e.clientX < 135) {
                    setIsResizingSidebar(false)
                    setSidebarCollapsed(true)
                    return
                  }
                  const maxW = Math.min(640, Math.max(360, Math.floor(window.innerWidth * 0.6)))
                  const nextW = Math.max(220, Math.min(maxW, Math.round(e.clientX)))
                  setSidebarWidth(nextW)
                }}
                onPointerUp={(e) => {
                  if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                    e.currentTarget.releasePointerCapture(e.pointerId)
                  }
                  setIsResizingSidebar(false)
                }}
                onPointerCancel={() => setIsResizingSidebar(false)}
                onDoubleClick={() => {
                  setIsResizingSidebar(false)
                  setSidebarWidth(320)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'ArrowLeft') {
                    e.preventDefault()
                    setSidebarWidth((w) => Math.max(220, w - 20))
                  } else if (e.key === 'ArrowRight') {
                    e.preventDefault()
                    setSidebarWidth((w) => Math.min(640, w + 20))
                  } else if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    setSidebarWidth(320)
                  }
                }}
                title="Drag left/right to resize sidebar (double-click to reset width, drag past left edge to collapse)"
                className={`group/hsplit w-[6px] shrink-0 cursor-col-resize flex items-center justify-center border-x transition-colors select-none touch-none focus:outline-none ${
                  isResizingSidebar
                    ? 'bg-indigo-100 dark:bg-indigo-950/80 border-indigo-400 dark:border-indigo-600'
                    : 'bg-slate-100/70 dark:bg-slate-900/90 border-slate-200 dark:border-slate-800 hover:bg-indigo-50 dark:hover:bg-indigo-950/50 hover:border-indigo-300 dark:hover:border-indigo-700'
                }`}
              >
                <span
                  className={`h-10 w-1 rounded-full transition-colors ${
                    isResizingSidebar
                      ? 'bg-indigo-500'
                      : 'bg-slate-300 dark:bg-slate-700 group-hover/hsplit:bg-indigo-400 dark:group-hover/hsplit:bg-indigo-500'
                  }`}
                />
              </div>
            </>
          )}

          {/* Main Content Workspace */}
          <main className="flex-1 min-w-0 min-h-0 flex flex-col">
            {mainView === 'sync' ? (
              <SyncPanel
                repo={repo}
                syncLog={syncLog}
                busyAction={busyAction}
                onFetch={handleFetch}
                onPull={handlePull}
                onPush={handlePush}
                onAddRemote={async (name, url) => {
                  const res = await api.addRemote(name, url)
                  setRepo(res.repo)
                  notify(`Saved remote "${name}"`, 'success')
                }}
                onRemoveRemote={async (name) => {
                  const res = await api.removeRemote(name)
                  setRepo(res.repo)
                  notify(`Removed remote "${name}"`, 'info')
                }}
                onCreateLocalRemote={async (name) => {
                  const res = await api.createLocalBareRemote(name)
                  setRepo(res.repo)
                  notify(`Created local bare remote "${res.remote.name}" at ${res.remote.url}`, 'success')
                }}
                onInspectIncomingDiff={(filePath, remoteRef) => {
                  setSelectedFile(filePath)
                  setBaseRef('HEAD')
                  setCompareRef(remoteRef)
                  setMainView('diff')
                }}
              />
            ) : mainView === 'history' ? (
              <HistoryView
                commits={filteredHistoryCommits}
                branches={repo.branches}
                currentBranch={repo.branch}
                headHash={repo.head_hash ?? null}
                isDetached={Boolean(repo.is_detached)}
                showAllBranches={showAllBranches}
                onToggleAllBranches={handleToggleAllBranches}
                filterFile={historyFilterFile}
                onClearFilter={() => setHistoryFilterFile(null)}
                selectedCommitHash={selectedCommitHash}
                checkingOutTarget={checkingOutTarget}
                onCheckoutCommit={handleCheckoutCommit}
                onCheckoutBranch={handleCheckoutBranch}
                onCreateBranch={createBranchByName}
                onSelectCommitFile={(filePath, base, compare) => {
                  setSelectedFile(filePath)
                  setBaseRef(base)
                  setCompareRef(compare)
                  setMainView('diff')
                }}
                onNotify={notify}
              />
            ) : selectedFile ? (
              <DiffViewer
                filePath={selectedFile}
                baseRef={baseRef}
                compareRef={compareRef}
                commits={fileCommits}
                remoteRefs={remoteRefs}
                refreshToken={refreshToken}
                onChangeRefs={(b, c) => {
                  setBaseRef(b)
                  setCompareRef(c)
                }}
                onRestoreVersion={handleRestoreVersion}
                onRevertChange={handleRevertChange}
                onStageChange={handleStageChange}
                onUnstageChange={handleUnstageChange}
                onConfirm={askConfirm}
              />
            ) : (
              <div className="flex-1 flex flex-col items-center justify-center text-slate-400 p-8 text-center gap-3 bg-white dark:bg-slate-900">
                <FileDiff className="w-10 h-10 text-slate-300 dark:text-slate-700" />
                <div>
                  <p className="text-sm font-semibold text-slate-600 dark:text-slate-300">
                    Select a document to compare
                  </p>
                  <p className="text-xs text-slate-400 dark:text-slate-500 mt-1">
                    Pick a changed document or drop new .docx, .pdf, or .xlsx files into the sidebar.
                  </p>
                </div>
              </div>
            )}
          </main>
        </div>
      )}
      </div>

      {/* Modals */}
      {showRepoModal && (
        <RepoModal
          currentPath={repo?.path ?? ''}
          onClose={() => setShowRepoModal(false)}
          onOpenRepo={async (p, init, name) => {
            const next = await api.openRepo(p, init, name)
            setRepo(next)
            setSelectedFile(null)
            setActiveGroupId(null)
            await loadRepo(true)
            notify(`Switched to project "${name || next.name || next.path}"`, 'success')
          }}
          onCloneRepo={async (url, targetPath) => {
            const res = await api.cloneRepo(url, targetPath)
            setRepo(res.repo)
            await loadRepo(true)
            notify(`Cloned ${url}`, 'success')
          }}
          onLaunchDemo={handleLaunchDemo}
        />
      )}

      {showGroupsModal && repo && (
        <GroupsModal
          groups={repo.groups}
          files={repo.files}
          onClose={() => setShowGroupsModal(false)}
          onSave={async (groups: DocumentGroup[]) => {
            const res = await api.saveGroups(groups)
            setRepo(res.repo)
            notify('Saved related document groups.', 'success')
          }}
        />
      )}

      {/* In-app Native-Style Confirm Modal */}
      <ConfirmModal options={confirmState?.options ?? null} onResolve={resolveConfirm} />

      {/* Custom Desktop Context Menu for Changed Files */}
      {fileCtxMenu && (
        <div
          style={{ left: fileCtxMenu.x, top: fileCtxMenu.y }}
          onMouseDown={(e) => e.stopPropagation()}
          className="fixed z-50 w-48 bg-white dark:bg-slate-900 rounded-xl shadow-2xl border border-slate-200 dark:border-slate-700 py-1.5 text-xs select-none"
        >
          <div className="px-3 py-1 border-b border-slate-100 dark:border-slate-800 mb-1">
            <p className="font-medium text-slate-800 dark:text-slate-100 truncate">
              {fileCtxMenu.change.name}
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              const { change, section } = fileCtxMenu
              setFileCtxMenu(null)
              openDiffForChange(
                change.path,
                (section === 'staged' ? change.staged_status : change.unstaged_status) ?? change.status,
                section,
                change
              )
            }}
            className="w-full px-3 py-1.5 text-left flex items-center gap-2 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
          >
            <FileDiff className="w-3.5 h-3.5" />
            <span>Open Diff</span>
          </button>
          <button
            type="button"
            onClick={() => {
              const { change, section } = fileCtxMenu
              setFileCtxMenu(null)
              if (section === 'staged') {
                handleUnstageFile(change.path)
              } else {
                handleStageFile(change.path)
              }
            }}
            className="w-full px-3 py-1.5 text-left flex items-center gap-2 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
          >
            {fileCtxMenu.section === 'staged' ? (
              <Minus className="w-3.5 h-3.5 text-amber-500" />
            ) : (
              <Plus className="w-3.5 h-3.5 text-emerald-500" />
            )}
            <span>{fileCtxMenu.section === 'staged' ? 'Unstage Document' : 'Stage Document'}</span>
          </button>
          <button
            type="button"
            onClick={async () => {
              const p = fileCtxMenu.change.path
              setFileCtxMenu(null)
              try {
                await navigator.clipboard.writeText(p)
                notify(`Copied path "${p}"`, 'info')
              } catch {
                // ignore
              }
            }}
            className="w-full px-3 py-1.5 text-left flex items-center gap-2 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
          >
            <Copy className="w-3.5 h-3.5" />
            <span>Copy Relative Path</span>
          </button>
          <div className="my-1 border-t border-slate-100 dark:border-slate-800" />
          <button
            type="button"
            onClick={() => {
              const p = fileCtxMenu.change.path
              setFileCtxMenu(null)
              handleDiscard(p)
            }}
            className="w-full px-3 py-1.5 text-left flex items-center gap-2 text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/60 transition"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>Discard Changes…</span>
          </button>
        </div>
      )}

      {/* Toast Notifications */}
      <div className="fixed bottom-4 right-4 z-50 space-y-2 max-w-md">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`px-4 py-2.5 rounded-xl shadow-lg border text-xs font-medium flex items-center gap-2 ${
              t.kind === 'error'
                ? 'bg-rose-600 text-white border-rose-700'
                : t.kind === 'success'
                  ? 'bg-slate-900 dark:bg-indigo-600 text-white border-slate-800 dark:border-indigo-500'
                  : 'bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 border-slate-200 dark:border-slate-700'
            }`}
          >
            <span className="flex-1">{t.message}</span>
            <button onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))} className="opacity-70 hover:opacity-100">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
