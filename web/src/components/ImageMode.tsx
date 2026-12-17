import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { ArrowUp, Check, ChevronDown, Clock, Dices, History, ImageOff, ImagePlus, Layers, Menu, Palette, RotateCcw, SlidersHorizontal, Square, Star, WandSparkles, X } from 'lucide-react'
import type { Job, StudioImage } from '../api/types'
import { imageThumbUrl } from '../api/client'
import { FinalDeclined, errorText, useStudio, type TrackedJob } from '../state/studio'
import type { StreamState } from '../state/chats'
import {
  MODEL_LABEL,
  PRESET_LABEL,
  PRESET_STEPS,
  REFINE,
  SIZES,
  approx,
  artLabel,
  chatDate,
  strengthText,
  engineName as engineNameOf,
  engineProblem,
  expectedKind,
  expectedSeconds,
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
import { MenuButton, type MenuEntry } from './ChatExtras'
import { ModelPill } from './ModelPill'
import { FailedTile, QueueBlock, RunningTile } from './Jobs'
import { FigurenChip, FigurenDialog, GallerySearch, PhotoChip, TrashView, VorlageCard, usePhotoUpload, variantLabel } from './ImageExtras'
import { SelectionBar, TileMenu, useBulkActions, type MenuTarget } from './GalleryTools'
import { ProjektTag, useActiveProjekt } from './Projects'
import { isTypingTarget } from './Controls'
import { DictateChip } from './Dictation'
import { nextSelection } from '../lib/palette'
import { orphanBreak } from '../lib/gridRows'
import { ErrorNote, IconButton, Kbd, PHONE_QUERY, Segmented, Spinner, cx, modKey, openEngineSettings, useMediaQuery, useNow, useToastClearance } from './ui'
import { t, tDynamic, useLang, useT } from '../i18n'
import { featureReason, fixableOnModelsPage, isMacUI } from '../lib/platform'
import { openModelsPage, useImageModelName } from '../state/models'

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
/** Failed jobs stay in the feed for a day (or until dismissed), so a Final that failed overnight is still there. */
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

export function ImageMode({ active, filter, stream, onOpenImage, showMenuButton, drawerOpen, onOpenDrawer, onNewImage, onUsePrompt }: Props) {
  const t = useT()
  const lang = useLang()
  const { gallery, jobs, view, trash } = useStudio()
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  const anchor = useRef<string | null>(null)
  const order = useRef<string[]>([])
  const [menu, setMenu] = useState<MenuTarget | null>(null)
  const [selectNote, setSelectNote] = useState('')
  const clearSelection = () => {
    anchor.current = null
    setSelected((s) => (s.size ? new Set() : s))
  }
  // another view, another search or leaving Image mode: the selection ends
  useEffect(() => {
    anchor.current = null
    setSelected((s) => (s.size ? new Set() : s))
    setMenu(null)
  }, [filter, view.q, active])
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

  // Esc ends the selection, ⌫ moves it to the trash (with undo), ⌘A selects every loaded image
  const bulk = useBulkActions()
  const bulkRef = useRef(bulk)
  bulkRef.current = bulk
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
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'a') {
        if (!order.current.length) return
        e.preventDefault()
        setSelected(new Set(order.current))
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
  // "All images": the stacked count (drafts under their Final are no tiles), like the grid and the viewer
  const viewCount = filter === 'alle' ? (gallery.counts?.gestapelt ?? gallery.counts?.alle) : gallery.counts?.[filter]
  const count = filter === 'papierkorb' ? (trash.loaded ? trash.items.length : null) : searching ? gallery.total : (viewCount ?? gallery.total)
  // first run: nothing made, nothing in progress. The composer sits in the middle with the invitation.
  const firstRun =
    gallery.loaded &&
    filter === 'alle' &&
    !searching &&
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
        <h1 className="pane-head__title">
          {searching ? t(`image.mode.search.${filter}`) : t(`image.mode.filter.${filter}`)}
          {count != null && (count > 0 || searching) && (
            <span className="pane-head__count">
              <span className="sr-only">: </span>
              {integer(count)}
            </span>
          )}
        </h1>
        <ProjektTag projekt={projekt} />
        {!compact && <GallerySearch />}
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
          allCount={order.current.length}
          onSelectAll={() => setSelected(new Set(order.current))}
          onClear={() => {
            clearSelection()
            // the bar goes away: keep keyboard focus in the gallery
            requestAnimationFrame(() => document.querySelector<HTMLElement>('.feed [data-image-id]')?.focus({ preventScroll: true }))
          }}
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
          onTrashed={focusAfter}
        />
      )}
      <p className="sr-only" role="status">
        {selectNote}
      </p>
    </main>
  )
}

