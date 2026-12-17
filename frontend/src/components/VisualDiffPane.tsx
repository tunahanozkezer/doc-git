import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  CheckCircle2,
  Eye,
  EyeOff,
  Info,
  Link2,
  Loader2,
  Maximize2,
  Move,
  SlidersHorizontal,
  Unlink2,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import type { VisualDiffPayload, VisualPageDiff } from '../types'

interface VisualDiffPaneProps {
  visual: VisualDiffPayload | null
  loading: boolean
  error: string | null
  viewMode: 'side-by-side' | 'inline'
  onlyChanges: boolean
  baseLabel: string
  compareLabel: string
}

const ZOOM_PRESETS = [
  { label: 'Fit', value: 100 },
  { label: '150%', value: 150 },
  { label: '200%', value: 200 },
  { label: '300%', value: 300 },
]

const clampZoom = (next: number) => Math.max(50, Math.min(350, Math.round(next)))

/** Attach a non-passive native wheel listener so Ctrl+Scroll zooms ONLY this container, never the browser page. */
function useNonPassiveCtrlWheel(
  ref: React.RefObject<HTMLElement | null>,
  onZoomDelta: (delta: number) => void
) {
  const cbRef = useRef(onZoomDelta)
  cbRef.current = onZoomDelta

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const handler = (e: WheelEvent) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault()
        e.stopPropagation()
        cbRef.current(e.deltaY < 0 ? 20 : -20)
      }
    }
    el.addEventListener('wheel', handler, { passive: false })
    return () => el.removeEventListener('wheel', handler)
  }, [ref])
}

