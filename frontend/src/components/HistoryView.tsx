import React, { useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Copy,
  Files,
  GitBranch,
  GitCommitHorizontal,
  GitMerge,
  Loader2,
  Plus,
  Tag,
  User,
} from 'lucide-react'
import type { BranchInfo, CommitInfo } from '../types'
import { FileCategoryIcon, StatusPill } from './FileBadge'

interface HistoryViewProps {
  commits: CommitInfo[]
  branches: BranchInfo[]
  currentBranch: string
  headHash: string | null
  isDetached: boolean
  showAllBranches: boolean
  onToggleAllBranches: (all: boolean) => void
  filterFile: string | null
  onClearFilter: () => void
  selectedCommitHash?: string | null
  checkingOutTarget: string | null
  onCheckoutCommit: (commit: CommitInfo, preferredBranch?: string) => Promise<void>
  onCheckoutBranch: (branchName: string) => Promise<void>
  onCreateBranch: (name: string) => Promise<void>
  onSelectCommitFile: (filePath: string, baseRef: string, compareRef: string) => void
  onNotify?: (message: string, kind?: 'success' | 'error' | 'info') => void
}

const LANE_COLORS = [
  '#6366f1', // indigo-500
  '#10b981', // emerald-500
  '#f59e0b', // amber-500
  '#ec4899', // pink-500
  '#06b6d4', // cyan-500
  '#8b5cf6', // violet-500
  '#f97316', // orange-500
  '#14b8a6', // teal-500
]

const LANE_WIDTH = 18
const LEFT_PAD = 14
const NODE_Y = 26

interface GraphRowLayout {
  col: number
  color: string
  hasIncomingTop: boolean
  incomingCurves: { fromCol: number; color: string }[]
  passThroughLanes: { col: number; color: string }[]
  outgoingStraight: boolean
  outgoingCurves: { toCol: number; color: string }[]
}

interface ParsedRef {
  raw: string
  label: string
  kind: 'head' | 'local' | 'remote' | 'tag'
  isCurrentHead: boolean
}

function laneColor(col: number): string {
  return LANE_COLORS[col % LANE_COLORS.length]
}

function laneX(col: number): number {
  return LEFT_PAD + col * LANE_WIDTH
}

function parseRefs(refs: string[], remoteNames: Set<string>): ParsedRef[] {
  const out: ParsedRef[] = []
  for (const raw of refs) {
    const trimmed = raw.trim()
    if (!trimmed) continue
    if (trimmed.startsWith('HEAD -> ')) {
      const branch = trimmed.slice('HEAD -> '.length).trim()
      out.push({ raw: trimmed, label: branch, kind: 'local', isCurrentHead: true })
    } else if (trimmed === 'HEAD') {
      out.push({ raw: trimmed, label: 'HEAD', kind: 'head', isCurrentHead: true })
    } else if (trimmed.startsWith('tag: ')) {
      out.push({ raw: trimmed, label: trimmed.slice('tag: '.length).trim(), kind: 'tag', isCurrentHead: false })
    } else if (remoteNames.has(trimmed) || trimmed.includes('/')) {
      out.push({ raw: trimmed, label: trimmed, kind: 'remote', isCurrentHead: false })
    } else {
      out.push({ raw: trimmed, label: trimmed, kind: 'local', isCurrentHead: false })
    }
  }
  return out
}

