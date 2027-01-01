import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { ArrowUp, Check, ChevronDown, Clock, Dices, Ellipsis, Grid2x2, History, ImageOff, ImagePlus, Menu, Palette, Plus, RectangleHorizontal, RectangleVertical, RotateCcw, Square, Star, UserRound, WandSparkles, X } from 'lucide-react'
import type { Job, StudioImage } from '../api/types'
import { request, imageThumbUrl } from '../api/client'
import { useFoldingBar } from '../lib/foldingBar'
import { RenderDeclined, errorText, useStudio, type TrackedJob } from '../state/studio'
import type { StreamState } from '../state/chats'
import {
  IMAGE_MODEL,
  SIZES,
  approx,
  artLabel,
  chatDate,
  engineName as engineNameOf,
  engineProblem,
  expectedKind,
  expectedSeconds,
  namesPhoto,
  integer,
  isActive,
  loadingText,
  parseDate,
  randomSeed,
  shortPrompt,
  queueCompare,
  clockAt,
  jobProgress,
  type GalleryFilter,
} from '../lib/format'
import {
  STYLES,
  englishFieldProps,
  hasStyle,
  historyStep,
  mergeHistory,
  promptLang,
  pushHistory,
  toggleStyle,
  wantsHistoryDown,
  wantsHistoryUp,
} from '../lib/promptTools'
import { ChipMenu, MenuButton, NOTHING, type MenuEntry } from './ChatExtras'
import { FilePicker } from './FileField'
import { ModelPill } from './ModelPill'
import { FailedCard, QueueBlock, RunningTile } from './Jobs'
import { FigurenDialog, GallerySearch, StarFilter, PHOTO_ACCEPT, PhotoModel, TrashView, VorlageCard, useFigureItems, useFiguren, usePhotoUpload, variantLabel } from './ImageExtras'
import { SelectionBar, TileMenu, useBulkActions, type MenuTarget } from './GalleryTools'
import { ProjektPicker, ProjektTag, useActiveProjekt } from './Projects'
import { isTypingTarget, pressed } from '../lib/shortcuts'
import { DictateChip } from './Dictation'
import { useDock } from '../lib/underlap'
import { nextSelection } from '../lib/palette'
import { gridRows } from '../lib/gridRows'
import { useOffers } from '../lib/offers'
import { groupBy } from '../lib/groupBy'
import { onRevealTile, revealTile } from '../lib/revealTile'
import { ErrorNote, IconButton, Kbd, PHONE_QUERY, Spinner, cx, modKey, openEngineSettings, useMediaQuery, useNow, useToast, useToastClearance } from './ui'
import { t, tDynamic, useLang, useT } from '../i18n'
import { featureReason, fixableOnModelsPage } from '../lib/platform'
import { chatModelName } from '../lib/models'
import { openModelsPage, useImageModelName } from '../state/models'
import '../styles/images.css'

/** Example ideas on the first run, in the UI language (read at render time). */
function ideas() {
  return [
    { label: t('image.mode.ideas.lighthouseLabel'), text: t('image.mode.ideas.lighthouseText') },
    { label: t('image.mode.ideas.fisherwomanLabel'), text: t('image.mode.ideas.fisherwomanText') },
    { label: t('image.mode.ideas.coffeeLabel'), text: t('image.mode.ideas.coffeeText') },
  ]
}

/** A style snippet's label in the UI language (the English prompt fragment never changes). */
function styleLabel(st: { key: string; label: string }) {
  return tDynamic(`image.mode.style.${st.key}`, undefined, st.label)
}

const CHIP_ICON = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const
const DISMISSED_KEY = 'studio.dismissedJobs.v1'
const HISTORY_KEY = 'studio.promptHistory.v1'

function loadHistory(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? '[]')
    return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

function saveHistory(list: string[]) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(list))
  } catch {
    /* private mode or full: the history just does not survive a reload */
  }
}
/** Failed jobs stay in the feed for a day (or until dismissed), so an image that failed overnight is still there. */
const FAILED_WINDOW_MS = 24 * 3600e3

const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

function loadDismissed(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(DISMISSED_KEY) ?? '[]')
    return Array.isArray(raw) ? raw.filter((x) => typeof x === 'string') : []
  } catch {
    return []
  }
}

interface Props {
  active: boolean
  filter: GalleryFilter
  stream: StreamState | null
  /** `from`: the tile's picture, so the viewer can grow out of it. */
  onOpenImage: (img: StudioImage, from?: DOMRect) => void
  showMenuButton: boolean
  onOpenDrawer: () => void
  /** Phone drawer open (the menu button says so to the screen reader). */
  drawerOpen?: boolean
  /** Shell's "New image": clears the prompt (with undo) and focuses it. */
  onNewImage: () => void
  /** Context menu "Use prompt": prompt, size and seed into the composer. */
  onUsePrompt: (img: StudioImage) => void
}

/** Multi-select in the gallery (⌘-click, ⇧-click) and the tile context menu. */
interface Selection {
  selected: ReadonlySet<string>
  onTileClick: (img: StudioImage, e: React.MouseEvent, from?: DOMRect) => void
  onTileMenu: (img: StudioImage, x: number, y: number, from: HTMLElement | null) => void
  /** Feed reports the image ids in the order it shows them (for ⇧-click ranges). */
  order: React.MutableRefObject<string[]>
}

/** The server gives at most this many pictures at once. */
const MOST = 200

/** The project all of these are in (null: none, undefined: mixed). */
function projectOf(ids: string[], images: StudioImage[]) {
  const found = new Set(ids.map((id) => images.find((i) => i.id === id)?.projekt_id ?? null))
  return found.size === 1 ? [...found][0] : undefined
}