export function VisualDiffPane({
  visual,
  loading,
  error,
  viewMode,
  onlyChanges,
  baseLabel,
  compareLabel,
}: VisualDiffPaneProps) {
  const [showHighlights, setShowHighlights] = useState(true)
  const [useSlider, setUseSlider] = useState(false)
  const [syncZoom, setSyncZoom] = useState(true)
  const [baseZoom, setBaseZoom] = useState(100)
  const [compareZoom, setCompareZoom] = useState(100)
  const [activeSide, setActiveSide] = useState<'base' | 'compare'>('compare')
  const [activePage, setActivePage] = useState<number | 'all'>('all')

  const applyZoom = useCallback(
    (side: 'base' | 'compare' | 'both', updater: (prev: number) => number) => {
      if (side === 'both' || syncZoom) {
        setBaseZoom((z) => clampZoom(updater(z)))
        setCompareZoom((z) => clampZoom(updater(z)))
      } else if (side === 'base') {
        setBaseZoom((z) => clampZoom(updater(z)))
      } else {
        setCompareZoom((z) => clampZoom(updater(z)))
      }
    },
    [syncZoom]
  )

  const handleToggleSyncZoom = () => {
    setSyncZoom((prev) => {
      const next = !prev
      if (next) {
        // When re-enabling Sync Zoom, align both sides to the active pane's zoom
        const target = activeSide === 'base' ? baseZoom : compareZoom
        setBaseZoom(target)
        setCompareZoom(target)
      }
      return next
    })
  }

  const displayedZoom = syncZoom ? compareZoom : activeSide === 'base' ? baseZoom : compareZoom

  if (loading && !visual) {
    return (
      <div className="flex flex-col items-center justify-center h-80 text-slate-500 dark:text-slate-400 gap-3 p-6 text-center">
        <Loader2 className="w-7 h-7 animate-spin text-indigo-600 dark:text-indigo-400" />
        <div>
          <p className="text-sm font-semibold text-slate-700 dark:text-slate-200">
            Rendering full-fidelity pages (preserving tables, pictures & layout)…
          </p>
          <p className="text-xs text-slate-400 mt-1">
            First render converts via LibreOffice / Office to PDF and caches the result for instant reloads.
          </p>
        </div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="m-6 p-4 rounded-xl bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800 text-rose-800 dark:text-rose-200 text-sm">
        <p className="font-semibold">Visual rendering error</p>
        <p className="text-xs mt-1">{error}</p>
      </div>
    )
  }

  if (!visual || !visual.available) {
    return (
      <div className="m-6 p-5 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-amber-900 dark:text-amber-200 space-y-2 max-w-2xl">
        <div className="flex items-center gap-2 font-semibold text-sm">
          <Info className="w-4 h-4 shrink-0" />
          <span>Full-Fidelity Page Rendering Unavailable</span>
        </div>
        <p className="text-xs leading-relaxed text-amber-800 dark:text-amber-300/90">
          {visual?.reason ||
            'Install LibreOffice (soffice) to render exact PDF pages for this format. You can still use Formatted HTML, Sheet Grid, or Text Diff modes above.'}
        </p>
      </div>
    )
  }

  const visiblePages = visual.pages.filter((p) => {
    if (onlyChanges && !p.has_changes) return false
    if (activePage !== 'all' && p.page !== activePage) return false
    return true
  })

  return (
    <div className="bg-slate-100/80 dark:bg-slate-950 min-h-full">
      {/* Sticky Visual Controls Sub-bar */}
      <div className="sticky top-0 z-10 bg-white/95 dark:bg-slate-900/95 backdrop-blur border-b border-slate-200 dark:border-slate-800 px-5 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="px-2 py-0.5 rounded-full bg-indigo-50 dark:bg-indigo-950/70 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800 font-semibold">
            Engine: {visual.engine}
          </span>
          {loading && (
            <span className="inline-flex items-center gap-1 text-indigo-600 dark:text-indigo-400 font-medium">
              <Loader2 className="w-3 h-3 animate-spin" />
              Updating…
            </span>
          )}
          <span className="text-slate-500 dark:text-slate-400">
            {visual.total_pages} page(s) •{' '}
            {visual.changed_pages === 0 ? (
              <span className="text-emerald-700 dark:text-emerald-400 font-medium">Visually identical</span>
            ) : (
              <span className="text-amber-700 dark:text-amber-400 font-semibold">
                {visual.changed_pages} changed page(s)
              </span>
            )}
          </span>

          {visual.pages.length > 1 && (
            <div className="flex items-center gap-1 ml-1">
              <button
                onClick={() => setActivePage('all')}
                className={`px-2 py-0.5 rounded-md border text-[11px] font-medium transition ${
                  activePage === 'all'
                    ? 'bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 border-slate-900 dark:border-slate-100'
                    : 'bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-700'
                }`}
              >
                All Pages
              </button>
              {visual.pages.map((p) => (
                <button
                  key={p.page}
                  onClick={() => setActivePage(p.page)}
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[11px] font-medium transition ${
                    activePage === p.page
                      ? 'bg-indigo-600 text-white border-indigo-600'
                      : 'bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-700'
                  }`}
                >
                  {p.has_changes && (
                    <span
                      className={`w-1.5 h-1.5 rounded-full ${
                        activePage === p.page ? 'bg-amber-300' : 'bg-amber-500'
                      }`}
                    />
                  )}
                  P{p.page}
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {viewMode === 'side-by-side' && (
            <>
              <button
                onClick={() => setShowHighlights((v) => !v)}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs font-medium transition ${
                  showHighlights
                    ? 'bg-amber-50 dark:bg-amber-950/60 border-amber-200 dark:border-amber-800 text-amber-800 dark:text-amber-300'
                    : 'bg-white dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700'
                }`}
                title="Toggle red/green diff highlight boxes over changed tables, text, and pictures"
              >
                {showHighlights ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
                Diff Boxes
              </button>

              {/* Optional Sync Zoom Toggle */}
              <button
                onClick={handleToggleSyncZoom}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs font-medium transition ${
                  syncZoom
                    ? 'bg-indigo-50 dark:bg-indigo-950/70 border-indigo-200 dark:border-indigo-700 text-indigo-700 dark:text-indigo-300'
                    : 'bg-white dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700'
                }`}
                title={
                  syncZoom
                    ? 'Sync Zoom ON: zooming one file also zooms & pans the other file'
                    : 'Sync Zoom OFF: Base and Compare zoom independently'
                }
              >
                {syncZoom ? <Link2 className="w-3.5 h-3.5" /> : <Unlink2 className="w-3.5 h-3.5" />}
                {syncZoom ? 'Sync Zoom' : 'Independent Zoom'}
              </button>
            </>
          )}

          {viewMode === 'inline' && (
            <button
              onClick={() => setUseSlider((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs font-medium transition ${
                useSlider
                  ? 'bg-indigo-50 dark:bg-indigo-950/70 border-indigo-200 dark:border-indigo-700 text-indigo-700 dark:text-indigo-300'
                  : 'bg-white dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700'
              }`}
              title="Switch between In-Line Redline Overlay and Interactive Before/After Wipe Slider"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" />
              {useSlider ? 'Wipe Slider' : 'Redline Overlay'}
            </button>
          )}

          {/* Quick Zoom Presets */}
          <div className="hidden sm:inline-flex items-center rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-slate-800 p-0.5">
            {ZOOM_PRESETS.map((preset) => (
              <button
                key={preset.label}
                onClick={() => applyZoom(syncZoom ? 'both' : activeSide, () => preset.value)}
                className={`px-2 py-0.5 rounded text-[11px] font-medium transition ${
                  displayedZoom === preset.value
                    ? 'bg-white dark:bg-slate-700 text-indigo-700 dark:text-indigo-300 shadow-sm'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                }`}
              >
                {preset.label}
              </button>
            ))}
          </div>

          {/* Step Zoom -/+ */}
          <div className="inline-flex items-center rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 overflow-hidden">
            <button
              onClick={() => applyZoom(syncZoom ? 'both' : activeSide, (z) => z - 25)}
              className="p-1.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
              title="Zoom out (or Ctrl + Scroll over file)"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <span className="px-2 text-[11px] font-mono text-slate-700 dark:text-slate-200 border-x border-slate-200 dark:border-slate-700 min-w-[44px] text-center">
              {displayedZoom}%
            </span>
            <button
              onClick={() => applyZoom(syncZoom ? 'both' : activeSide, (z) => z + 25)}
              className="p-1.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
              title="Zoom in (or Ctrl + Scroll over file)"
            >
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
            {(baseZoom !== 100 || compareZoom !== 100) && (
              <button
                onClick={() => applyZoom('both', () => 100)}
                className="p-1.5 border-l border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-500 dark:text-slate-400"
                title="Reset zoom to Fit"
              >
                <Maximize2 className="w-3 h-3" />
              </button>
            )}
          </div>

          {(baseZoom > 100 || compareZoom > 100) && (
            <span className="hidden xl:inline-flex items-center gap-1 text-[11px] text-slate-400">
              <Move className="w-3 h-3" />
              Drag to pan • Ctrl+Scroll over file
            </span>
          )}
        </div>
      </div>

      <div className="p-5 space-y-6">
        {visiblePages.length === 0 ? (
          <div className="bg-white dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 p-10 text-center text-sm text-slate-400">
            No changed pages to display. Turn off "Only Changes" to view identical pages.
          </div>
        ) : (
          visiblePages.map((pg) => (
            <VisualPageCard
              key={pg.page}
              page={pg}
              viewMode={viewMode}
              showHighlights={showHighlights}
              useSlider={useSlider}
              syncZoom={syncZoom}
              baseZoom={baseZoom}
              compareZoom={compareZoom}
              activeSide={activeSide}
              onSelectSide={setActiveSide}
              onZoomDelta={(side, delta) => applyZoom(side, (z) => z + delta)}
              onResetSide={(side) => applyZoom(side, () => 100)}
              baseLabel={baseLabel}
              compareLabel={compareLabel}
            />
          ))
        )}
      </div>
    </div>
  )
}

function VisualPageCard({
  page,
  viewMode,
  showHighlights,
  useSlider,
  syncZoom,
  baseZoom,
  compareZoom,
  activeSide,
  onSelectSide,
  onZoomDelta,
  onResetSide,
  baseLabel,
  compareLabel,
}: {
  page: VisualPageDiff
  viewMode: 'side-by-side' | 'inline'
  showHighlights: boolean
  useSlider: boolean
  syncZoom: boolean
  baseZoom: number
  compareZoom: number
  activeSide: 'base' | 'compare'
  onSelectSide: (side: 'base' | 'compare') => void
  onZoomDelta: (side: 'base' | 'compare' | 'both', delta: number) => void
  onResetSide: (side: 'base' | 'compare' | 'both') => void
  baseLabel: string
  compareLabel: string
}) {
  const [sliderPct, setSliderPct] = useState(50)
  const leftPaneRef = useRef<HTMLDivElement | null>(null)
  const rightPaneRef = useRef<HTMLDivElement | null>(null)
  const singlePaneRef = useRef<HTMLDivElement | null>(null)
  const sliderPaneRef = useRef<HTMLDivElement | null>(null)
  const syncingRef = useRef(false)

  // Non-passive native Ctrl+Scroll listeners directly on each file pane!
  useNonPassiveCtrlWheel(leftPaneRef, (delta) => {
    onSelectSide('base')
    onZoomDelta('base', delta)
  })
  useNonPassiveCtrlWheel(rightPaneRef, (delta) => {
    onSelectSide('compare')
    onZoomDelta('compare', delta)
  })
  useNonPassiveCtrlWheel(singlePaneRef, (delta) => onZoomDelta('both', delta))
  useNonPassiveCtrlWheel(sliderPaneRef, (delta) => onZoomDelta('both', delta))

  // Synchronized scroll between left & right panes when Sync Zoom is enabled
  const syncScroll = (source: 'left' | 'right') => {
    if (!syncZoom || syncingRef.current) return
    const src = source === 'left' ? leftPaneRef.current : rightPaneRef.current
    const dst = source === 'left' ? rightPaneRef.current : leftPaneRef.current
    if (!src || !dst) return
    syncingRef.current = true
    dst.scrollLeft = src.scrollLeft
    dst.scrollTop = src.scrollTop
    requestAnimationFrame(() => {
      syncingRef.current = false
    })
  }

  // Click-and-drag panning helper for zoomed panes
  const startPan = (
    el: HTMLDivElement | null,
    paneZoom: number,
    e: React.MouseEvent,
    syncPeer?: HTMLDivElement | null
  ) => {
    if (!el || paneZoom <= 100 || e.button !== 0) return
    e.preventDefault()
    const startX = e.clientX
    const startY = e.clientY
    const startLeft = el.scrollLeft
    const startTop = el.scrollTop

    const onMove = (me: MouseEvent) => {
      const nextLeft = startLeft - (me.clientX - startX)
      const nextTop = startTop - (me.clientY - startY)
      el.scrollLeft = nextLeft
      el.scrollTop = nextTop
      if (syncZoom && syncPeer) {
        syncPeer.scrollLeft = nextLeft
        syncPeer.scrollTop = nextTop
      }
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  const statusBadge =
    page.status === 'equal' ? (
      <span className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">
        <CheckCircle2 className="w-3 h-3" />
        Unchanged
      </span>
    ) : page.status === 'added' ? (
      <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-800 dark:text-emerald-300">
        New Page
      </span>
    ) : page.status === 'deleted' ? (
      <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-rose-100 dark:bg-rose-950 text-rose-800 dark:text-rose-300">
        Removed Page
      </span>
    ) : (
      <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-amber-100 dark:bg-amber-950 text-amber-800 dark:text-amber-300">
        {page.region_count} changed region(s) • {page.changed_percent}% diff
      </span>
    )

  const makeImgStyle = (z: number): React.CSSProperties =>
    z === 100
      ? { width: '100%', height: 'auto', maxWidth: '100%' }
      : { width: `${z}%`, height: 'auto', maxWidth: 'none' }

  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-sm overflow-hidden">
      <div className="px-4 py-2.5 bg-slate-50 dark:bg-slate-900 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="text-xs font-bold text-slate-800 dark:text-slate-100">Page {page.page}</span>
          {statusBadge}
        </div>
        {viewMode === 'inline' && !useSlider && page.has_changes && (
          <div className="flex items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400">
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-rose-500 inline-block" />
              Removed ({baseLabel})
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm bg-emerald-500 inline-block" />
              Added ({compareLabel})
            </span>
          </div>
        )}
      </div>

      {viewMode === 'side-by-side' ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-slate-200 dark:divide-slate-800">
          {/* Base Pane */}
          <div
            onMouseDown={() => onSelectSide('base')}
            className="p-4 bg-slate-50/50 dark:bg-slate-950/60"
          >
            <div className="flex items-center justify-between mb-2 gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-rose-700 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 px-2 py-0.5 rounded">
                Base ({baseLabel})
              </span>
              <div className="flex items-center gap-1.5">
                {!page.base_exists && (
                  <span className="text-[11px] text-slate-400 italic">Page not in Base</span>
                )}
                {!syncZoom && (
                  <div className="inline-flex items-center rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 overflow-hidden text-[11px]">
                    <button
                      onClick={() => onZoomDelta('base', -25)}
                      className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
                      title="Zoom out Base"
                    >
                      −
                    </button>
                    <button
                      onClick={() => onResetSide('base')}
                      className="px-1.5 py-0.5 font-mono text-slate-700 dark:text-slate-200 border-x border-slate-200 dark:border-slate-700"
                      title="Reset Base zoom"
                    >
                      {baseZoom}%
                    </button>
                    <button
                      onClick={() => onZoomDelta('base', 25)}
                      className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
                      title="Zoom in Base"
                    >
                      +
                    </button>
                  </div>
                )}
              </div>
            </div>
            <div
              ref={leftPaneRef}
              tabIndex={0}
              onFocus={() => onSelectSide('base')}
              onScroll={() => syncScroll('left')}
              onMouseDown={(e) => startPan(leftPaneRef.current, baseZoom, e, rightPaneRef.current)}
              className={`overflow-auto max-h-[75vh] rounded-lg border bg-white focus:outline-none transition ${
                !syncZoom && activeSide === 'base'
                  ? 'border-indigo-500 ring-2 ring-indigo-500/20'
                  : 'border-slate-200 dark:border-slate-700'
              } ${baseZoom > 100 ? 'cursor-grab active:cursor-grabbing' : ''}`}
            >
              <img
                src={showHighlights ? page.urls.base_diff : page.urls.base_clean}
                alt={`Base page ${page.page}`}
                style={makeImgStyle(baseZoom)}
                draggable={false}
                className="block select-none"
              />
            </div>
          </div>

          {/* Compare Pane */}
          <div
            onMouseDown={() => onSelectSide('compare')}
            className="p-4 bg-slate-50/50 dark:bg-slate-950/60"
          >
            <div className="flex items-center justify-between mb-2 gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-200 dark:border-emerald-800 px-2 py-0.5 rounded">
                Compare ({compareLabel})
              </span>
              <div className="flex items-center gap-1.5">
                {!page.compare_exists && (
                  <span className="text-[11px] text-slate-400 italic">Page removed</span>
                )}
                {!syncZoom && (
                  <div className="inline-flex items-center rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 overflow-hidden text-[11px]">
                    <button
                      onClick={() => onZoomDelta('compare', -25)}
                      className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
                      title="Zoom out Compare"
                    >
                      −
                    </button>
                    <button
                      onClick={() => onResetSide('compare')}
                      className="px-1.5 py-0.5 font-mono text-slate-700 dark:text-slate-200 border-x border-slate-200 dark:border-slate-700"
                      title="Reset Compare zoom"
                    >
                      {compareZoom}%
                    </button>
                    <button
                      onClick={() => onZoomDelta('compare', 25)}
                      className="px-1.5 py-0.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300"
                      title="Zoom in Compare"
                    >
                      +
                    </button>
                  </div>
                )}
              </div>
            </div>
            <div
              ref={rightPaneRef}
              tabIndex={0}
              onFocus={() => onSelectSide('compare')}
              onScroll={() => syncScroll('right')}
              onMouseDown={(e) => startPan(rightPaneRef.current, compareZoom, e, leftPaneRef.current)}
              className={`overflow-auto max-h-[75vh] rounded-lg border bg-white focus:outline-none transition ${
                !syncZoom && activeSide === 'compare'
                  ? 'border-indigo-500 ring-2 ring-indigo-500/20'
                  : 'border-slate-200 dark:border-slate-700'
              } ${compareZoom > 100 ? 'cursor-grab active:cursor-grabbing' : ''}`}
            >
              <img
                src={showHighlights ? page.urls.compare_diff : page.urls.compare_clean}
                alt={`Compare page ${page.page}`}
                style={makeImgStyle(compareZoom)}
                draggable={false}
                className="block select-none"
              />
            </div>
          </div>
        </div>
      ) : useSlider ? (
        <div className="p-5 bg-slate-50/50 dark:bg-slate-950/60 flex flex-col items-center gap-3">
          <div className="flex items-center gap-3 w-full max-w-xl">
            <span className="text-xs font-semibold text-rose-700 dark:text-rose-400 shrink-0">
              Base ({baseLabel})
            </span>
            <input
              type="range"
              min={0}
              max={100}
              value={sliderPct}
              onChange={(e) => setSliderPct(Number(e.target.value))}
              className="flex-1 accent-indigo-500"
            />
            <span className="text-xs font-semibold text-emerald-700 dark:text-emerald-400 shrink-0">
              Compare ({compareLabel})
            </span>
          </div>
          <div
            ref={sliderPaneRef}
            className="overflow-auto w-full max-h-[75vh] rounded-lg border border-slate-200 dark:border-slate-700 bg-white"
          >
            <div
              className="relative mx-auto select-none"
              style={
                compareZoom === 100
                  ? { width: '100%', maxWidth: '960px' }
                  : { width: `${compareZoom}%`, minWidth: '100%' }
              }
            >
              <img
                src={page.urls.compare_clean}
                alt={`Compare page ${page.page}`}
                draggable={false}
                className="block w-full h-auto"
              />
              <img
                src={page.urls.base_clean}
                alt={`Base page ${page.page}`}
                draggable={false}
                className="block w-full h-auto absolute inset-0"
                style={{ clipPath: `inset(0 ${100 - sliderPct}% 0 0)` }}
              />
              <div
                className="absolute top-0 bottom-0 w-0.5 bg-indigo-500 shadow pointer-events-none"
                style={{ left: `${sliderPct}%` }}
              >
                <div className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-7 h-7 rounded-full bg-indigo-600 text-white text-[10px] font-bold flex items-center justify-center shadow">
                  ↔
                </div>
              </div>
            </div>
          </div>
        </div>
      ) : (
        <div className="p-5 bg-slate-50/50 dark:bg-slate-950/60">
          <div
            ref={singlePaneRef}
            onMouseDown={(e) => startPan(singlePaneRef.current, compareZoom, e)}
            className={`overflow-auto max-h-[78vh] rounded-lg border border-slate-200 dark:border-slate-700 bg-white ${
              compareZoom > 100 ? 'cursor-grab active:cursor-grabbing' : ''
            }`}
          >
            <img
              src={page.urls.inline_overlay}
              alt={`Visual redline overlay page ${page.page}`}
              draggable={false}
              style={
                compareZoom === 100
                  ? { width: '100%', maxWidth: '980px', margin: '0 auto' }
                  : { width: `${compareZoom}%`, maxWidth: 'none' }
              }
              className="block select-none"
            />
          </div>
        </div>
      )}
    </div>
  )
}