function computeCommitGraph(commits: CommitInfo[]): { rows: GraphRowLayout[]; maxLanes: number } {
  const lanes: (string | null)[] = []
  const rows: GraphRowLayout[] = []
  let maxLanes = 1

  const allocFreeLane = (): number => {
    const freeIdx = lanes.indexOf(null)
    if (freeIdx !== -1) return freeIdx
    lanes.push(null)
    return lanes.length - 1
  }

  for (const commit of commits) {
    const matchingCols: number[] = []
    for (let i = 0; i < lanes.length; i++) {
      if (lanes[i] === commit.hash) matchingCols.push(i)
    }

    let col: number
    let hasIncomingTop = false
    const incomingCurves: { fromCol: number; color: string }[] = []

    if (matchingCols.length > 0) {
      col = matchingCols[0]
      hasIncomingTop = true
      for (let k = 1; k < matchingCols.length; k++) {
        const extraCol = matchingCols[k]
        incomingCurves.push({ fromCol: extraCol, color: laneColor(extraCol) })
        lanes[extraCol] = null
      }
    } else {
      col = allocFreeLane()
      lanes[col] = commit.hash
    }

    // Active lanes passing straight behind this row (excluding current commit's lane)
    const passThroughLanes: { col: number; color: string }[] = []
    for (let i = 0; i < lanes.length; i++) {
      if (i !== col && lanes[i] !== null) {
        passThroughLanes.push({ col: i, color: laneColor(i) })
      }
    }

    let outgoingStraight = false
    const outgoingCurves: { toCol: number; color: string }[] = []

    if (commit.parents.length === 0) {
      lanes[col] = null
    } else {
      const p0 = commit.parents[0]
      const existingP0 = lanes.findIndex((h, idx) => idx !== col && h === p0)
      if (existingP0 !== -1) {
        outgoingCurves.push({ toCol: existingP0, color: laneColor(col) })
        lanes[col] = null
      } else {
        lanes[col] = p0
        outgoingStraight = true
      }

      // Secondary parents (merge commits)
      for (let pi = 1; pi < commit.parents.length; pi++) {
        const parentHash = commit.parents[pi]
        const existingIdx = lanes.indexOf(parentHash)
        if (existingIdx !== -1) {
          outgoingCurves.push({ toCol: existingIdx, color: laneColor(existingIdx) })
        } else {
          const newCol = allocFreeLane()
          lanes[newCol] = parentHash
          outgoingCurves.push({ toCol: newCol, color: laneColor(newCol) })
        }
      }
    }

    // Trim trailing empty slots
    while (lanes.length > 0 && lanes[lanes.length - 1] === null) {
      lanes.pop()
    }

    const rowMax = Math.max(
      col + 1,
      lanes.length,
      ...incomingCurves.map((c) => c.fromCol + 1),
      ...outgoingCurves.map((c) => c.toCol + 1),
      ...passThroughLanes.map((l) => l.col + 1)
    )
    if (rowMax > maxLanes) maxLanes = rowMax

    rows.push({
      col,
      color: laneColor(col),
      hasIncomingTop,
      incomingCurves,
      passThroughLanes,
      outgoingStraight,
      outgoingCurves,
    })
  }

  return { rows, maxLanes }
}