export function ImageMode({ active, filter, stream, onOpenImage, showMenuButton, drawerOpen, onOpenDrawer, onNewImage, onUsePrompt }: Props) {
  const t = useT()
  const lang = useLang()
  const { gallery, jobs, view, trash, loadMoreImages, movedImages } = useStudio()
  const toast = useToast()
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  /** "Select all" goes on with what is not loaded yet. */
  const [selectingAll, setSelectingAll] = useState(false)
  const anchor = useRef<string | null>(null)
  const order = useRef<string[]>([])
  const [menu, setMenu] = useState<MenuTarget | null>(null)
  /** Pictures that go into a project, while it is chosen. */
  const [moving, setMoving] = useState<string[]>([])
  const [selectNote, setSelectNote] = useState('')
  const clearSelection = () => {
    anchor.current = null
    setSelectingAll(false)
    setSelected((s) => (s.size ? new Set() : s))
  }
  // another view, another search, another project or leaving Image mode: the selection ends
  useEffect(() => {
    anchor.current = null
    setSelectingAll(false)
    setSelected((s) => (s.size ? new Set() : s))
    setMenu(null)
  }, [filter, view.q, view.sterne, view.projekt, active])
  // images that left the gallery (trash elsewhere, another tab) leave the selection
  useEffect(() => {
    setSelected((s) => {
      if (!s.size) return s
      const here = new Set(gallery.images.map((i) => i.id))
      const kept = [...s].filter((id) => here.has(id))
      return kept.length === s.size ? s : new Set(kept)
    })
  }, [gallery.images])
  useEffect(() => {
    setSelectNote(selected.size ? t('image.mode.pane.selected', { count: selected.size }) : '')
  }, [selected.size, t, lang])

  const selectAll = () => {
    setSelected(new Set(order.current))
    if (!gallery.nextCursor) return
    setSelectingAll(true)
    void loadMoreImages(MOST)
  }
  useEffect(() => {
    if (!selectingAll || gallery.loading) return
    setSelected(new Set(order.current))
    if (gallery.nextCursor && !gallery.error) return void loadMoreImages(MOST)
    setSelectingAll(false)
    if (gallery.error) toast(t('image.mode.feed.moreFailed', { error: gallery.error }), 'error')
  }, [selectingAll, gallery.loading, gallery.nextCursor, gallery.error, loadMoreImages, toast, t])

  // Esc ends the selection, ⌫ moves it to the trash (with undo), ⌘A selects every image of this view
  const bulk = useBulkActions()
  const bulkRef = useRef(bulk)
  bulkRef.current = bulk
  const selectAllRef = useRef(selectAll)
  selectAllRef.current = selectAll
  const trashing = useRef(false)
  /** The gallery order when a menu opened or the selection changed (focus after a trash). */
  const trashSnap = useRef<string[]>([])
  useEffect(() => {
    if (selected.size) trashSnap.current = [...order.current]
  }, [selected])
  useEffect(() => {
    if (!active || filter === 'papierkorb') return
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || isTypingTarget(e.target) || document.querySelector('dialog[open]')) return
      // ⌘A works any time in the gallery (not only once something is selected)
      if (pressed(e, 'image.selectAll')) {
        if (!order.current.length) return
        e.preventDefault()
        selectAllRef.current()
        return
      }
      if (!selected.size) return
      if (e.key === 'Escape') {
        e.preventDefault()
        clearSelection()
      } else if ((e.key === 'Backspace' || e.key === 'Delete') && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault()
        if (trashing.current) return
        trashing.current = true
        const ids = [...selected]
        // the order before the trash: afterwards the gone tiles are missing and their place is lost
        const snap = [...order.current]
        void bulkRef.current.trash(ids).then((gone) => {
          trashing.current = false
          if (!gone.length) return
          clearSelection()
          focusAfterRef.current(gone, snap)
        })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active, selected, filter])

  const selection: Selection = {
    selected,
    order,
    onTileClick: (img, e, from) => {
      const next = nextSelection(selected, order.current, anchor.current, img.id, {
        toggle: e.metaKey || e.ctrlKey,
        range: e.shiftKey,
      })
      if (!next) {
        onOpenImage(img, from)
        return
      }
      if (!e.shiftKey || !anchor.current) anchor.current = img.id
      setSelectingAll(false)
      setSelected(next)
    },
    onTileMenu: (img, x, y, from) => {
      trashSnap.current = [...order.current]
      setMenu({ img, x, y, from })
    },
  }

  /** After images left: focus the tile that took their place (or the next one), never <body>.
   *  `snapshot` is the order from before the trash; the live order no longer has the gone tiles. */
  const focusAfter = (gone: string[], snapshot: string[] = trashSnap.current) => {
    const ids = snapshot.some((id) => gone.includes(id)) ? snapshot : order.current
    const last = Math.max(...gone.map((id) => ids.indexOf(id)))
    const rest = ids.filter((id) => !gone.includes(id))
    const next = ids.slice(last + 1).find((id) => !gone.includes(id)) ?? rest[rest.length - 1]
    if (next) revealTile(next)
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        const el = next ? document.querySelector<HTMLElement>(`.feed [data-image-id="${CSS.escape(next)}"]`) : null
        if (el) {
          el.focus({ preventScroll: true })
          el.scrollIntoView({ block: 'nearest' })
        } else document.querySelector<HTMLTextAreaElement>('.images .composer textarea')?.focus()
      }),
    )
  }
  const focusAfterRef = useRef(focusAfter)
  focusAfterRef.current = focusAfter
  const menuSelection = menu && selected.size > 1 && selected.has(menu.img.id) ? [...selected] : null
  const compact = useMediaQuery(PHONE_QUERY)
  const { projekt } = useActiveProjekt()
  const searching = !!view.q.trim()
  const narrowed = searching || view.sterne > 0
  const viewCount = gallery.counts?.[filter]
  const count = filter === 'papierkorb' ? (trash.loaded ? trash.items.length : null) : narrowed ? gallery.total : (viewCount ?? gallery.total)
  // first run: nothing made, nothing in progress. The composer sits in the middle with the invitation.
  const firstRun =
    gallery.loaded &&
    filter === 'alle' &&
    !narrowed &&
    // inside a project an empty gallery is no first run: Studio has images elsewhere
    !view.projekt &&
    gallery.images.length === 0 &&
    (gallery.counts?.alle ?? 0) === 0 &&
    !jobs.some((t) => isActive(t.job) || t.job.state === 'fehler')

  return (
    <main className={cx('pane images', firstRun && 'images--empty')} aria-label={t('image.mode.pane.label')} hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label={t('common.a11y.openSidebar')}
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title" tabIndex={-1}>
          {searching ? t(`image.mode.search.${filter}`) : t(`image.mode.filter.${filter}`)}
          {count != null && (count > 0 || narrowed) && (
            <span className="pane-head__count">
              <span className="sr-only">: </span>
              {integer(count)}
            </span>
          )}
        </h1>
        <ProjektTag projekt={projekt} />
        {!compact && <GallerySearch />}
        {filter !== 'papierkorb' && <StarFilter />}
        <ModelPill stream={stream} compact={compact} mode="bild" />
        {compact && (
          <IconButton label={t('image.mode.pane.newImage')} onClick={onNewImage}>
            <ImagePlus width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
      </header>
      {filter === 'papierkorb' ? (
        <TrashView />
      ) : (
        <Feed filter={filter} onOpenImage={onOpenImage} firstRun={firstRun} selection={selection} />
      )}
      {filter !== 'papierkorb' && selected.size > 0 && (
        <SelectionBar
          ids={[...selected]}
          allCount={gallery.nextCursor ? (gallery.total ?? Infinity) : order.current.length}
          onSelectAll={selectAll}
          onClear={() => {
            clearSelection()
            // the bar goes away: keep keyboard focus in the gallery
            requestAnimationFrame(() => document.querySelector<HTMLElement>('.feed [data-image-id]')?.focus({ preventScroll: true }))
          }}
          onMove={() => setMoving([...selected])}
          onTrashed={focusAfter}
        />
      )}
      {filter !== 'papierkorb' && <ImageComposer active={active} compact={compact} firstRun={firstRun} />}
      {menu && (
        <TileMenu
          target={menu}
          selection={menuSelection}
          selected={selected.has(menu.img.id)}
          onClose={(restore) => {
            const from = menu.from
            setMenu(null)
            if (restore && from?.isConnected) from.focus({ preventScroll: true })
          }}
          onOpen={(img) => onOpenImage(img, document.querySelector(`.feed [data-image-id="${CSS.escape(img.id)}"] img`)?.getBoundingClientRect())}
          onUsePrompt={onUsePrompt}
          onToggleSelect={(img) => {
            anchor.current = img.id
            setSelected((s) => {
              const next = new Set(s)
              if (next.has(img.id)) next.delete(img.id)
              else next.add(img.id)
              return next
            })
          }}
          onClearSelection={clearSelection}
          onMove={setMoving}
          onTrashed={focusAfter}
        />
      )}
      <ProjektPicker
        open={moving.length > 0}
        title={t('image.gallery.moveTitle', { count: moving.length })}
        current={projectOf(moving, gallery.images)}
        imageIds={moving}
        onClose={() => setMoving([])}
        onMoved={movedImages}
        onDone={clearSelection}
        // the bar goes with the selection, a picture may leave the project that is open
        next={() => document.querySelector<HTMLElement>('.feed [data-image-id]') ?? document.querySelector<HTMLElement>('.images .pane-head__title')}
      />
      <p className="sr-only" role="status">
        {selectNote}
      </p>
    </main>
  )
}

/* ---------- feed ---------- */

type Item =
  /** under: the input picture its running tile showed (a photo, or the picture being changed): the result fades in over it. */
  | { kind: 'image'; key: string; img: StudioImage; fresh: boolean; under?: string }
  | { kind: 'running'; key: string; tracked: TrackedJob }

type Waiting = { tracked: TrackedJob; position: number }

/**
 * "Now" block at the top of Today: the running job as the one image-shaped tile, waiting jobs
 * beside it as compact rows in queue order. Without a queue the running tile sits in the grid.
 */
type Now = { running: Item[]; waiting: Waiting[] }

/** `failed`: pictures that failed for the same reason together. */
type Group = { key: string; label: string; items: Item[]; now?: Now; failed?: Job[][] }

function dayKey(s: string) {
  const d = parseDate(s)
  return d ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : 'x'
}

function dayLabel(s: string) {
  return dayKey(s) === dayKey(new Date().toISOString()) ? t('common.time.today') : chatDate(s)
}

/** Aspect ratio of an image or a job's output, for the justified rows. */
const ratio = (w: number, h: number) => (w > 0 && h > 0 ? w / h : 1216 / 896)

/** Neighbouring images of one variant group in their own order (1/4 first), the rest newest first. */
function orderGroups(images: StudioImage[]): StudioImage[] {
  const out: StudioImage[] = []
  let run: StudioImage[] = []
  const flush = () => {
    if (run.length > 1) run.sort((a, b) => (a.group_index ?? 0) - (b.group_index ?? 0))
    out.push(...run)
    run = []
  }
  for (const img of images) {
    if (run.length && (!img.group || img.group !== run[0].group)) flush()
    run.push(img)
    if (!img.group) flush()
  }
  flush()
  return out
}

/**
 * Tiles that move when something is added or removed glide to their new place (FLIP on
 * transform, 240ms). Positions are measured relative to the feed, so scrolling never counts.
 * Measuring forces a layout, so it runs only when the order changes (and after a resize),
 * and only for the groups near the viewport.
 */
function useFlip(root: React.RefObject<HTMLElement | null>, signature: string) {
  const rects = useRef(new Map<string, DOMRect>())
  const lastSig = useRef<string | null>(null)

  const measure = (el: HTMLElement) => {
    const base = el.getBoundingClientRect()
    const scroller = el.closest('.feed-scroll') ?? el
    const view = scroller.getBoundingClientRect()
    const next = new Map<string, DOMRect>()
    for (const group of el.querySelectorAll<HTMLElement>('.feed__group')) {
      const g = group.getBoundingClientRect()
      if (g.bottom < view.top - 400 || g.top > view.bottom + 400) continue
      for (const li of group.querySelectorAll<HTMLElement>('li[data-key]')) {
        const r = li.getBoundingClientRect()
        next.set(li.dataset.key!, new DOMRect(r.left - base.left, r.top - base.top, r.width, r.height))
      }
    }
    return next
  }

  useLayoutEffect(() => {
    const el = root.current
    if (!el) return
    const next = measure(el)
    if (lastSig.current !== null && signature !== lastSig.current && !reduceMotion()) {
      for (const li of el.querySelectorAll<HTMLElement>('li[data-key]')) {
        const before = rects.current.get(li.dataset.key!)
        const after = next.get(li.dataset.key!)
        if (!before || !after) continue
        const dx = before.left - after.left
        const dy = before.top - after.top
        const sx = before.width / after.width
        const sy = before.height / after.height
        if (Math.abs(dx) < 1 && Math.abs(dy) < 1 && Math.abs(sx - 1) < 0.01 && Math.abs(sy - 1) < 0.01) continue
        // a waiting row that becomes the running tile changes shape: no stretched text, it settles in
        if (Math.abs(sx - 1) > 0.2 || Math.abs(sy - 1) > 0.2) {
          li.animate([{ opacity: 0, transform: 'scale(0.985)' }, { opacity: 1, transform: 'none' }], {
            duration: 240,
            easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
          })
          continue
        }
        li.animate(
          [
            { transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`, transformOrigin: 'top left' },
            { transform: 'none', transformOrigin: 'top left' },
          ],
          { duration: 240, easing: 'cubic-bezier(0.16, 1, 0.3, 1)' },
        )
      }
    }
    lastSig.current = signature
    rects.current = next
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature])

  // a new width moves every tile: take fresh positions, without animating
  useEffect(() => {
    const el = root.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let frame = 0
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        if (root.current) rects.current = measure(root.current)
      })
    })
    ro.observe(el)
    const scroller = el.closest('.feed-scroll')
    // which groups are near the viewport changes while scrolling: re-measure once it settles
    let idle = 0
    const onScroll = () => {
      window.clearTimeout(idle)
      idle = window.setTimeout(() => {
        if (root.current) rects.current = measure(root.current)
      }, 150)
    }
    scroller?.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      ro.disconnect()
      scroller?.removeEventListener('scroll', onScroll)
      cancelAnimationFrame(frame)
      window.clearTimeout(idle)
    }
  }, [root])
}

function Feed({
  filter,
  onOpenImage,
  firstRun,
  selection,
}: {
  filter: GalleryFilter
  onOpenImage: (img: StudioImage, from?: DOMRect) => void
  firstRun: boolean
  selection: Selection
}) {
  const t = useT()
  const lang = useLang()
  const studio = useStudio()
  const compact = useMediaQuery(PHONE_QUERY)
  const { gallery, loadMoreImages, reloadImages, connection, jobs, view } = studio
  const [dismissed, setDismissed] = useState<string[]>(loadDismissed)
  const [queueOpen, setQueueOpen] = useState(false)
  const sentinel = useRef<HTMLDivElement>(null)
  const feedRef = useRef<HTMLDivElement>(null)
  // jobs seen in progress while this view was open: their images arrive with a reveal
  const seenActive = useRef(new Set<string>())
  // and the input picture their running tile showed, so the result cross-fades out of it
  const seenSource = useRef(new Map<string, string>())
  for (const t of jobs)
    if (isActive(t.job)) {
      seenActive.current.add(t.job.id)
      if (t.job.source_thumb_url) seenSource.current.set(t.job.id, t.job.source_thumb_url)
    }

  const dismiss = (ids: string[]) =>
    setDismissed((d) => {
      const next = [...d.filter((x) => !ids.includes(x)), ...ids].slice(-500)
      try {
        localStorage.setItem(DISMISSED_KEY, JSON.stringify(next))
      } catch {
        /* ignore */
      }
      return next
    })

  // jobs show where their image will land: in All images, not in Favorites or a search
  const searching = !!view.q.trim()
  const showsJobs = !searching && !view.sterne && filter === 'alle'
  // the server filtered and searched; variants of one group read 1, 2, 3, 4 from left to right
  const list = useMemo(() => orderGroups(gallery.images), [gallery.images])

  const groups = useMemo(() => {
    const byJob = new Map<string, StudioImage>()
    for (const img of gallery.images) if (img.job_id) byJob.set(img.job_id, img)

    const active = showsJobs ? jobs.filter((t) => isActive(t.job)) : []
    // the server's queue order (drag, "Next", "Later" last) over every waiting job
    const queue = active.filter((t) => t.job.state === 'wartet').sort((a, b) => queueCompare(a.job, b.job))
    const waiting: Waiting[] = queue.map((t, i) => ({ tracked: t, position: i + 1 }))
    const since = Date.now() - FAILED_WINDOW_MS
    // made again somewhere else (in the chat, on another device): nothing is left to do here
    const retried = new Set(jobs.map((t) => t.job.retry_of))
    const failed = jobs
      .filter(
        (t) =>
          t.job.state === 'fehler' &&
          showsJobs &&
          !dismissed.includes(t.job.id) &&
          !retried.has(t.job.id) &&
          (parseDate(t.job.finished_at ?? t.job.created_at)?.getTime() ?? 0) >= since,
      )
      .sort((a, b) => ((a.job.finished_at ?? a.job.created_at) < (b.job.finished_at ?? b.job.created_at) ? 1 : -1))

    const inSlot = new Set<string>()
    // the running job (oldest first if there were ever two); a result that arrived before the
    // job's own "done" already shows in its place
    const running: Item[] = active
      .filter((t) => t.job.state !== 'wartet')
      .map((t): Item => {
        const done = byJob.get(t.job.id)
        if (done) {
          inSlot.add(done.id)
          return { kind: 'image', key: t.job.id, img: done, fresh: true, under: seenSource.current.get(t.job.id) }
        }
        return { kind: 'running', key: t.job.id, tracked: t }
      })
    const runningTiles = running.filter((i) => i.kind === 'running')
    const arrived = running.filter((i) => i.kind === 'image')
    const now: Now | undefined = waiting.length ? { running: runningTiles, waiting } : undefined
    // in the grid, newest first: the running tile (when there is no queue), then arrived results
    const head: Item[] = [...(now ? [] : runningTiles), ...arrived]

    const out: Group[] = []
    for (const img of list) {
      if (inSlot.has(img.id)) continue
      const key = dayKey(img.created_at)
      const item: Item = {
        kind: 'image',
        key: img.job_id ?? img.id,
        img,
        fresh: !!img.job_id && seenActive.current.has(img.job_id),
        under: img.job_id ? seenSource.current.get(img.job_id) : undefined,
      }
      const last = out[out.length - 1]
      if (last && last.key === key) last.items.push(item)
      else out.push({ key, label: dayLabel(img.created_at), items: [item] })
    }
    if (head.length || now || failed.length) {
      const today = dayKey(new Date().toISOString())
      if (out[0]?.key !== today) out.unshift({ key: today, label: t('common.time.today'), items: [] })
      out[0].items.unshift(...head)
      out[0].now = now
      out[0].failed = groupBy(failed.map((t) => t.job), (job) => job.error ?? '').map(([, list]) => list)
    }
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list, gallery.images, jobs, dismissed, filter, lang])

  // the order the tiles appear in, for ⇧-click ranges and ⌘A
  selection.order.current = groups.flatMap((g) => g.items.flatMap((i) => (i.kind === 'image' ? [i.img.id] : [])))

  const signature = groups
    .map((g) => `${g.now ? `${g.now.running.map((i) => i.key).join(',')}/${g.now.waiting.length}:` : ''}${g.failed ? `${g.failed.length}!` : ''}${g.items.map((i) => i.key).join(',')}`)
    .join('|')
  useFlip(feedRef, signature)

  useEffect(() => {
    const el = sentinel.current
    if (!el || !gallery.nextCursor) return
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) loadMoreImages()
      },
      { rootMargin: '600px 0px' },
    )
    io.observe(el)
    return () => io.disconnect()
  }, [gallery.nextCursor, loadMoreImages])

  const pendingCount = groups.reduce(
    (n, g) => n + g.items.filter((i) => i.kind !== 'image').length + (g.failed?.length ?? 0) + (g.now ? g.now.running.length + g.now.waiting.length : 0),
    0,
  )
  const initialLoading = !gallery.loaded && !gallery.error && connection !== 'offline'
  const loadFailed = !gallery.loaded && (!!gallery.error || connection === 'offline')
  const filterEmpty =
    gallery.loaded && (filter !== 'alle' || searching || view.sterne > 0 || !!view.projekt) && list.length === 0 && !gallery.nextCursor && pendingCount === 0
  const { projekt } = useActiveProjekt()
  const inProject = !!projekt && filter === 'alle' && !searching && !view.sterne

  return (
    <div className="feed-scroll">
      <div className="feed" ref={feedRef}>
        {initialLoading && (
          <ul className="feed__grid feed__grid--loading" aria-busy="true" aria-label={t('image.mode.feed.loading')}>
            {[1.357, 0.737, 1.357, 1, 1.75, 1.357, 0.737, 1.357].map((ar, i) => (
              <li key={i} style={{ '--ar': ar } as CSSProperties}>
                <div className="tile sk" />
              </li>
            ))}
          </ul>
        )}

        {loadFailed && (
          <div className="feed__state">
            <ErrorNote onRetry={reloadImages}>
              {t('image.mode.feed.loadFailed', { error: gallery.error ?? t('image.mode.feed.serverUnreachable') })}
            </ErrorNote>
          </div>
        )}

        {firstRun && <FeedEmpty />}

        {filterEmpty && (
          <div className="feed-empty feed-empty--small">
            <h2 className="feed-empty__title">
              {inProject
                ? t('image.mode.feed.emptyProjectTitle', { name: projekt.name })
                : searching
                ? t('image.mode.feed.emptySearchTitle', { query: view.q.trim() })
                : view.sterne
                ? t('image.mode.feed.emptyStarsTitle')
                : filter === 'favoriten'
                  ? t('image.mode.feed.emptyFavoritesTitle')
                  : t('image.mode.feed.emptyTitle')}
            </h2>
            <p className="feed-empty__text">
              {inProject
                ? projekt.stil
                  ? t('image.mode.feed.emptyProjectStyleText')
                  : t('image.mode.feed.emptyProjectText')
                : searching
                ? t('image.mode.feed.emptySearchText')
                : view.sterne
                ? t('image.mode.feed.emptyStarsText')
                : filter === 'favoriten'
                  ? t('image.mode.feed.emptyFavoritesText')
                  : t('image.mode.feed.emptyText')}
            </p>
            {inProject && (
              <button type="button" className="btn btn--secondary btn--sm feed-empty__action" onClick={() => studio.setView({ projekt: null })}>
                {t('image.mode.feed.showAllProjects')}
              </button>
            )}
            {view.sterne > 0 && (
              <button type="button" className="btn btn--secondary btn--sm feed-empty__action" onClick={() => studio.setView({ sterne: 0 })}>
                {t('image.extras.stars.showAll')}
              </button>
            )}
          </div>
        )}

        {groups.map((g) => (
          <section key={g.key} className={cx('feed__group', selection.selected.size > 0 && 'is-selecting')} aria-label={g.label}>
            <h2 className="feed__day">{g.label}</h2>
            {g.now && (
              <div className={cx('feed__now', g.now.running.length === 0 && 'feed__now--queue-only')}>
                {g.now.running.length > 0 && (
                  <ul className="feed__now-run">
                    {g.now.running.map((item) => (
                      <FeedItem key={item.key} item={item} onOpenImage={onOpenImage} selection={selection} />
                    ))}
                  </ul>
                )}
                <QueueBlock waiting={g.now.waiting} open={queueOpen} onToggle={() => setQueueOpen((o) => !o)} />
              </div>
            )}
            {!!g.failed?.length && (
              <ul className="feed__failed">
                {g.failed.map((list) => (
                  <li key={list[0].id} data-key={list[0].id}>
                    <FailedCard jobs={list} onDismiss={dismiss} />
                  </li>
                ))}
              </ul>
            )}
            {/* on a phone a job takes a row of its own, as high as its text: gridRows cannot know that height */}
            {compact && g.items.some((i) => i.kind !== 'image') && (
              <ul className="feed__grid">
                {g.items.filter((i) => i.kind !== 'image').map((item) => (
                  <FeedItem key={item.key} item={item} onOpenImage={onOpenImage} selection={selection} />
                ))}
              </ul>
            )}
            {g.items.some((i) => !compact || i.kind === 'image') && (
              <FeedGrid items={compact ? g.items.filter((i) => i.kind === 'image') : g.items}>
                {(item, place) => <FeedItem key={item.key} place={place} item={item} onOpenImage={onOpenImage} selection={selection} />}
              </FeedGrid>
            )}
          </section>
        ))}

        <div ref={sentinel} className="feed__more">
          {gallery.loaded && gallery.loading && <Spinner size={18} label={t('image.mode.feed.loadingMore')} />}
          {gallery.loaded && gallery.error && (
            <ErrorNote onRetry={() => loadMoreImages()}>{t('image.mode.feed.moreFailed', { error: gallery.error })}</ErrorNote>
          )}
          {gallery.nextCursor && !gallery.loading && !gallery.error && (
            <button type="button" className="btn btn--secondary btn--sm" onClick={() => loadMoreImages()}>
              {t('image.mode.feed.loadMore')}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

/** Aspect ratio of a feed item (image or running job). */
function itemRatio(item: Item) {
  const of = item.kind === 'image' ? item.img : item.tracked.job
  return ratio(of.width, of.height)
}

/** Tiles this far above and below the visible part are drawn too, in steps so that not every scroll event renders. */
const NEAR = 1000
const STEP = 400

/**
 * The justified rows of one day. No orphan in the last row: when one image would sit there
 * alone, a zero-height break moves the tile before it down (see lib/gridRows).
 *
 * Only rows near the visible part hold tiles; the others are empty space of the same height, so
 * thousands of loaded images scroll like fifty. Jobs, the tile with the focus and a tile somebody
 * asked for (lib/revealTile) are always there.
 */
function FeedGrid({ items, children }: { items: Item[]; children: (item: Item, place?: { at: number; of: number }) => ReactNode }) {
  const ref = useRef<HTMLUListElement>(null)
  const [width, setWidth] = useState(0)
  /** Visible part with its margin, in px from the top of this grid. null: far away. */
  const [near, setNear] = useState<{ top: number; bottom: number } | null>(null)
  const [focused, setFocused] = useState<string | null>(null)
  const [asked, setAsked] = useState<string | null>(null)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    setWidth(el.clientWidth)
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width
      if (w) setWidth(w)
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const measure = useCallback(() => {
    const el = ref.current
    const view = el?.closest('.feed-scroll')?.getBoundingClientRect()
    const own = el?.getBoundingClientRect()
    // no width: the pane is hidden behind the chat, and everything stays as it is
    if (!view || !own?.width) return
    const top = Math.floor((view.top - own.top - NEAR) / STEP) * STEP
    const bottom = Math.ceil((view.bottom - own.top + NEAR) / STEP) * STEP
    const next = bottom < 0 || top > own.height ? null : { top, bottom }
    setNear((was) => (was?.top === next?.top && was?.bottom === next?.bottom ? was : next))
  }, [])
  // before the first paint, and whenever the days above may have changed
  useLayoutEffect(measure, [measure, items, width])
  useEffect(() => {
    const el = ref.current
    const scroller = el?.closest('.feed-scroll')
    if (!el || !scroller || typeof IntersectionObserver === 'undefined') return
    let frame = 0
    const onScroll = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    }
    const io = new IntersectionObserver(
      (entries) => {
        scroller.removeEventListener('scroll', onScroll)
        if (entries.at(-1)!.isIntersecting) scroller.addEventListener('scroll', onScroll, { passive: true })
        measure()
      },
      { root: scroller, rootMargin: `${NEAR + STEP}px 0px` },
    )
    io.observe(el)
    return () => {
      io.disconnect()
      scroller.removeEventListener('scroll', onScroll)
      cancelAnimationFrame(frame)
    }
  }, [measure])

  const itemsRef = useRef(items)
  itemsRef.current = items
  useEffect(() => onRevealTile((id) => setAsked(itemsRef.current.find((i) => i.kind === 'image' && i.img.id === id)?.key ?? null)), [])

  const ratios = items.map(itemRatio).join(',')
  const layout = useMemo(() => {
    const el = ref.current
    if (!el || !width) return null
    const cs = getComputedStyle(el)
    const basis = parseFloat(cs.getPropertyValue('--tile-basis')) || 200
    const gap = parseFloat(cs.columnGap) || 12
    return gridRows(ratios.split(',').map(Number), basis, gap, width)
  }, [width, ratios])

  const shown: ReactNode[] = []
  if (layout) {
    let skipped = 0
    const space = (before: number) => {
      // a new element for a new height: WebKit draws a changed height some frames late, and the page jumps
      if (skipped) shown.push(<li key={`space-${before}-${skipped}`} className="feed__space" aria-hidden style={{ height: skipped }} />)
      skipped = 0
    }
    // with the row before and after the focus, so Tab always finds the next tile
    const focusRow = focused ? layout.rows.findIndex((row) => items.slice(row.start, row.end).some((i) => i.key === focused)) : -1
    for (const [n, row] of layout.rows.entries()) {
      const inRow = items.slice(row.start, row.end)
      const here = (near && row.top < near.bottom && row.top + row.height > near.top)
        || (focusRow >= 0 && Math.abs(n - focusRow) <= 1)
        || inRow.some((i) => i.kind !== 'image' || i.key === asked)
      if (!here) {
        skipped += row.height
        continue
      }
      space(row.start)
      if (row.start === layout.breakAt) shown.push(<li key="break" className="feed__break" aria-hidden />)
      inRow.forEach((item, i) => shown.push(children(item, { at: row.start + i + 1, of: items.length })))
    }
    space(items.length)
  }
  return (
    <ul
      className="feed__grid"
      ref={ref}
      onFocus={(e) => setFocused((e.target as HTMLElement).closest<HTMLElement>('li[data-key]')?.dataset.key ?? null)}
      onBlur={(e) => {
        // on the way to another tile of this day: its row must stay until it has the focus
        // and when the whole window loses the focus, the tile still has it
        if (document.activeElement !== e.target && !e.currentTarget.contains(e.relatedTarget)) setFocused(null)
      }}
    >
      {/* without a width (tests, a hidden pane) there is nothing to compute: every tile */}
      {layout ? shown : items.map((item) => children(item))}
    </ul>
  )
}

/** Results that already had their entrance: a tile that comes back while scrolling has none. */
const entered = new Set<string>()

function FeedItem({
  item,
  place,
  onOpenImage,
  selection,
}: {
  item: Item
  /** Position in a day that is not in the page as a whole. */
  place?: { at: number; of: number }
  onOpenImage: (img: StudioImage, from?: DOMRect) => void
  selection: Selection
}) {
  return (
    <li
      data-key={item.key}
      aria-posinset={place?.at}
      aria-setsize={place?.of}
      data-job-id={item.kind !== 'image' ? item.key : undefined}
      className={cx('feed__item', `feed__item--${item.kind}`)}
      style={{ '--ar': itemRatio(item) } as CSSProperties}
    >
      {item.kind === 'image' && (
        <ImageTile
          img={item.img}
          fresh={item.fresh}
          under={item.fresh ? item.under : undefined}
          onOpen={onOpenImage}
          selection={selection}
        />
      )}
      {item.kind === 'running' && <RunningTile tracked={item.tracked} />}
    </li>
  )
}

function ImageTile({
  img,
  fresh,
  under,
  onOpen,
  selection,
}: {
  img: StudioImage
  fresh: boolean
  under?: string
  onOpen: (img: StudioImage, from?: DOMRect) => void
  selection?: Selection
}) {
  const t = useT()
  const selecting = !!selection && selection.selected.size > 0
  const isSelected = !!selection?.selected.has(img.id)
  const menuAt = (el: HTMLElement) => {
    const r = el.getBoundingClientRect()
    selection?.onTileMenu(img, r.left + Math.min(24, r.width / 2), r.top + Math.min(40, r.height / 2), el)
  }
  const [loaded, setLoaded] = useState(false)
  const [missing, setMissing] = useState(false)
  const [first] = useState(() => !entered.has(img.id))
  useEffect(() => void entered.add(img.id), [img.id])
  const ref = useRef<HTMLImageElement>(null)
  const art = artLabel(img.art, img.upscale, img.engine)
  const variant = variantLabel(img)
  // cached thumbnails are complete before the first paint: no fade for them
  useLayoutEffect(() => {
    const el = ref.current
    if (el?.complete && el.naturalWidth > 0) setLoaded(true)
  }, [])
  return (<>
    <button
      type="button"
      className={cx(
        'tile tile--image',
        fresh && first && 'is-fresh',
        under && first && 'has-under',
        loaded && 'is-loaded',
        missing && 'is-missing',
        isSelected && 'is-selected',
      )}
      data-image-id={img.id}
      aria-pressed={selecting ? isSelected : undefined}
      onMouseDown={(e) => {
        // ⇧-click selects a range, not the text between two tiles
        if (e.shiftKey) e.preventDefault()
      }}
      onClick={(e) => {
        const from = ref.current?.getBoundingClientRect()
        if (selection) selection.onTileClick(img, e, from)
        else onOpen(img, from)
      }}
      onContextMenu={(e) => {
        if (!selection) return
        e.preventDefault()
        // the context-menu key carries no pointer position: open at the tile
        if (e.clientX === 0 && e.clientY === 0) menuAt(e.currentTarget)
        else selection.onTileMenu(img, e.clientX, e.clientY, e.currentTarget)
      }}
      onKeyDown={(e) => {
        if (selection && e.key === 'F10' && e.shiftKey) {
          e.preventDefault()
          menuAt(e.currentTarget)
        }
        // ⇧ Space selects or deselects this image, also when nothing is selected yet (⌘-click for keys)
        if (selection && e.key === ' ' && e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
          e.preventDefault()
          if (!e.repeat) selection.onTileClick(img, { metaKey: true, ctrlKey: false, shiftKey: false } as React.MouseEvent, undefined)
        }
      }}
      onKeyUp={(e) => {
        // no click on release: the keydown above already toggled
        if (selection && e.key === ' ' && e.shiftKey) e.preventDefault()
      }}
    >
      {/* the dimmed input picture of the running tile stays below until the result has faded in */}
      {under && first && <img className="tile__under" src={under} alt="" aria-hidden decoding="async" />}
      <img
        ref={ref}
        src={imageThumbUrl(img)}
        alt=""
        loading="lazy"
        decoding="async"
        width={img.width}
        height={img.height}
        onLoad={() => setLoaded(true)}
        onError={() => setMissing(true)}
      />
      {missing && (
        <span className="tile__missing" aria-hidden>
          <ImageOff width={18} height={18} strokeWidth={1.75} />
          {t('image.mode.tile.fileMissing')}
        </span>
      )}
      {selecting && (
        <span className={cx('tile__check', isSelected && 'is-on')} aria-hidden>
          {isSelected && <Check width={14} height={14} strokeWidth={2.5} />}
        </span>
      )}
      <span className="sr-only">
        {t('format.image')} {img.sheet ?? ''}
        {art ? `, ${art}` : ''}
        {variant ? t('image.mode.tile.variant', { variant }) : ''}
        {img.favorit ? t('image.mode.tile.favorite') : ''}
        {img.sterne ? `, ${t('image.extras.stars.star', { count: img.sterne })}` : ''}:{' '}
        <span lang={promptLang(img.prompt) ?? undefined}>{shortPrompt(img.prompt, 80)}</span>
        {missing ? t('image.mode.tile.imageFileMissing') : ''}
      </span>
      <span className="tile__meta" aria-hidden>
        {art && <span className="tag tag--art">{art}</span>}
        {variant && <span className="tag tag--variant">{variant}</span>}
        {!!img.sterne && <span className="tag tag--stars">{'★'.repeat(img.sterne)}</span>}
        {img.sheet && <span className="tag tag--sheet">{img.sheet}</span>}
      </span>
      {img.favorit && (
        <span className="tile__flags" aria-hidden>
          <span className="tile__flag tile__flag--fav">
            <Star width={13} height={13} strokeWidth={2} />
          </span>
        </span>
      )}
      <span className="tile__caption" aria-hidden>
        <span className="tile__caption-text">{img.prompt}</span>
      </span>
    </button>
    {selection && !selecting && (
      <button
        type="button"
        className="tile__menu"
        aria-haspopup="menu"
        aria-label={t('image.gallery.moreFor', { sheet: img.sheet ?? t('image.gallery.image') })}
        title={t('image.gallery.moreFor', { sheet: img.sheet ?? t('image.gallery.image') })}
        onClick={(e) => {
          const r = e.currentTarget.getBoundingClientRect()
          selection.onTileMenu(img, r.left, r.bottom + 4, e.currentTarget)
        }}
      >
        <Ellipsis width={16} height={16} strokeWidth={2} aria-hidden />
      </button>
    )}
  </>)
}

function FeedEmpty() {
  const t = useT()
  const { status, draft } = useStudio()
  const est = expectedSeconds(draft.width, draft.height, status)
  // Nothing to draw with yet: that comes first, not a field that cannot do anything
  if (fixableOnModelsPage(status?.features?.images))
    return (
      <div className="feed-empty">
        <h2 className="feed-empty__title">{t('image.mode.feed.missingTitle')}</h2>
        <p className="feed-empty__text">{t('image.mode.feed.missingText')}</p>
        <button type="button" className="btn btn--primary feed-empty__action" onClick={() => openModelsPage('image')}>{t('image.mode.feed.missingAction')}</button>
      </div>
    )
  return (
    <div className="feed-empty">
      <h2 className="feed-empty__title">{t('image.mode.feed.firstTitle')}</h2>
      <p className="feed-empty__text">{t('image.mode.feed.firstText', { time: approx(est) })}</p>
    </div>
  )
}

/* ---------- composer ---------- */

/** Shows the spinner only when a request takes long enough to notice (over 300ms). */
function useSlow(busy: boolean, ms = 300) {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    if (!busy) {
      setSlow(false)
      return
    }
    const t = window.setTimeout(() => setSlow(true), ms)
    return () => window.clearTimeout(t)
  }, [busy, ms])
  return slow
}

function ImageComposer({ active, compact, firstRun }: { active: boolean; compact: boolean; firstRun: boolean }) {
  const t = useT()
  const studio = useStudio()
  const { draft, setDraft, helper, status, connection, gallery } = studio
  type Native = {name:string; label:string; license:string; sha256:string; kind:string; steps:number}
  const [models,setModels] = useState<Native[]>([])
  const [listError,setListError] = useState('')
  const [listTry,setListTry] = useState(0)
  const [target,setTarget] = useState('')
  const [approved,setApproved] = useState('')
  const native = models.find(m => m.name === target)
  useEffect(() => {
    if (!active || status?.engine?.id !== 'drawthings') return
    const controller = new AbortController()
    request('/api/workspace/render',{signal:controller.signal}).then(response => response.json())
      .then((list:Native[]) => {
        if (controller.signal.aborted) return
        setModels(list.filter(item => item.kind === 'image'))
        setListError('')
      }).catch(err => { if (!controller.signal.aborted) setListError(errorText(err)) })
    return () => controller.abort()
  },[active,status?.engine?.id,listTry])
  const [submitting, setSubmitting] = useState(false)
  // prompt history: what this browser sent, then the gallery's prompts; ↑ in the field walks back
  const [stored, setStored] = useState<string[]>(loadHistory)
  // edits carry a wrapped instruction as prompt ("Change … Keep everything else …"): not worth recalling
  const history = useMemo(
    () => mergeHistory(stored, gallery.images.filter((i) => !i.art || i.art === 'text' || i.art === 'vorlage').map((i) => i.prompt)),
    [stored, gallery.images],
  )
  const remember = (text: string) => setStored((list) => {
    const next = pushHistory(list, text)
    saveHistory(next)
    return next
  })
  const [browse, setBrowse] = useState<{ index: number; saved: string } | null>(null)
  const slow = useSlow(submitting)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [showOptions, setShowOptions] = useState(false)
  /** The seed field dropped typed non-digits: say so under the field, not silently. */
  const [seedDropped, setSeedDropped] = useState(false)
  const [figurenOpen, setFigurenOpen] = useState(false)
  const photo = usePhotoUpload()
  const [dragging, setDragging] = useState(false)
  const promptRef = useRef<HTMLTextAreaElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  useDock(wrapRef)
  useToastClearance(wrapRef, active, firstRun)
  const barRef = useRef<HTMLDivElement>(null)
  useFoldingBar(barRef)
  const draftHelper = helper.target === 'draft'
  const helperRunning = draftHelper && helper.running
  // one helper run at a time: the chat's run must not be cut off from here
  const chatHelperBusy = helper.target === 'chat' && helper.running
  const helperNow = useNow(helperRunning && helper.phase === 'loading')

  // autosize; while Qwen writes, follow the newest text, after a fill show the start
  const helperWasRunning = useRef(helperRunning)
  useLayoutEffect(() => {
    const ta = promptRef.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = `${Math.min(ta.scrollHeight, Math.round(window.innerHeight * (compact ? 0.28 : 0.32)))}px`
    const finished = helperWasRunning.current && !helperRunning
    helperWasRunning.current = helperRunning
    if (helperRunning) ta.scrollTop = ta.scrollHeight
    else if (finished || document.activeElement !== ta) ta.scrollTop = 0
  }, [draft.prompt, helperRunning, compact, active])

  useEffect(() => {
    if (studio.promptFocus > 0) {
      // the mode switch renders first; focus once the composer is visible
      requestAnimationFrame(() => {
        const ta = promptRef.current
        if (!ta) return
        ta.focus()
        ta.setSelectionRange(ta.value.length, ta.value.length)
      })
    }
  }, [studio.promptFocus])

  /** Last caret position in the prompt (kept on blur, so a menu pick can insert there). */
  const caret = useRef<number | null>(null)
  /** "@Mia" at the caret (or at the end), with a space before it when needed. */
  const insertFigure = (name: string) => {
    const text = draft.prompt
    // the menu took focus before this runs: use the caret the prompt had when it lost focus
    const saved = caret.current
    const at = saved != null && saved <= text.length ? saved : text.length
    const before = text.slice(0, at)
    const piece = `${before && !/\s$/.test(before) ? ' ' : ''}@${name} `
    setDraft({ prompt: before + piece + text.slice(at) })
    requestAnimationFrame(() => {
      const el = promptRef.current
      if (!el) return
      el.focus()
      const pos = before.length + piece.length
      el.setSelectionRange(pos, pos)
    })
  }

  // the first job moves the composer from the middle to its place at the bottom (FLIP)
  const wasFirst = useRef(firstRun)
  const lastTop = useRef<number | null>(null)
  useLayoutEffect(() => {
    const wrap = wrapRef.current
    if (!wrap) return
    if (wasFirst.current && !firstRun && lastTop.current != null && active && !reduceMotion()) {
      const delta = lastTop.current - wrap.getBoundingClientRect().top
      if (Math.abs(delta) > 4)
        wrap.animate([{ transform: `translateY(${delta}px)` }, { transform: 'none' }], {
          duration: 320,
          easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
        })
    }
    wasFirst.current = firstRun
    lastTop.current = firstRun ? wrap.getBoundingClientRect().top : null
  })

  // anything else that changes the prompt (typing, Qwen, "Use prompt") ends the walk
  useEffect(() => {
    if (browse && draft.prompt !== history[browse.index]) setBrowse(null)
  }, [browse, draft.prompt, history])

  const recall = (index: number) => {
    const text = index < 0 ? (browse?.saved ?? '') : history[index]
    setBrowse(index < 0 ? null : { index, saved: browse?.saved ?? draft.prompt })
    setDraft({ prompt: text })
    // caret at the end, so the next ↑ keeps walking back
    requestAnimationFrame(() => {
      const ta = promptRef.current
      if (ta) ta.setSelectionRange(text.length, text.length)
    })
  }

  const onPromptKey = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing || e.altKey || e.metaKey || e.ctrlKey || e.shiftKey || helperRunning) return
    const ta = e.currentTarget
    const index = browse?.index ?? -1
    if (e.key === 'ArrowUp' && wantsHistoryUp(ta.value, ta.selectionStart, ta.selectionEnd, !!browse)) {
      let next = historyStep(history.length, index, 'up')
      // the prompt still in the field (just sent) is not a step back
      if (next != null && !browse && history[next]?.trim() === ta.value.trim()) next = historyStep(history.length, next, 'up')
      if (next == null) return
      e.preventDefault()
      recall(next)
    } else if (e.key === 'ArrowDown' && wantsHistoryDown(ta.value, ta.selectionStart, ta.selectionEnd, !!browse)) {
      const next = historyStep(history.length, index, 'down')
      if (next == null) return
      e.preventDefault()
      recall(next)
    } else if (e.key === 'Escape' && browse) {
      e.preventDefault()
      e.stopPropagation()
      recall(-1)
    }
  }

  const activeStyles = STYLES.filter((st) => hasStyle(draft.prompt, st))
  const styleItems: MenuEntry[] = STYLES.map((st) => ({
    key: st.key,
    label: styleLabel(st),
    checked: hasStyle(draft.prompt, st),
    onSelect: () => setDraft({ prompt: toggleStyle(draft.prompt, st) }),
  }))

  const photoPicker = useRef<HTMLInputElement>(null)
  const styleText = activeStyles.length ? t('image.mode.composer.stylesActive', { styles: activeStyles.map(styleLabel).join(', ') }) : t('image.mode.composer.styles')
  // read again when the dialog closes: a figure made there can be used at once
  const figures = useFiguren(!figurenOpen).list
  const figureItems = useFigureItems(figures, insertFigure, () => setFigurenOpen(true))
  const countItems: MenuEntry[] = [
    { key: '1', label: t('image.mode.composer.oneImage'), checked: draft.variants !== 4, onSelect: () => setDraft({ variants: 1 }) },
    { key: '4', label: t('image.mode.composer.fourImages'), hint: t('image.mode.composer.fourHint'), checked: draft.variants === 4, onSelect: () => setDraft({ variants: 4 }) },
  ]

  const offline = connection === 'offline'
  const plusItems: MenuEntry[] = [
    ...(native ? [] : [{
      key: 'photo', label: t(draft.vorlage ? 'image.extras.photo.another' : 'image.extras.photo.own'), hint: t('image.extras.photo.chipHint'),
      icon: <ImagePlus {...CHIP_ICON} />, disabled: !!photo.busy, onSelect: () => photoPicker.current?.click(),
    }]),
    { key: 'figure', label: t('image.extras.figures.insert'), hint: t('image.extras.figures.insertHint'), icon: <UserRound {...CHIP_ICON} />, onSelect: NOTHING, items: figureItems },
    ...(compact ? [
      { key: 'style', label: styleText, icon: <Palette {...CHIP_ICON} />, onSelect: NOTHING, items: styleItems },
      ...(native ? [] : [{ key: 'count', label: t('image.mode.composer.countLabel', { count: draft.variants === 4 ? 4 : 1 }), icon: <Grid2x2 {...CHIP_ICON} />, onSelect: NOTHING, items: countItems }]),
    ] : []),
  ]
  useOffers('image', plusItems)
  const canGenerate = !!(!target || (native && approved === native.sha256 && !draft.vorlage && draft.prompt.length <= 3000)) && !!draft.prompt.trim() && !helperRunning && !submitting && !offline && !photo.busy
  // Another model always renders one picture: it can take minutes
  const variants = !native && draft.variants === 4 ? 4 : 1

  // optimistic: the waiting tile is already in the feed, so there is no toast here
  const generate = async () => {
    if (!canGenerate) return
    const sent = draft.prompt
    setSubmitting(true)
    setSubmitError(null)
    try {
      await studio.submitDraft(native ? {name:native.name,sha256:native.sha256,license:native.license,consent:true} : undefined)
      setBrowse(null)
      remember(sent)
    } catch (err) {
      // "Render on battery?" closed without a choice: nothing to report
      if (!(err instanceof RenderDeclined)) setSubmitError(errorText(err))
    } finally {
      setSubmitting(false)
    }
  }

  // ⌘↵ / Ctrl+↵ starts the job: from the composer or with nothing focused, only in Image mode,
  // never behind an open dialog (viewer).
  const generateRef = useRef(generate)
  generateRef.current = generate
  useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Enter' || !(e.metaKey || e.ctrlKey) || e.defaultPrevented) return
      if (document.querySelector('dialog[open]')) return
      const form = formRef.current
      if (!form || form.closest('[hidden]')) return
      const t = e.target instanceof Node ? e.target : null
      const onBody = !t || t === document.body || t === document.documentElement
      if (!onBody && !form.contains(t)) return
      e.preventDefault()
      generateRef.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active])

  const sizeValue = `${draft.width}x${draft.height}`
  const size = SIZES.find((x) => x.w === draft.width && x.h === draft.height)
  // with an own photo as starting picture the run is img2img: measured separately (LABOR.md b, e)
  const fromPhoto = draft.vorlage?.rolle === 'ausgang'
  const figurePhoto = !native && namesPhoto(draft.prompt, figures)
  const byPhoto = figurePhoto || draft.vorlage?.rolle === 'referenz'
  const est = fromPhoto
    ? expectedKind('entwurf-bild', draft.width, draft.height, status)
    : expectedSeconds(draft.width, draft.height, status, byPhoto)
  const engine = status?.engine
  const imagesReason = status?.features?.images?.reason
  const notApproved = imagesReason === 'not_approved'
  // Another model does not need the Qwen files, but it needs the engine itself
  const engineDown = !!status && !!engine && (!engine.ready || notApproved) && !(native && (imagesReason === 'model_missing' || notApproved))
  const engineName = engine ? engineNameOf(engine) : null
  // The engine or an image model is not downloaded yet: say so without file paths, offer the Models page
  const imagesFix = fixableOnModelsPage(status?.features?.images)
  const engineDetail = imagesFix || notApproved ? featureReason(status?.features, 'images') : engineProblem(engine)
  const sdModelName = useImageModelName(status)

  // Qwen and the image model never run at once: while an image job holds the memory, the
  // helper queues right behind it ("Danach verbessern") and says so, visibly, not in a tooltip
  const imageTracked = studio.jobs.find((t) => t.job.state === 'druckt' || t.job.state === 'laedt_modell') ?? null
  const imageBusy = status?.workbench === 'bild' || !!imageTracked
  // "small model may run alongside": the small helper model writes even while the image job runs
  const helperParallel = status?.helper?.prompt?.model === 'helfer'
  const queueBehind = imageBusy && !helperParallel
  const imageLeft = imageTracked ? jobProgress(imageTracked.job, imageTracked.at, Date.now()).remaining : null
  const helperQueued = helperRunning && helper.phase === 'waiting' && imageBusy
  const queuedEta =
    helper.waitSeconds != null && helper.waitAt
      ? clockAt(helper.waitSeconds - (Date.now() - helper.waitAt) / 1000)
      : imageLeft != null
        ? clockAt(imageLeft)
        : null
  const helperStatus = helperRunning
    ? helper.phase === 'writing'
      ? helper.helperModel
        ? t(helper.parallel ? 'image.mode.composer.helperWritingParallel' : 'image.mode.composer.helperWriting', {
            model: helper.helperModel,
          })
        : t('image.mode.composer.qwenWriting')
      : helper.phase === 'loading'
        ? loadingText(Math.max(0, Math.round((helperNow - (helper.loadingAt ?? helperNow)) / 1000)), {
            helper: helper.helperModel,
            name: chatModelName(studio.status),
          })
        : helperQueued
          ? t(queuedEta ? 'image.mode.composer.queuedBehindAt' : 'image.mode.composer.queuedBehind', {
              sheet: imageTracked?.job.sheet ?? t('image.mode.composer.theImageJob'),
              time: queuedEta,
            })
          : helper.note || t('image.mode.composer.preparing')
    : null
  const showHelperReason = queueBehind && !helperRunning && !chatHelperBusy && !offline && !!draft.prompt.trim()

  // a quiet label shows the choice at chip size; the real select sits on top, invisible,
  // so the native picker (and iOS's 16px rule) still applies
  const sizeSelect = (
    <div className="chip-select">
      <span className="chip-select__label" aria-hidden>
        {draft.width === draft.height ? <Square {...CHIP_ICON} /> : draft.width > draft.height ? <RectangleHorizontal {...CHIP_ICON} /> : <RectangleVertical {...CHIP_ICON} />}
        {size?.label ?? t('image.mode.composer.size')}
      </span>
      <ChevronDown width={14} height={14} aria-hidden className="chip-select__chev" />
      <label htmlFor="image-size" className="sr-only">
        {t('image.mode.composer.size')}
      </label>
      <select
        id="image-size"
        value={sizeValue}
        onChange={(e) => {
          const [w, h] = e.target.value.split('x').map(Number)
          setDraft({ width: w, height: h })
        }}
      >
        {SIZES.map((s) => (
          <option key={`${s.w}x${s.h}`} value={`${s.w}x${s.h}`}>
            {s.label} · {s.w} × {s.h}
          </option>
        ))}
      </select>
    </div>
  )

  const seedInput = (
    <div className="chip-seed">
      <IconButton
        label={t('image.mode.composer.randomSeed')}
        size="sm"
        onClick={() => setDraft({ seed: String(randomSeed()) })}
        className="chip-seed__dice"
      >
        <Dices width={15} height={15} strokeWidth={1.75} aria-hidden />
      </IconButton>
      <label htmlFor="image-seed" className="sr-only">
        {t('image.mode.composer.seed')}
      </label>
      <input
        id="image-seed"
        className="chip-seed__input"
        inputMode="numeric"
        autoComplete="off"
        placeholder={t('image.mode.composer.seedPlaceholder')}
        value={draft.seed}
        aria-describedby="image-seed-note"
        onChange={(e) => {
          setSeedDropped(/[^\d]/.test(e.target.value))
          setDraft({ seed: e.target.value.replace(/[^\d]/g, '').slice(0, 10) })
        }}
      />
      {draft.seed && (
        <IconButton label={t('image.mode.composer.clearSeed')} size="sm" onClick={() => setDraft({ seed: '' })} className="chip-seed__clear">
          <X width={13} height={13} aria-hidden />
        </IconButton>
      )}
    </div>
  )

  // stable-diffusion.cpp (Windows/Linux): the chosen model and its own steps, not the Mac's fixed ones
  const sdcpp = engine?.id === 'sdcpp'

  const hint = [
    native?.label ?? (sdcpp ? ((byPhoto && status?.features?.images?.changes?.referenz?.name) || (sdModelName ?? engineName)) : IMAGE_MODEL),
    native ? null : t(variants === 4 ? 'image.mode.composer.timeFour' : 'image.mode.composer.time', { time: approx(est * variants) }),
    draft.vorlage && (fromPhoto ? t('image.mode.composer.fromPhoto') : t('image.mode.composer.photoAsReference')),
    draft.seed && t('image.mode.composer.seedSummary', { seed: draft.seed }),
  ].filter(Boolean).join(' · ')

  return (
    <div className="composer-wrap composer-wrap--image" ref={wrapRef} hidden={firstRun && imagesFix}>
      {target && (!native || draft.vorlage || draft.prompt.length > 3000) && (
        <p className="composer-warn" role="alert">{t(draft.vorlage ? 'creative.image.nativePhoto' : 'models.workspace.nativeLimit')}</p>
      )}
      {listError && (
        <div className="composer-warn" role="status">
          <p className="composer-warn__text">{t('creative.image.listFailed', { reason: listError })}</p>
          <button type="button" className="link-btn composer-warn__more" onClick={() => setListTry(n => n + 1)}>{t('creative.image.listRetry')}</button>
        </div>
      )}
      {engineDown && (
        <div className="composer-warn" role="status">
          <p className="composer-warn__text" title={engineDetail ?? undefined}>
            {!imagesFix && !notApproved && <><strong>{t('image.mode.composer.engineNotReady', { engine: engineName ?? t('image.mode.composer.imageEngine') })}</strong>{' '}
            {t('image.mode.composer.jobsWait')}{' '}</>}
            <span className="composer-warn__detail">{engineDetail}</span>
          </p>
          {imagesFix && (
            <button type="button" className="link-btn composer-warn__more" onClick={() => openModelsPage('image')}>
              {t('platform.section.openModels')}
            </button>
          )}
          <button type="button" className="link-btn composer-warn__more" aria-label={t('image.mode.composer.engineDetails')} onClick={openEngineSettings}>
            {t('image.mode.composer.details')}
          </button>
        </div>
      )}
      {submitError && (
        <div className="composer-error">
          <ErrorNote>{submitError}</ErrorNote>
        </div>
      )}
      {draftHelper && helper.error && (
        <div className="composer-error">
          <ErrorNote>{helper.error}</ErrorNote>
        </div>
      )}
      {helperStatus && (
        <p className={cx('composer-info', helperQueued ? 'composer-info--wait' : 'composer-info--accent')} id="helper-status" role="status">
          {helperQueued ? <Clock width={13} height={13} aria-hidden className="composer-info__icon" /> : <Spinner size={13} />}
          <span>{helperStatus}</span>
        </p>
      )}
      {showHelperReason && (
        <p className="composer-info" id="helper-busy-note">
          <Clock width={13} height={13} aria-hidden className="composer-info__icon" />
          <span>
            {imageLeft != null && imageLeft > 0
              ? imageTracked?.job.sheet
                ? t('image.mode.composer.imageModelBusySheetUntil', { sheet: imageTracked.job.sheet, time: clockAt(imageLeft) })
                : t('image.mode.composer.imageModelBusyUntil', { time: clockAt(imageLeft) })
              : imageTracked?.job.sheet
                ? t('image.mode.composer.imageModelBusySheet', { sheet: imageTracked.job.sheet })
                : t('image.mode.composer.imageModelBusy')}
          </span>
        </p>
      )}
      {chatHelperBusy && draft.prompt.trim() && !offline && (
        <p className="composer-info" id="helper-busy-note">
          {t('image.mode.composer.chatHelperBusy')}
        </p>
      )}
      {/* live region stays mounted (an inserted, pre-filled region is often not read); only its text changes */}
      <p className="sr-only" id="history-status" role="status">
        {browse
          ? t('image.mode.composer.historyStatus', { n: browse.index + 1, total: history.length })
          : ''}
      </p>
      {browse && (
        <p className="composer-info" aria-hidden>
          <History width={13} height={13} aria-hidden />
          {t('image.mode.composer.historyLine', { n: browse.index + 1, total: history.length })}
          <span className="composer-info__keys">{t('image.mode.composer.historyKeys')}</span>
        </p>
      )}
      {draftHelper && !helper.running && helper.previous && (
        <p className="composer-info">
          <button type="button" className="link-btn link-btn--muted" onClick={() => {
            remember(draft.prompt)
            studio.restorePreviousPrompt()
          }}>
            <RotateCcw width={13} height={13} aria-hidden /> {t('image.mode.composer.restoreIdea')}
          </button>
        </p>
      )}
      <form
        ref={formRef}
        className={cx('composer composer--image', offline && 'is-disabled', dragging && 'is-dropping')}
        onSubmit={(e) => {
          e.preventDefault()
          generate()
        }}
        onDragOver={(e) => {
          if (![...e.dataTransfer.items].some((i) => i.kind === 'file')) return
          e.preventDefault()
          e.dataTransfer.dropEffect = 'copy'
          setDragging(true)
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false)
        }}
        onDrop={(e) => {
          setDragging(false)
          if (!e.dataTransfer.types.includes('Files')) return
          // always: otherwise the browser opens a dropped PDF or ZIP and Studio leaves the tab
          e.preventDefault()
          const f = [...e.dataTransfer.files].find((x) => x.type.startsWith('image/') || /\.(heic|heif)$/i.test(x.name))
          if (!f) {
            photo.fail(t('image.mode.composer.notAnImage'))
            return
          }
          if (!offline) void photo.upload(f)
        }}
      >
        <VorlageCard
          vorlage={draft.vorlage}
          busyName={photo.busy}
          error={photo.error}
          onCancel={photo.cancel}
          onDismissError={photo.clearError}
        />
        {figurePhoto && draft.vorlage?.rolle !== 'referenz' && <PhotoModel missingOnly />}
        <label htmlFor="image-prompt" className="sr-only">
          {t('image.mode.composer.promptLabel')}
        </label>
        <textarea
          id="image-prompt"
          ref={promptRef}
          className={cx('composer__input', helperRunning && 'is-streaming')}
          rows={2}
          value={draft.prompt}
          readOnly={helperRunning}
          aria-busy={helperRunning}
          aria-describedby={helperStatus ? 'helper-status' : browse ? 'history-status' : 'prompt-keys'}
          {...englishFieldProps(draft.prompt)}
          onKeyDown={onPromptKey}
          onPaste={(e) => {
            const file = [...e.clipboardData.files].find((f) => f.type.startsWith('image/'))
            if (!file || native) return
            e.preventDefault()
            void photo.upload(file)
          }}
          onSelect={(e) => {
            caret.current = e.currentTarget.selectionStart
          }}
          onBlur={(e) => {
            caret.current = e.currentTarget.selectionStart
          }}
          placeholder={
            offline
              ? t('image.mode.composer.placeholderOffline')
              : compact
                ? t('image.mode.composer.placeholderCompact')
                : t('image.mode.composer.placeholder')
          }
          onChange={(e) => setDraft({ prompt: e.target.value })}
          disabled={offline}
        />

        <span id="prompt-keys" className="sr-only">
          {t('image.mode.composer.promptKeys')}
        </span>
        {showOptions && (
          <div className="composer__opts image-more" id="image-options" role="group" aria-label={t('image.mode.composer.more')}>
            {(models.length > 0 || target) && (
              <div className="image-more__row">
                <label className="image-more__name" htmlFor="image-model">{t('models.workspace.imageModel')}</label>
                <select id="image-model" className="input image-more__field" value={target} onChange={event => { setTarget(event.target.value); setApproved('') }}>
                  <option value="">{IMAGE_MODEL}</option>
                  {models.map(m => <option key={m.name} value={m.name}>{m.label}</option>)}
                </select>
                <p className="image-more__note">{t('image.mode.composer.modelNote')}</p>
              </div>
            )}
            <div className="image-more__row">
              <span className="image-more__name" aria-hidden>{t('image.mode.composer.seed')}</span>
              {seedInput}
              <p className="image-more__note" id="image-seed-note">
                {seedDropped && <strong className="composer__opts-warn">{t('image.mode.composer.digitsOnly')}</strong>}
                {t('image.mode.composer.seedNote')}
              </p>
            </div>
          </div>
        )}
        {native && (
          <label className="image-more__consent">
            <input type="checkbox" checked={approved === native.sha256} onChange={e => setApproved(e.target.checked ? native.sha256 : '')}/>
            {native.license} · {t('models.workspace.agree')}
          </label>
        )}

        <div className="composer__bar composer__bar--image" ref={barRef}>
          <MenuButton label={t('image.mode.composer.add')} title={t('image.mode.composer.addTitle')} className={cx('chip chip--icon', (draft.vorlage || (compact && (activeStyles.length > 0 || variants === 4))) && 'is-on')} placement="up" items={plusItems} disabled={offline || helperRunning}>
            <Plus width={16} height={16} strokeWidth={1.75} aria-hidden />
          </MenuButton>
          <FilePicker picker={photoPicker} accept={PHOTO_ACCEPT} onFiles={([file]) => void photo.upload(file)} />
          {sizeSelect}
          {!compact && <MenuButton
            label={styleText}
            title={activeStyles.length ? t('image.mode.composer.stylesActiveTitle', { styles: activeStyles.map(styleLabel).join(', ') }) : t('image.mode.composer.stylesTitle')}
            className={cx('chip chip--menu', activeStyles.length > 0 && 'is-on')}
            items={styleItems}
            placement="up"
            multi
            disabled={helperRunning || offline}
          >
            <Palette {...CHIP_ICON} />
            <span className="chip-label">{activeStyles.length === 1 ? styleLabel(activeStyles[0]) : t('image.mode.composer.style')}</span>
            {activeStyles.length > 1 && <span className="chip-count">{activeStyles.length}</span>}
            <ChevronDown width={13} height={13} aria-hidden className="chip__chev" />
          </MenuButton>}
          {!native && !compact && (
            <ChipMenu
              icon={<Grid2x2 {...CHIP_ICON} />}
              text={t(variants === 4 ? 'image.mode.composer.fourImages' : 'image.mode.composer.oneImage')}
              label={t('image.mode.composer.countLabel', { count: variants })}
              items={countItems}
              on={variants === 4}
            />
          )}
          {helperRunning ? (
            <button type="button" className="chip is-on" onClick={studio.cancelPromptHelper} aria-label={t('image.mode.composer.cancelImprove')}>
              <Square width={11} height={11} fill="currentColor" aria-hidden />
              <span className="chip-label">{t('image.mode.composer.cancel')}</span>
            </button>
          ) : draft.prompt.trim() && !offline ? (
            <button
              type="button"
              className="chip"
              disabled={chatHelperBusy}
              onClick={async () => {
                // the arrow key brings back what the helper replaces, also after a reload
                if (await studio.runPromptHelper(draft.prompt, 'draft')) remember(draft.prompt)
              }}
              title={
                chatHelperBusy
                  ? t('image.mode.composer.titleChatBusy')
                  : queueBehind
                    ? t('image.mode.composer.titleQueue')
                    : imageBusy
                      ? t('image.mode.composer.titleParallel')
                      : t('image.mode.composer.titleImprove')
              }
              aria-label={queueBehind && !chatHelperBusy ? t('image.mode.composer.improveAfter') : t('image.mode.composer.improve')}
              aria-describedby={chatHelperBusy || showHelperReason ? 'helper-busy-note' : undefined}
            >
              {chatHelperBusy ? (
                <Spinner size={14} />
              ) : queueBehind ? (
                <Clock width={15} height={15} strokeWidth={1.75} aria-hidden />
              ) : (
                <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />
              )}
              <span className="chip-label chip-label--roomy">{queueBehind && !chatHelperBusy ? t('image.mode.composer.improveAfter') : t('image.mode.composer.improve')}</span>
              <span className="chip-label chip-label--tight">{queueBehind && !chatHelperBusy ? t('image.mode.composer.improveAfter') : t('image.mode.composer.improveShort')}</span>
            </button>
          ) : null}
          <span className="composer__gap" />
          <DictateChip
            inputRef={promptRef}
            onInsert={(change) => setDraft({ prompt: change(promptRef.current?.value ?? '') })}
            disabled={helperRunning}
            label={t('image.mode.composer.dictate')}
          />
          {compact ? (
            <button
              type="submit"
              className="send"
              aria-label={t('image.mode.composer.generate')}
              title={t('image.mode.composer.generate')}
              disabled={!canGenerate}
            >
              {slow ? <Spinner size={16} /> : <ArrowUp width={18} height={18} aria-hidden strokeWidth={2.25} />}
            </button>
          ) : (
            <button type="submit" className="btn btn--primary composer__go" disabled={!canGenerate}>
              <span className="composer__go-label">
                {slow ? <Spinner size={15} /> : null}
                {variants === 4 ? t('image.mode.composer.generateFour') : t('image.mode.composer.generate')}
              </span>
              <span className="btn__kbd" aria-hidden>
                <Kbd>{modKey()}</Kbd>
                <Kbd>↵</Kbd>
              </span>
            </button>
          )}
        </div>
      </form>
      <p className="composer-hint">
        {hint}
        <button type="button" className="link-btn link-btn--muted image-more__toggle" aria-expanded={showOptions} aria-controls={showOptions ? 'image-options' : undefined} onClick={() => setShowOptions((v) => !v)}>
          {t(showOptions ? 'image.mode.composer.less' : 'image.mode.composer.more')}
          <ChevronDown width={13} height={13} aria-hidden className={cx('image-more__chev', showOptions && 'is-open')} />
        </button>
      </p>
      <FigurenDialog open={figurenOpen} onClose={() => setFigurenOpen(false)} />
      {firstRun && (
        <div className="suggest-row" aria-label={t('image.mode.ideas.label')}>
          {ideas().map((idea) => (
            <button
              key={idea.label}
              type="button"
              className="suggest"
              title={idea.text}
              onClick={() => {
                setDraft({ prompt: idea.text })
                studio.requestPromptFocus()
              }}
            >
              {idea.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