/* ---------- feed ---------- */

type Item =
  /** under: the input picture its running tile showed (draft of a Final): the result fades in over it. */
  | { kind: 'image'; key: string; img: StudioImage; fresh: boolean; under?: string }
  | { kind: 'running'; key: string; tracked: TrackedJob }
  | { kind: 'failed'; key: string; job: Job }

type Waiting = { tracked: TrackedJob; position: number }

/**
 * "Now" block at the top of Today: the running job as the one image-shaped tile, waiting jobs
 * beside it as compact rows in queue order. Without a queue the running tile sits in the grid.
 */
type Now = { running: Item[]; waiting: Waiting[] }

type Group = { key: string; label: string; items: Item[]; now?: Now }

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

  const dismiss = (id: string) =>
    setDismissed((d) => {
      const next = [...d.filter((x) => x !== id), id].slice(-100)
      try {
        localStorage.setItem(DISMISSED_KEY, JSON.stringify(next))
      } catch {
        /* ignore */
      }
      return next
    })

  // jobs show where their image will land: All images and their preset view, not in Favorites or a search
  const searching = !!view.q.trim()
  const matches = (preset: string) => !searching && (filter === 'alle' || preset === filter)
  // the server filtered and searched; variants of one group read 1, 2, 3, 4 from left to right
  const list = useMemo(() => orderGroups(gallery.images), [gallery.images])

  const groups = useMemo(() => {
    const byJob = new Map<string, StudioImage>()
    for (const img of gallery.images) if (img.job_id) byJob.set(img.job_id, img)

    const active = jobs.filter((t) => isActive(t.job))
    // the server's queue order (drag, "Next", "Later" last) over every waiting job, whatever the view shows
    const queue = active.filter((t) => t.job.state === 'wartet').sort((a, b) => queueCompare(a.job, b.job))
    const waiting: Waiting[] = queue
      .map((t, i) => ({ tracked: t, position: i + 1 }))
      .filter((w) => matches(w.tracked.job.preset))
    const since = Date.now() - FAILED_WINDOW_MS
    const failed = jobs
      .filter(
        (t) =>
          t.job.state === 'fehler' &&
          matches(t.job.preset) &&
          !dismissed.includes(t.job.id) &&
          (parseDate(t.job.finished_at ?? t.job.created_at)?.getTime() ?? 0) >= since,
      )
      .sort((a, b) => ((a.job.finished_at ?? a.job.created_at) < (b.job.finished_at ?? b.job.created_at) ? 1 : -1))

    const inSlot = new Set<string>()
    // the running job (oldest first if there were ever two); a result that arrived before the
    // job's own "done" already shows in its place
    const running: Item[] = active
      .filter((t) => t.job.state !== 'wartet' && matches(t.job.preset))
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
    const failedItems: Item[] = failed.map((t) => ({ kind: 'failed', key: t.job.id, job: t.job }))
    const now: Now | undefined = waiting.length ? { running: runningTiles, waiting } : undefined
    // in the grid, newest first: the running tile (when there is no queue), arrived results, failures
    const head: Item[] = [...(now ? [] : runningTiles), ...arrived, ...failedItems]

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
    if (head.length || now) {
      const today = dayKey(new Date().toISOString())
      if (out[0]?.key === today) {
        out[0].items.unshift(...head)
        out[0].now = now
      } else out.unshift({ key: today, label: t('common.time.today'), items: head, now })
    }
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list, gallery.images, jobs, dismissed, filter, lang])

  // the order the tiles appear in, for ⇧-click ranges and ⌘A
  selection.order.current = groups.flatMap((g) => g.items.flatMap((i) => (i.kind === 'image' ? [i.img.id] : [])))

  const signature = groups
    .map((g) => `${g.now ? `${g.now.running.map((i) => i.key).join(',')}/${g.now.waiting.length}:` : ''}${g.items.map((i) => i.key).join(',')}`)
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
    (n, g) => n + g.items.filter((i) => i.kind !== 'image').length + (g.now ? g.now.running.length + g.now.waiting.length : 0),
    0,
  )
  const initialLoading = !gallery.loaded && !gallery.error && connection !== 'offline'
  const loadFailed = !gallery.loaded && (!!gallery.error || connection === 'offline')
  const filterEmpty =
    gallery.loaded && (filter !== 'alle' || searching || !!view.projekt) && list.length === 0 && !gallery.nextCursor && pendingCount === 0
  const { projekt } = useActiveProjekt()
  const inProject = !!projekt && filter === 'alle' && !searching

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
                : filter === 'final'
                  ? t('image.mode.feed.emptyFinalTitle')
                  : filter === 'favoriten'
                    ? t('image.mode.feed.emptyFavoritesTitle')
                    : (gallery.counts?.final ?? 0) > 0
                      ? t('image.mode.feed.noDraftsTitle')
                      : t('image.mode.feed.emptyDraftsTitle')}
            </h2>
            <p className="feed-empty__text">
              {inProject
                ? projekt.stil
                  ? t('image.mode.feed.emptyProjectStyleText')
                  : t('image.mode.feed.emptyProjectText')
                : searching
                ? t('image.mode.feed.emptySearchText')
                : filter === 'final'
                  ? t('image.mode.feed.emptyFinalText', {
                      time: approx(expectedKind('final-verfeinern', studio.draft.width, studio.draft.height, studio.status)),
                    })
                  : filter === 'favoriten'
                    ? t('image.mode.feed.emptyFavoritesText')
                    : (gallery.counts?.final ?? 0) > 0
                      ? t('image.mode.feed.allFinalsText')
                      : t('image.mode.feed.emptyDraftsText')}
            </p>
            {inProject && (
              <button type="button" className="btn btn--secondary btn--sm feed-empty__action" onClick={() => studio.setView({ projekt: null })}>
                {t('image.mode.feed.showAllProjects')}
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
                      <FeedItem key={item.key} item={item} onOpenImage={onOpenImage} onDismiss={dismiss} selection={selection} />
                    ))}
                  </ul>
                )}
                <QueueBlock waiting={g.now.waiting} open={queueOpen} onToggle={() => setQueueOpen((o) => !o)} />
              </div>
            )}
            {g.items.length > 0 && (
              <FeedGrid items={g.items}>
                {(item) => <FeedItem key={item.key} item={item} onOpenImage={onOpenImage} onDismiss={dismiss} selection={selection} />}
              </FeedGrid>
            )}
          </section>
        ))}

        <div ref={sentinel} className="feed__more">
          {gallery.loaded && gallery.loading && <Spinner size={18} label={t('image.mode.feed.loadingMore')} />}
          {gallery.loaded && gallery.error && (
            <ErrorNote onRetry={loadMoreImages}>{t('image.mode.feed.moreFailed', { error: gallery.error })}</ErrorNote>
          )}
          {gallery.nextCursor && !gallery.loading && !gallery.error && (
            <button type="button" className="btn btn--secondary btn--sm" onClick={loadMoreImages}>
              {t('image.mode.feed.loadMore')}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

/** Aspect ratio of a feed item (image, running or failed job). */
function itemRatio(item: Item) {
  const w = item.kind === 'image' ? item.img.width : item.kind === 'failed' ? item.job.width : item.tracked.job.width
  const h = item.kind === 'image' ? item.img.height : item.kind === 'failed' ? item.job.height : item.tracked.job.height
  return ratio(w, h)
}

/**
 * The justified rows of one day. No orphan in the last row: when one image would sit there
 * alone, a zero-height break moves the tile before it down (see lib/gridRows).
 */
function FeedGrid({ items, children }: { items: Item[]; children: (item: Item) => ReactNode }) {
  const ref = useRef<HTMLUListElement>(null)
  const [width, setWidth] = useState(0)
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
  const ratios = items.map(itemRatio).join(',')
  const breakAt = useMemo(() => {
    const el = ref.current
    if (!el || !width) return null
    const cs = getComputedStyle(el)
    const basis = parseFloat(cs.getPropertyValue('--tile-basis')) || 200
    const gap = parseFloat(cs.columnGap) || 12
    const index = orphanBreak(
      ratios.split(',').map((r) => Number(r) * basis),
      gap,
      width,
    )
    return index == null ? null : (items[index]?.key ?? null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [width, ratios])
  return (
    <ul className="feed__grid" ref={ref}>
      {items.map((item) =>
        item.key === breakAt ? (
          <Fragment key={item.key}>
            <li className="feed__break" aria-hidden />
            {children(item)}
          </Fragment>
        ) : (
          children(item)
        ),
      )}
    </ul>
  )
}

function FeedItem({
  item,
  onOpenImage,
  onDismiss,
  selection,
}: {
  item: Item
  onOpenImage: (img: StudioImage, from?: DOMRect) => void
  onDismiss: (id: string) => void
  selection: Selection
}) {
  const w = item.kind === 'image' ? item.img.width : item.kind === 'failed' ? item.job.width : item.tracked.job.width
  const h = item.kind === 'image' ? item.img.height : item.kind === 'failed' ? item.job.height : item.tracked.job.height
  return (
    <li
      data-key={item.key}
      data-job-id={item.kind !== 'image' ? item.key : undefined}
      className={cx('feed__item', `feed__item--${item.kind}`)}
      style={{ '--ar': ratio(w, h) } as CSSProperties}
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
      {item.kind === 'failed' && <FailedTile job={item.job} onDismiss={() => onDismiss(item.job.id)} />}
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
  const ref = useRef<HTMLImageElement>(null)
  const art = artLabel(img.art, img.upscale)
  const variant = variantLabel(img)
  // cached thumbnails are complete before the first paint: no fade for them
  useLayoutEffect(() => {
    const el = ref.current
    if (el?.complete && el.naturalWidth > 0) setLoaded(true)
  }, [])
  return (
    <button
      type="button"
      className={cx(
        'tile tile--image',
        fresh && 'is-fresh',
        under && 'has-under',
        loaded && 'is-loaded',
        missing && 'is-missing',
        img.draft && 'is-pair',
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
      {under && <img className="tile__under" src={under} alt="" aria-hidden decoding="async" />}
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
        {PRESET_LABEL[img.preset]} {img.sheet ?? ''}
        {art ? `, ${art}` : ''}
        {variant ? t('image.mode.tile.variant', { variant }) : ''}
        {img.favorit ? t('image.mode.tile.favorite') : ''}
        {img.draft ? t('image.mode.tile.withDraft', { sheet: img.draft.sheet ?? '' }) : ''}:{' '}
        <span lang={promptLang(img.prompt) ?? undefined}>{shortPrompt(img.prompt, 80)}</span>
        {missing ? t('image.mode.tile.imageFileMissing') : ''}
      </span>
      <span className="tile__meta" aria-hidden>
        {img.preset === 'final' && <span className="tag tag--final">{PRESET_LABEL.final}</span>}
        {art && <span className="tag tag--art">{art}</span>}
        {variant && <span className="tag tag--variant">{variant}</span>}
        {img.sheet && <span className="tag tag--sheet">{img.sheet}</span>}
      </span>
      {(img.favorit || img.draft) && (
        <span className="tile__flags" aria-hidden>
          {img.draft && (
            <span className="tile__flag" title={t('image.mode.tile.onDraft', { sheet: img.draft.sheet ?? '' })}>
              <Layers width={13} height={13} strokeWidth={2} />
            </span>
          )}
          {img.favorit && (
            <span className="tile__flag tile__flag--fav">
              <Star width={13} height={13} strokeWidth={2} />
            </span>
          )}
        </span>
      )}
      <span className="tile__caption" aria-hidden>
        <span className="tile__caption-text">{img.prompt}</span>
      </span>
    </button>
  )
}

function FeedEmpty() {
  const t = useT()
  const { status, draft } = useStudio()
  const est = expectedSeconds('entwurf', draft.width, draft.height, status)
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
  const [submitting, setSubmitting] = useState(false)
  // prompt history: what this browser sent, then the gallery's prompts; ↑ in the field walks back
  const [stored, setStored] = useState<string[]>(loadHistory)
  // edits carry a wrapped instruction as prompt ("Change … Keep everything else …"): not worth recalling
  const history = useMemo(
    () => mergeHistory(stored, gallery.images.filter((i) => !i.art || i.art === 'text' || i.art === 'vorlage').map((i) => i.prompt)),
    [stored, gallery.images],
  )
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
  useToastClearance(wrapRef, active, firstRun)
  const barRef = useRef<HTMLDivElement>(null)
  // The bar is one row as long as it can be. When its controls would overflow (phone, split
  // view, 200 % zoom) it folds step by step (`data-tight`: times, chip labels, ⌘↵); still too
  // wide, it wraps (`data-wrap`, not observed: no loop). Nothing ever sits outside the composer.
  useLayoutEffect(() => {
    const bar = barRef.current
    if (!bar) return
    const check = () => {
      const was = bar.hasAttribute('data-tight')
      // measure the unfolded row (synchronous: no paint in between)
      bar.removeAttribute('data-wrap')
      if (was) bar.removeAttribute('data-tight')
      const tight = bar.scrollWidth > bar.clientWidth + 1
      if (tight) bar.setAttribute('data-tight', '')
      if (tight && bar.scrollWidth > bar.clientWidth + 1) bar.setAttribute('data-wrap', '')
    }
    check()
    // next frame, not inside the observer: wrapping changes the bar's height (ResizeObserver loop)
    let frame = 0
    const resize = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(check)
    })
    resize.observe(bar)
    // chips change (recording pill, seed summary, helper running): measure again
    const mutate = new MutationObserver(check)
    mutate.observe(bar, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class'] })
    return () => {
      cancelAnimationFrame(frame)
      resize.disconnect()
      mutate.disconnect()
    }
  }, [])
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

  const offline = connection === 'offline'
  const canGenerate = !!draft.prompt.trim() && !helperRunning && !submitting && !offline && !photo.busy
  // Variants only as drafts: four Finals would be ~17 minutes of full load
  const variants = draft.variants === 4 && draft.preset === 'entwurf' ? 4 : 1

  // optimistic: the waiting tile is already in the feed, so there is no toast here
  const generate = async () => {
    if (!canGenerate) return
    const sent = draft.prompt
    setSubmitting(true)
    setSubmitError(null)
    try {
      await studio.submitDraft()
      setBrowse(null)
      setStored((list) => {
        const next = pushHistory(list, sent)
        saveHistory(next)
        return next
      })
    } catch (err) {
      // "Render the final on battery?" closed without a choice: nothing to report
      if (!(err instanceof FinalDeclined)) setSubmitError(errorText(err))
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
  const estEntwurf = fromPhoto
    ? expectedKind('entwurf-bild', draft.width, draft.height, status)
    : expectedSeconds('entwurf', draft.width, draft.height, status)
  const estFinal = fromPhoto
    ? expectedKind('final-verfeinern', draft.width, draft.height, status)
    : expectedSeconds('final', draft.width, draft.height, status)
  const engine = status?.engine
  const engineDown = !!status && !!engine && !engine.ready
  const engineName = engine ? engineNameOf(engine) : null
  // Windows/Linux: the engine or an image model is not downloaded yet: say so, offer the Models page
  const imagesFix = !isMacUI(status) && fixableOnModelsPage(status?.features?.images)
  const engineDetail = imagesFix ? featureReason(status?.features, 'images') : engineProblem(engine)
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
        {size?.label ?? t('image.mode.composer.size')}
        <span className="chip-select__dims">
          {draft.width} × {draft.height}
        </span>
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

  const optionsSummary = draft.seed ? t('image.mode.composer.seedSummary', { seed: draft.seed }) : ''
  const stepsShown = fromPhoto && draft.preset === 'final' ? REFINE.steps : PRESET_STEPS[draft.preset]
  // stable-diffusion.cpp (Windows/Linux): the chosen model and its own steps, not the Mac's fixed pair
  const sdcpp = engine?.id === 'sdcpp'
  const modelLine = (p: 'entwurf' | 'final') =>
    sdcpp ? (sdModelName ?? engineName ?? '') : t('image.mode.composer.presetTitle', { model: MODEL_LABEL[p], steps: t('common.unit.steps', { count: PRESET_STEPS[p] }) })

  const hint: ReactNode = compact ? (
    <>
      {variants === 4 ? t('image.mode.composer.fourDrafts') : PRESET_LABEL[draft.preset]} · ~{approx((draft.preset === 'final' ? estFinal : estEntwurf) * variants)} · {draft.width} ×{' '}
      {draft.height}
    </>
  ) : (
    <>
      {sdcpp ? (sdModelName ?? engineName) : <>{MODEL_LABEL[draft.preset]} · {t('common.unit.steps', { count: stepsShown })}</>}
      {fromPhoto && draft.vorlage && t('image.mode.composer.fromPhoto', { strength: strengthText(draft.vorlage.staerke) })}
      {draft.vorlage?.rolle === 'referenz' && t('image.mode.composer.photoAsReference')}
      {variants === 4 && t('image.mode.composer.fourVariants', { time: approx(estEntwurf * 4) })}
    </>
  )

  return (
    <div className="composer-wrap composer-wrap--image" ref={wrapRef}>
      {engineDown && (
        <div className="composer-warn" role="status">
          <p className="composer-warn__text" title={engineDetail ?? undefined}>
            <strong>{t('image.mode.composer.engineNotReady', { engine: engineName ?? t('image.mode.composer.imageEngine') })}</strong>{' '}
            {t('image.mode.composer.jobsWait')}{' '}
            <span className="composer-warn__detail">{engineDetail}</span>
          </p>
          {imagesFix && (
            <button type="button" className="link-btn composer-warn__more" onClick={openModelsPage}>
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
          <button type="button" className="link-btn link-btn--muted" onClick={studio.restorePreviousPrompt}>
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
          <div className="composer__opts" id="image-options">
            <div className="composer__opts-row">
              {compact && sizeSelect}
              {seedInput}
              <p className="composer__opts-note" id="image-seed-note">
                {seedDropped && <strong className="composer__opts-warn">{t('image.mode.composer.digitsOnly')}</strong>}
                {t('image.mode.composer.seedNote')}
              </p>
            </div>
          </div>
        )}

        <div className="composer__bar composer__bar--image" ref={barRef}>
          {helperRunning ? (
            <button type="button" className="chip chip--collapse is-on" onClick={studio.cancelPromptHelper} aria-label={t('image.mode.composer.cancelImprove')}>
              <Square width={11} height={11} fill="currentColor" aria-hidden />
              <span className="chip-label">{t('image.mode.composer.cancel')}</span>
            </button>
          ) : (
            <button
              type="button"
              className="chip chip--collapse"
              disabled={!draft.prompt.trim() || offline || chatHelperBusy}
              onClick={() => studio.runPromptHelper(draft.prompt, 'draft')}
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
              aria-describedby={(chatHelperBusy || showHelperReason) && draft.prompt.trim() && !offline ? 'helper-busy-note' : undefined}
            >
              {chatHelperBusy ? (
                <Spinner size={14} />
              ) : queueBehind ? (
                <Clock width={15} height={15} strokeWidth={1.75} aria-hidden />
              ) : (
                <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />
              )}
              <span className="chip-label">
                {queueBehind && !chatHelperBusy ? t('image.mode.composer.improveAfterShort') : t('image.mode.composer.improve')}
              </span>
            </button>
          )}
          <Segmented
            name="preset"
            label={t('image.mode.composer.quality')}
            size="sm"
            value={draft.preset}
            // Final has no variants: leave ×4 off, so it does not come back unnoticed later
            onChange={(v) => setDraft(v === 'final' ? { preset: v, variants: 1 } : { preset: v })}
            options={[
              {
                value: 'entwurf',
                label: (
                  <span title={modelLine('entwurf')}>
                    {t('image.mode.composer.draft')} <span className="seg__inline">~{approx(estEntwurf)}</span>
                  </span>
                ),
              },
              {
                value: 'final',
                label: (
                  <span title={modelLine('final')}>
                    {t('image.mode.composer.final')} <span className="seg__inline">~{approx(estFinal)}</span>
                  </span>
                ),
              },
            ]}
          />
          {!compact && sizeSelect}
          <button
            type="button"
            className={cx('chip chip--count', variants === 4 && 'is-on')}
            aria-pressed={variants === 4}
            aria-label={draft.preset === 'final' ? t('image.mode.composer.variantsFinal') : t('image.mode.composer.variants')}
            title={
              draft.preset === 'final' ? t('image.mode.composer.variantsFinalTitle') : t('image.mode.composer.variantsTitle')
            }
            onClick={() =>
              // in Final mode the chip switches to Draft with four variants (never a dead grey button)
              setDraft(draft.preset === 'final' ? { preset: 'entwurf', variants: 4 } : { variants: draft.variants === 4 ? 1 : 4 })
            }
          >
            ×4
          </button>
          <PhotoChip onFile={(f) => void photo.upload(f)} disabled={offline || !!photo.busy} on={!!draft.vorlage} />
          <FigurenChip onInsert={insertFigure} onEdit={() => setFigurenOpen(true)} />
          <MenuButton
            label={
              activeStyles.length
                ? t('image.mode.composer.stylesActive', { styles: activeStyles.map(styleLabel).join(', ') })
                : t('image.mode.composer.styles')
            }
            title={
              activeStyles.length
                ? t('image.mode.composer.stylesActiveTitle', { styles: activeStyles.map(styleLabel).join(', ') })
                : t('image.mode.composer.stylesTitle')
            }
            className={cx('chip chip--icon', activeStyles.length > 0 && 'is-on')}
            items={styleItems}
            placement="up"
            multi
            disabled={helperRunning || offline}
          >
            <Palette width={15} height={15} strokeWidth={1.75} aria-hidden />
          </MenuButton>
          <DictateChip
            inputRef={promptRef}
            onInsert={(prompt) => setDraft({ prompt })}
            disabled={helperRunning}
            label={t('image.mode.composer.dictate')}
          />
          <button
            type="button"
            className={cx('chip chip--collapse chip--seed', (showOptions || optionsSummary) && 'is-on')}
            aria-expanded={showOptions}
            aria-controls="image-options"
            aria-label={
              compact
                ? t('image.mode.composer.sizeAndSeed')
                : optionsSummary
                  ? t('image.mode.composer.seedLabel', { summary: optionsSummary })
                  : t('image.mode.composer.seed')
            }
            title={optionsSummary || t('image.mode.composer.setSeed')}
            onClick={() => setShowOptions((v) => !v)}
          >
            <SlidersHorizontal width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span className="chip-label">{optionsSummary || t('image.mode.composer.seed')}</span>
            {optionsSummary && <span className="chip__dot" aria-hidden />}
          </button>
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
                {variants === 4 ? t('image.mode.composer.fourDrafts') : t('image.mode.composer.generate')}
              </span>
              <span className="btn__kbd" aria-hidden>
                <Kbd>{modKey()}</Kbd>
                <Kbd>↵</Kbd>
              </span>
            </button>
          )}
        </div>
      </form>
      <p className="composer-hint">{hint}</p>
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