export function HistoryView({
  commits,
  branches,
  currentBranch,
  headHash,
  isDetached,
  showAllBranches,
  onToggleAllBranches,
  filterFile,
  onClearFilter,
  selectedCommitHash,
  checkingOutTarget,
  onCheckoutCommit,
  onCheckoutBranch,
  onCreateBranch,
  onSelectCommitFile,
  onNotify,
}: HistoryViewProps) {
  const [expandedHashes, setExpandedHashes] = useState<Record<string, boolean>>({})
  const [newBranchInput, setNewBranchInput] = useState('')
  const [showNewBranch, setShowNewBranch] = useState(false)
  const [creatingBranch, setCreatingBranch] = useState(false)
  const [ctxMenu, setCtxMenu] = useState<{
    x: number
    y: number
    commit: CommitInfo
    localBranch?: string
    isHead: boolean
  } | null>(null)

  useEffect(() => {
    if (!ctxMenu) return
    const close = () => setCtxMenu(null)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setCtxMenu(null)
    }
    window.addEventListener('mousedown', close)
    window.addEventListener('scroll', close, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('mousedown', close)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('keydown', onKey)
    }
  }, [ctxMenu])

  const localBranches = useMemo(() => branches.filter((b) => !b.is_remote), [branches])
  const remoteBranchNames = useMemo(
    () => new Set(branches.filter((b) => b.is_remote).map((b) => b.name)),
    [branches]
  )

  const { rows: graphRows, maxLanes } = useMemo(() => computeCommitGraph(commits), [commits])
  const graphWidth = Math.max(46, LEFT_PAD * 2 + Math.max(0, maxLanes - 1) * LANE_WIDTH + 8)

  const toggleExpand = (hash: string) => {
    setExpandedHashes((prev) => ({ ...prev, [hash]: !prev[hash] }))
  }

  const handleCreateBranchSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newBranchInput.trim()) return
    setCreatingBranch(true)
    try {
      await onCreateBranch(newBranchInput.trim())
      setNewBranchInput('')
      setShowNewBranch(false)
    } finally {
      setCreatingBranch(false)
    }
  }

  return (
    <div className="h-full flex flex-col bg-slate-50/50 dark:bg-slate-950 overflow-hidden">
      {/* Top Header + Branch Tree Strip */}
      <div className="shrink-0 bg-white dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 px-6 py-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-2">
              <GitBranch className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
              Commit &amp; Branch Tree
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
              <strong>Double-click</strong> any commit to check it out • <strong>Click</strong> a commit to inspect changed documents.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {filterFile && (
              <button
                onClick={onClearFilter}
                className="text-xs font-medium px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800 hover:bg-indigo-100 dark:hover:bg-indigo-900/60 transition"
              >
                File: {filterFile} ×
              </button>
            )}

            <div className="inline-flex rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 p-0.5 text-xs">
              <button
                onClick={() => onToggleAllBranches(true)}
                className={`px-2.5 py-1 rounded-md font-medium transition ${
                  showAllBranches
                    ? 'bg-white dark:bg-slate-700 text-indigo-700 dark:text-indigo-300 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
              >
                All Branches
              </button>
              <button
                onClick={() => onToggleAllBranches(false)}
                className={`px-2.5 py-1 rounded-md font-medium transition ${
                  !showAllBranches
                    ? 'bg-white dark:bg-slate-700 text-indigo-700 dark:text-indigo-300 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
              >
                Current Only
              </button>
            </div>
          </div>
        </div>

        {/* Branches Bar */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 mr-1">
            Branches:
          </span>
          {localBranches.map((b) => {
            const isBusy = checkingOutTarget === b.name
            return (
              <button
                key={b.name}
                onClick={() => !b.current && onCheckoutBranch(b.name)}
                disabled={checkingOutTarget !== null}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border transition ${
                  b.current && !isDetached
                    ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
                    : 'bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 border-slate-200 dark:border-slate-700 hover:border-indigo-300 dark:hover:border-indigo-600 hover:text-indigo-700 dark:hover:text-indigo-300'
                }`}
                title={b.current && !isDetached ? `Current branch (${b.name})` : `Switch to branch "${b.name}"`}
              >
                {isBusy ? (
                  <Loader2 className="w-3 h-3 animate-spin" />
                ) : b.current && !isDetached ? (
                  <Check className="w-3 h-3" />
                ) : (
                  <GitBranch className="w-3 h-3 opacity-70" />
                )}
                <span>{b.name}</span>
              </button>
            )
          })}

          {showNewBranch ? (
            <form onSubmit={handleCreateBranchSubmit} className="inline-flex items-center gap-1 ml-1">
              <input
                type="text"
                autoFocus
                value={newBranchInput}
                onChange={(e) => setNewBranchInput(e.target.value)}
                placeholder="new-branch-name"
                className="text-xs px-2.5 py-1 rounded-lg border border-indigo-300 dark:border-indigo-600 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 w-40"
              />
              <button
                type="submit"
                disabled={creatingBranch || !newBranchInput.trim()}
                className="px-2.5 py-1 rounded-lg bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 disabled:opacity-50"
              >
                {creatingBranch ? '…' : 'Create'}
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowNewBranch(false)
                  setNewBranchInput('')
                }}
                className="px-2 py-1 rounded-lg text-xs text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
              >
                Cancel
              </button>
            </form>
          ) : (
            <button
              onClick={() => setShowNewBranch(true)}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-[11px] font-medium border border-dashed border-slate-300 dark:border-slate-700 text-slate-500 dark:text-slate-400 hover:border-indigo-400 hover:text-indigo-600 dark:hover:text-indigo-400 transition"
              title="Create a new branch at current HEAD"
            >
              <Plus className="w-3 h-3" />
              New Branch
            </button>
          )}
        </div>

        {/* Detached HEAD Banner */}
        {isDetached && (
          <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-xs text-amber-900 dark:text-amber-200">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0" />
              <span>
                <strong>Detached HEAD</strong> at{' '}
                <code className="font-mono font-semibold bg-amber-100 dark:bg-amber-900/70 px-1.5 py-0.5 rounded">
                  {currentBranch}
                </code>
                {' — '}inspecting this historical commit. Double-click a branch tip or click a branch above to return.
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              {localBranches[0] && (
                <button
                  onClick={() => onCheckoutBranch(localBranches[0].name)}
                  disabled={checkingOutTarget !== null}
                  className="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-700 text-white font-semibold text-[11px] transition disabled:opacity-50"
                >
                  Return to {localBranches[0].name}
                </button>
              )}
              <button
                onClick={() => setShowNewBranch(true)}
                className="px-2.5 py-1 rounded-lg bg-white dark:bg-slate-800 border border-amber-300 dark:border-amber-700 text-amber-800 dark:text-amber-200 font-semibold text-[11px] hover:bg-amber-100 dark:hover:bg-amber-900/50 transition"
              >
                Create Branch Here
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Scrollable Commit & Branch Graph */}
      <div className="flex-1 overflow-auto p-5">
        <div className="max-w-5xl mx-auto">
          {commits.length === 0 ? (
            <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 p-10 text-center text-sm text-slate-400">
              No commits yet. Stage your documents and record your first snapshot.
            </div>
          ) : (
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
              {/* Column Header */}
              <div className="flex items-center bg-slate-50 dark:bg-slate-950/70 border-b border-slate-200 dark:border-slate-800 text-[11px] font-semibold uppercase tracking-wide text-slate-400 select-none">
                <div style={{ width: graphWidth }} className="shrink-0 px-3 py-2 text-center">
                  Tree
                </div>
                <div className="flex-1 px-3 py-2">Commit &amp; Branches</div>
                <div className="hidden md:block w-36 px-3 py-2">Author</div>
                <div className="hidden sm:block w-36 px-3 py-2 text-right">Date</div>
                <div className="w-24 px-3 py-2 text-right">Action</div>
              </div>

              <div className="divide-y divide-slate-100 dark:divide-slate-800/80">
                {commits.map((commit, idx) => {
                  const g = graphRows[idx]
                  const isHead = Boolean(commit.is_head || (headHash && commit.hash === headHash))
                  const isMerge = commit.parents.length > 1
                  const parsedRefs = parseRefs(commit.refs, remoteBranchNames)
                  const localBranchAtCommit = parsedRefs.find((r) => r.kind === 'local')?.label
                  const isExpanded = Boolean(expandedHashes[commit.hash] ?? (selectedCommitHash === commit.hash))
                  const isCheckingOut =
                    checkingOutTarget === commit.hash ||
                    (localBranchAtCommit !== undefined && checkingOutTarget === localBranchAtCommit)
                  const nodeX = laneX(g.col)

                  return (
                    <div
                      key={commit.hash}
                      onClick={() => toggleExpand(commit.hash)}
                      onDoubleClick={() => onCheckoutCommit(commit, localBranchAtCommit)}
                      onContextMenu={(e) => {
                        e.preventDefault()
                        e.stopPropagation()
                        setCtxMenu({
                          x: Math.min(e.clientX, window.innerWidth - 220),
                          y: Math.min(e.clientY, window.innerHeight - 160),
                          commit,
                          localBranch: localBranchAtCommit,
                          isHead,
                        })
                      }}
                      className={`group flex items-stretch select-none cursor-pointer transition ${
                        isHead
                          ? 'bg-indigo-50/70 dark:bg-indigo-950/30'
                          : selectedCommitHash === commit.hash
                            ? 'bg-slate-50 dark:bg-slate-800/50'
                            : 'hover:bg-slate-50/90 dark:hover:bg-slate-800/40'
                      }`}
                      title={
                        isHead
                          ? `Current HEAD (${commit.short_hash}) — click to inspect files`
                          : `Double-click to checkout ${localBranchAtCommit ? `branch "${localBranchAtCommit}"` : `commit ${commit.short_hash}`}`
                      }
                    >
                      {/* SVG Graph Lane Column */}
                      <div style={{ width: graphWidth }} className="shrink-0 relative">
                        <svg className="block w-full h-full overflow-visible">
                          {/* Pass-through vertical lines for other active branches */}
                          {g.passThroughLanes.map((lane) => {
                            const x = laneX(lane.col)
                            return (
                              <line
                                key={`pt-${lane.col}`}
                                x1={x}
                                y1={0}
                                x2={x}
                                y2="100%"
                                stroke={lane.color}
                                strokeWidth={2.2}
                                strokeOpacity={0.85}
                              />
                            )
                          })}

                          {/* Incoming straight segment from above */}
                          {g.hasIncomingTop && (
                            <line
                              x1={nodeX}
                              y1={0}
                              x2={nodeX}
                              y2={NODE_Y}
                              stroke={g.color}
                              strokeWidth={2.2}
                            />
                          )}

                          {/* Incoming convergence curves from sibling lanes */}
                          {g.incomingCurves.map((cv) => {
                            const fx = laneX(cv.fromCol)
                            return (
                              <path
                                key={`in-${cv.fromCol}`}
                                d={`M ${fx} 0 C ${fx} ${NODE_Y * 0.55}, ${nodeX} ${NODE_Y * 0.45}, ${nodeX} ${NODE_Y}`}
                                fill="none"
                                stroke={cv.color}
                                strokeWidth={2.2}
                              />
                            )
                          })}

                          {/* Outgoing straight segment to bottom */}
                          {g.outgoingStraight && (
                            <line
                              x1={nodeX}
                              y1={NODE_Y}
                              x2={nodeX}
                              y2="100%"
                              stroke={g.color}
                              strokeWidth={2.2}
                            />
                          )}

                          {/* Outgoing branch/merge curves + vertical extension when row expands */}
                          {g.outgoingCurves.map((cv, ci) => {
                            const tx = laneX(cv.toCol)
                            const curveEndY = NODE_Y + 22
                            return (
                              <g key={`out-${cv.toCol}-${ci}`}>
                                <path
                                  d={`M ${nodeX} ${NODE_Y} C ${nodeX} ${NODE_Y + 12}, ${tx} ${NODE_Y + 10}, ${tx} ${curveEndY}`}
                                  fill="none"
                                  stroke={cv.color}
                                  strokeWidth={2.2}
                                />
                                <line
                                  x1={tx}
                                  y1={curveEndY}
                                  x2={tx}
                                  y2="100%"
                                  stroke={cv.color}
                                  strokeWidth={2.2}
                                />
                              </g>
                            )
                          })}

                          {/* HEAD halo ring */}
                          {isHead && (
                            <circle
                              cx={nodeX}
                              cy={NODE_Y}
                              r={9}
                              fill={g.color}
                              fillOpacity={0.18}
                              stroke={g.color}
                              strokeWidth={1.5}
                            />
                          )}

                          {/* Commit Node */}
                          <circle
                            cx={nodeX}
                            cy={NODE_Y}
                            r={isHead ? 5.2 : isMerge ? 5 : 4.2}
                            fill={isMerge ? '#ffffff' : g.color}
                            stroke={isHead ? '#ffffff' : g.color}
                            strokeWidth={isHead ? 2 : 2.2}
                          />
                          {isHead && (
                            <circle cx={nodeX} cy={NODE_Y} r={3.6} fill={g.color} />
                          )}
                        </svg>
                      </div>

                      {/* Commit Details + Expandable Files */}
                      <div className="flex-1 min-w-0 py-3 pr-3">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="text-slate-400 shrink-0">
                            {isExpanded ? (
                              <ChevronDown className="w-3.5 h-3.5" />
                            ) : (
                              <ChevronRight className="w-3.5 h-3.5" />
                            )}
                          </span>

                          {/* Ref / Branch / Tag Badges */}
                          <div className="flex flex-wrap items-center gap-1.5 min-w-0 flex-1">
                            {isHead && isDetached && (
                              <span className="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-500 text-white shadow-sm">
                                ● HEAD
                              </span>
                            )}
                            {parsedRefs.map((ref) => {
                              if (ref.kind === 'head') return null
                              if (ref.kind === 'local') {
                                return (
                                  <button
                                    key={ref.raw}
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation()
                                      if (!(ref.isCurrentHead && !isDetached)) {
                                        onCheckoutBranch(ref.label)
                                      }
                                    }}
                                    onDoubleClick={(e) => e.stopPropagation()}
                                    className={`inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full border transition ${
                                      ref.isCurrentHead && !isDetached
                                        ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
                                        : 'bg-emerald-50 dark:bg-emerald-950/70 text-emerald-700 dark:text-emerald-300 border-emerald-300 dark:border-emerald-700 hover:bg-emerald-100 dark:hover:bg-emerald-900/70'
                                    }`}
                                    title={
                                      ref.isCurrentHead && !isDetached
                                        ? `Active branch (${ref.label})`
                                        : `Click to checkout branch "${ref.label}"`
                                    }
                                  >
                                    <GitBranch className="w-2.5 h-2.5" />
                                    {ref.isCurrentHead && !isDetached ? `HEAD → ${ref.label}` : ref.label}
                                  </button>
                                )
                              }
                              if (ref.kind === 'tag') {
                                return (
                                  <span
                                    key={ref.raw}
                                    className="inline-flex items-center gap-1 text-[10px] font-semibold px-2 py-0.5 rounded-full bg-amber-50 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-800"
                                  >
                                    <Tag className="w-2.5 h-2.5" />
                                    {ref.label}
                                  </span>
                                )
                              }
                              return (
                                <span
                                  key={ref.raw}
                                  className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-sky-50 dark:bg-sky-950/60 text-sky-700 dark:text-sky-300 border border-sky-200 dark:border-sky-800"
                                >
                                  {ref.label}
                                </span>
                              )
                            })}

                            {isMerge && (
                              <span
                                className="inline-flex items-center gap-0.5 text-[10px] font-medium text-violet-600 dark:text-violet-400"
                                title="Merge commit"
                              >
                                <GitMerge className="w-3 h-3" />
                              </span>
                            )}

                            <span
                              className={`text-xs truncate ${
                                isHead
                                  ? 'font-bold text-slate-900 dark:text-white'
                                  : 'font-semibold text-slate-800 dark:text-slate-100'
                              }`}
                            >
                              {commit.message}
                            </span>

                            <code className="text-[10px] font-mono text-indigo-700 dark:text-indigo-300 bg-indigo-50 dark:bg-indigo-950/60 px-1.5 py-0.5 rounded shrink-0">
                              {commit.short_hash}
                            </code>

                            {commit.files.length > 0 && (
                              <span className="text-[10px] text-slate-400 shrink-0">
                                ({commit.files.length} doc{commit.files.length === 1 ? '' : 's'})
                              </span>
                            )}
                          </div>

                          {/* Author */}
                          <div className="hidden md:flex items-center gap-1 w-32 text-[11px] text-slate-500 dark:text-slate-400 truncate shrink-0">
                            <User className="w-3 h-3 shrink-0 opacity-60" />
                            <span className="truncate">{commit.author}</span>
                          </div>

                          {/* Date */}
                          <div className="hidden sm:flex items-center justify-end gap-1 w-32 text-[11px] text-slate-400 shrink-0">
                            <Clock className="w-3 h-3 shrink-0 opacity-60" />
                            <span>{new Date(commit.date).toLocaleDateString()}</span>
                          </div>

                          {/* Quick Checkout / Active Badge */}
                          <div className="w-20 flex justify-end shrink-0">
                            {isHead ? (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-bold bg-indigo-100 dark:bg-indigo-900/70 text-indigo-700 dark:text-indigo-200">
                                <Check className="w-3 h-3" />
                                Active
                              </span>
                            ) : (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  onCheckoutCommit(commit, localBranchAtCommit)
                                }}
                                onDoubleClick={(e) => e.stopPropagation()}
                                disabled={checkingOutTarget !== null}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-semibold border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:border-indigo-300 dark:hover:border-indigo-600 hover:text-indigo-700 dark:hover:text-indigo-300 hover:bg-indigo-50 dark:hover:bg-indigo-950/60 disabled:opacity-50 transition"
                                title={`Checkout ${localBranchAtCommit ?? commit.short_hash}`}
                              >
                                {isCheckingOut ? (
                                  <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                ) : (
                                  <GitCommitHorizontal className="w-2.5 h-2.5" />
                                )}
                                Checkout
                              </button>
                            )}
                          </div>
                        </div>

                        {/* Expanded Changed Documents List */}
                        {isExpanded && (
                          <div
                            className="mt-2.5 ml-5 pt-2.5 border-t border-slate-100 dark:border-slate-800 space-y-2"
                            onClick={(e) => e.stopPropagation()}
                            onDoubleClick={(e) => e.stopPropagation()}
                          >
                            <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400">
                              <span>
                                Commit: <code className="font-mono text-slate-700 dark:text-slate-300">{commit.hash.slice(0, 12)}</code>
                              </span>
                              <span>• {new Date(commit.date).toLocaleString()}</span>
                              {commit.parents.length > 0 && (
                                <span>
                                  • Parent{commit.parents.length > 1 ? 's' : ''}:{' '}
                                  <code className="font-mono">
                                    {commit.parents.map((p) => p.slice(0, 7)).join(', ')}
                                  </code>
                                </span>
                              )}
                            </div>
                            {commit.files.length === 0 ? (
                              <p className="text-xs text-slate-400 italic">No tracked document changes in this commit.</p>
                            ) : (
                              <div className="flex flex-wrap gap-1.5">
                                {commit.files.map((f) => (
                                  <button
                                    key={f.path}
                                    type="button"
                                    onClick={() =>
                                      onSelectCommitFile(f.path, commit.parent ?? 'EMPTY', commit.hash)
                                    }
                                    className="group/file inline-flex items-center gap-2 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-800/60 hover:bg-indigo-50 dark:hover:bg-indigo-950/50 hover:border-indigo-200 dark:hover:border-indigo-700 text-xs text-slate-700 dark:text-slate-200 hover:text-indigo-800 dark:hover:text-indigo-300 transition"
                                  >
                                    <FileCategoryIcon category={f.category} className="w-3.5 h-3.5" />
                                    <span className="font-medium">{f.path}</span>
                                    <StatusPill status={f.status} />
                                    <ArrowRight className="w-3 h-3 opacity-0 group-hover/file:opacity-100 transition" />
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Custom Desktop Right-Click Context Menu for Commits */}
      {ctxMenu && (
        <div
          style={{ left: ctxMenu.x, top: ctxMenu.y }}
          onMouseDown={(e) => e.stopPropagation()}
          className="fixed z-50 w-52 bg-white dark:bg-slate-900 rounded-xl shadow-2xl border border-slate-200 dark:border-slate-700 py-1.5 text-xs select-none"
        >
          <div className="px-3 py-1 border-b border-slate-100 dark:border-slate-800 mb-1">
            <p className="font-mono text-[10px] font-bold text-indigo-600 dark:text-indigo-400">
              {ctxMenu.commit.short_hash}
              {ctxMenu.localBranch ? ` • ${ctxMenu.localBranch}` : ''}
            </p>
            <p className="text-[11px] text-slate-600 dark:text-slate-300 truncate">
              {ctxMenu.commit.message}
            </p>
          </div>
          <button
            type="button"
            disabled={ctxMenu.isHead && !isDetached}
            onClick={() => {
              const { commit, localBranch } = ctxMenu
              setCtxMenu(null)
              onCheckoutCommit(commit, localBranch)
            }}
            className="w-full px-3 py-1.5 text-left flex items-center gap-2 text-slate-700 dark:text-slate-200 hover:bg-indigo-50 dark:hover:bg-indigo-950/60 hover:text-indigo-700 dark:hover:text-indigo-300 disabled:opacity-45 transition"
          >
            <GitCommitHorizontal className="w-3.5 h-3.5" />
            <span>
              {ctxMenu.localBranch
                ? `Checkout "${ctxMenu.localBranch}"`
                : `Checkout ${ctxMenu.commit.short_hash}`}
            </span>
          </button>
          <button
            type="button"
            onClick={() => {
              const h = ctxMenu.commit.hash
              setCtxMenu(null)
              toggleExpand(h)
            }}
            className="w-full px-3 py-1.5 text-left flex items-center gap-2 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
          >
            <Files className="w-3.5 h-3.5" />
            <span>
              {expandedHashes[ctxMenu.commit.hash] ? 'Hide Changed Documents' : 'Inspect Changed Documents'}
            </span>
          </button>
          <button
            type="button"
            onClick={async () => {
              const shortHash = ctxMenu.commit.short_hash
              const fullHash = ctxMenu.commit.hash
              setCtxMenu(null)
              try {
                await navigator.clipboard.writeText(fullHash)
                onNotify?.(`Copied commit hash ${shortHash}`, 'info')
              } catch {
                // ignore clipboard failure
              }
            }}
            className="w-full px-3 py-1.5 text-left flex items-center gap-2 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
          >
            <Copy className="w-3.5 h-3.5" />
            <span>Copy Commit Hash</span>
          </button>
        </div>
      )}
    </div>
  )
}
