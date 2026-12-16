import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { ArrowUp, ChevronDown, Dices, ImageOff, ImagePlus, Menu, RotateCcw, SlidersHorizontal, Square, WandSparkles, X } from 'lucide-react'
import type { Job, StudioImage } from '../api/types'
import { imageThumbUrl } from '../api/client'
import { FinalDeclined, errorText, useStudio, type TrackedJob } from '../state/studio'
import type { StreamState } from '../state/chats'
import {
  MODEL_LABEL,
  PRESET_LABEL,
  PRESET_STEPS,
  SIZES,
  approx,
  chatDate,
  engineName as engineNameOf,
  engineProblem,
  expectedSeconds,
  filterImages,
  integer,
  isActive,
  loadingText,
  parseDate,
  randomSeed,
  shortPrompt,
  type GalleryFilter,
} from '../lib/format'
import { ModelPill } from './ModelPill'
import { FailedTile, QueueMore, RunningTile, WaitingRow } from './Jobs'
import { ErrorNote, IconButton, Kbd, MOD, PHONE_QUERY, Segmented, Spinner, cx, openEngineSettings, useMediaQuery, useNow } from './ui'

const FILTER_TITLE: Record<GalleryFilter, string> = { alle: 'Alle Bilder', entwurf: 'Entwürfe', final: 'Finals' }

const IDEAS = [
  { label: 'Leuchtturm im Morgennebel', text: 'Ein Leuchtturm im Morgennebel, ruhige See, Kleinbildfilm' },
  { label: 'Porträt einer alten Fischerin', text: 'Porträt einer alten Fischerin, weiches Fensterlicht' },
  { label: 'Kaffee im Herbstlicht', text: 'Eine Tasse Kaffee auf einem Holztisch im Herbstlicht' },
]

const DISMISSED_KEY = 'studio.dismissedJobs.v1'
/** Failed jobs stay in the feed for a day (or until dismissed), so a Final that failed overnight is still there. */
const FAILED_WINDOW_MS = 24 * 3600e3
/** Longer queues show this many waiting rows, then one row for the rest. */
const QUEUE_SHOWN = 3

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
  /** Shell's "Neues Bild": clears the prompt (with undo) and focuses it. */
  onNewImage: () => void
}

export function ImageMode({ active, filter, stream, onOpenImage, showMenuButton, onOpenDrawer, onNewImage }: Props) {
  const { gallery, status, jobs } = useStudio()
  const compact = useMediaQuery(PHONE_QUERY)
  const total = filter === 'alle' ? (status?.images_total ?? gallery.total) : null
  const known = filter !== 'alle' && !gallery.nextCursor ? filterImages(gallery.images, filter).length : null
  const count = total ?? known
  // first run: nothing made, nothing in progress. The composer sits in the middle with the invitation.
  const firstRun =
    gallery.loaded && filter === 'alle' && gallery.images.length === 0 && !jobs.some((t) => isActive(t.job) || t.job.state === 'fehler')

  return (
    <main className={cx('pane images', firstRun && 'images--empty')} aria-label="Bilder" hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton label="Seitenleiste öffnen" onClick={onOpenDrawer} className="pane-head__menu">
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title">
          {FILTER_TITLE[filter]}
          {count != null && count > 0 && <span className="pane-head__count">{integer(count)}</span>}
        </h1>
        <ModelPill stream={stream} compact={compact} mode="bild" />
        {compact && (
          <IconButton label="Neues Bild" onClick={onNewImage}>
            <ImagePlus width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
      </header>
      <Feed filter={filter} onOpenImage={onOpenImage} firstRun={firstRun} />
      <ImageComposer active={active} compact={compact} firstRun={firstRun} />
    </main>
  )
}

/* ---------- feed ---------- */

type Item =
  | { kind: 'image'; key: string; img: StudioImage; fresh: boolean }
  | { kind: 'running'; key: string; tracked: TrackedJob }
  | { kind: 'failed'; key: string; job: Job }

type Waiting = { tracked: TrackedJob; position: number }

/**
 * "Now" block at the top of Heute: the running job as the one image-shaped tile, waiting jobs
 * beside it as compact rows in queue order. Without a queue the running tile sits in the grid.
 */
type Now = { running: Item[]; waiting: Waiting[] }

type Group = { key: string; label: string; items: Item[]; now?: Now }

function dayKey(s: string) {
  const d = parseDate(s)
  return d ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : 'x'
}

function dayLabel(s: string) {
  const label = chatDate(s)
  return label.startsWith('Heute') ? 'Heute' : label
}

/** Aspect ratio of an image or a job's output, for the justified rows. */
const ratio = (w: number, h: number) => (w > 0 && h > 0 ? w / h : 1216 / 896)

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
}: {
  filter: GalleryFilter
  onOpenImage: (img: StudioImage, from?: DOMRect) => void
  firstRun: boolean
}) {
  const studio = useStudio()
  const { gallery, loadMoreImages, reloadImages, connection, jobs } = studio
  const [dismissed, setDismissed] = useState<string[]>(loadDismissed)
  const [queueOpen, setQueueOpen] = useState(false)
  const sentinel = useRef<HTMLDivElement>(null)
  const feedRef = useRef<HTMLDivElement>(null)
  // jobs seen in progress while this view was open: their images arrive with a reveal
  const seenActive = useRef(new Set<string>())
  for (const t of jobs) if (isActive(t.job)) seenActive.current.add(t.job.id)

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

  const matches = (preset: string) => filter === 'alle' || preset === filter
  const list = filterImages(gallery.images, filter)

  const groups = useMemo(() => {
    const byJob = new Map<string, StudioImage>()
    for (const img of gallery.images) if (img.job_id) byJob.set(img.job_id, img)

    const active = jobs.filter((t) => isActive(t.job))
    // queue order (oldest first) over every waiting job, whatever the view shows
    const queue = active.filter((t) => t.job.state === 'wartet').sort((a, b) => (a.job.created_at < b.job.created_at ? -1 : 1))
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
    // job's own "fertig" already shows in its place
    const running: Item[] = active
      .filter((t) => t.job.state !== 'wartet' && matches(t.job.preset))
      .map((t): Item => {
        const done = byJob.get(t.job.id)
        if (done) {
          inSlot.add(done.id)
          return { kind: 'image', key: t.job.id, img: done, fresh: true }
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
      } else out.unshift({ key: today, label: 'Heute', items: head, now })
    }
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list, gallery.images, jobs, dismissed, filter])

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
  const filterEmpty = gallery.loaded && filter !== 'alle' && list.length === 0 && !gallery.nextCursor && pendingCount === 0

  return (
    <div className="feed-scroll">
      <div className="feed" ref={feedRef}>
        {initialLoading && (
          <ul className="feed__grid feed__grid--loading" aria-busy="true" aria-label="Bilder werden geladen">
            {[1.357, 0.737, 1.357, 1, 1.75, 1.357, 0.737, 1.357].map((ar, i) => (
              <li key={i} style={{ '--ar': ar } as CSSProperties}>
                <div className="tile sk" />
              </li>
            ))}
          </ul>
        )}

        {loadFailed && (
          <div className="feed__state">
            <ErrorNote onRetry={reloadImages}>Bilder nicht geladen. {gallery.error ?? 'Studio-Server nicht erreichbar.'}</ErrorNote>
          </div>
        )}

        {firstRun && <FeedEmpty />}

        {filterEmpty && (
          <div className="feed-empty feed-empty--small">
            <h2 className="feed-empty__title">
              {filter === 'final' ? 'Noch keine Finals' : gallery.images.length > 0 ? 'Keine Entwürfe' : 'Noch keine Entwürfe'}
            </h2>
            <p className="feed-empty__text">
              {filter === 'final'
                ? 'Öffne einen Entwurf und wähle „Als Final rechnen“. Gleicher Prompt, gleicher Seed, 40 Schritte.'
                : gallery.images.length > 0
                  ? 'Alle Bilder hier sind Finals.'
                  : 'Beschreib unten eine Idee und wähle Entwurf.'}
            </p>
          </div>
        )}

        {groups.map((g) => (
          <section key={g.key} className="feed__group" aria-label={g.label}>
            <h2 className="feed__day">{g.label}</h2>
            {g.now && (
              <div className={cx('feed__now', g.now.running.length === 0 && 'feed__now--queue-only')}>
                {g.now.running.length > 0 && (
                  <ul className="feed__now-run">
                    {g.now.running.map((item) => (
                      <FeedItem key={item.key} item={item} onOpenImage={onOpenImage} onDismiss={dismiss} />
                    ))}
                  </ul>
                )}
                <Queue waiting={g.now.waiting} open={queueOpen} onToggle={() => setQueueOpen((o) => !o)} />
              </div>
            )}
            {g.items.length > 0 && (
              <ul className="feed__grid">
                {g.items.map((item) => (
                  <FeedItem key={item.key} item={item} onOpenImage={onOpenImage} onDismiss={dismiss} />
                ))}
              </ul>
            )}
          </section>
        ))}

        <div ref={sentinel} className="feed__more">
          {gallery.loaded && gallery.loading && <Spinner size={18} label="Weitere Bilder werden geladen" />}
          {gallery.loaded && gallery.error && (
            <ErrorNote onRetry={loadMoreImages}>Weitere Bilder nicht geladen. {gallery.error}</ErrorNote>
          )}
          {gallery.nextCursor && !gallery.loading && !gallery.error && (
            <button type="button" className="btn btn--secondary btn--sm" onClick={loadMoreImages}>
              Mehr laden
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

function FeedItem({
  item,
  onOpenImage,
  onDismiss,
}: {
  item: Item
  onOpenImage: (img: StudioImage, from?: DOMRect) => void
  onDismiss: (id: string) => void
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
      {item.kind === 'image' && <ImageTile img={item.img} fresh={item.fresh} onOpen={onOpenImage} />}
      {item.kind === 'running' && <RunningTile tracked={item.tracked} />}
      {item.kind === 'failed' && <FailedTile job={item.job} onDismiss={() => onDismiss(item.job.id)} />}
    </li>
  )
}

/** Waiting jobs as rows, Platz 1 first; a long queue shows the first few and one row for the rest. */
function Queue({ waiting, open, onToggle }: { waiting: Waiting[]; open: boolean; onToggle: () => void }) {
  const collapse = waiting.length > QUEUE_SHOWN + 1
  const shown = collapse && !open ? waiting.slice(0, QUEUE_SHOWN) : waiting
  const hidden = collapse ? waiting.slice(QUEUE_SHOWN) : []
  return (
    <ol className="feed__queue" aria-label="Warteschlange">
      {shown.map((w) => (
        <li key={w.tracked.job.id} data-key={w.tracked.job.id} data-job-id={w.tracked.job.id} className="feed__item feed__item--waiting">
          <WaitingRow tracked={w.tracked} position={w.position} />
        </li>
      ))}
      {collapse && (
        <li className="feed__queue-more">
          <QueueMore hidden={hidden.map((w) => w.tracked)} open={open} onToggle={onToggle} />
        </li>
      )}
    </ol>
  )
}

function ImageTile({
  img,
  fresh,
  onOpen,
}: {
  img: StudioImage
  fresh: boolean
  onOpen: (img: StudioImage, from?: DOMRect) => void
}) {
  const [loaded, setLoaded] = useState(false)
  const [missing, setMissing] = useState(false)
  const ref = useRef<HTMLImageElement>(null)
  // cached thumbnails are complete before the first paint: no fade for them
  useLayoutEffect(() => {
    const el = ref.current
    if (el?.complete && el.naturalWidth > 0) setLoaded(true)
  }, [])
  return (
    <button
      type="button"
      className={cx('tile tile--image', fresh && 'is-fresh', loaded && 'is-loaded', missing && 'is-missing')}
      data-image-id={img.id}
      onClick={() => onOpen(img, ref.current?.getBoundingClientRect())}
    >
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
          Datei fehlt
        </span>
      )}
      <span className="sr-only">
        {PRESET_LABEL[img.preset]} {img.sheet ?? ''}: {shortPrompt(img.prompt, 80)}
        {missing ? ' (Bilddatei fehlt)' : ''}
      </span>
      <span className="tile__meta" aria-hidden>
        {img.preset === 'final' && <span className="tag tag--final">Final</span>}
        {img.sheet && <span className="tag tag--sheet">{img.sheet}</span>}
      </span>
      <span className="tile__caption" aria-hidden>
        <span className="tile__caption-text">{img.prompt}</span>
      </span>
    </button>
  )
}

function FeedEmpty() {
  const { status, draft } = useStudio()
  const est = expectedSeconds('entwurf', draft.width, draft.height, status)
  return (
    <div className="feed-empty">
      <h2 className="feed-empty__title">Dein erstes Bild</h2>
      <p className="feed-empty__text">
        Beschreib unten eine Idee, gern auf Deutsch. „Mit Qwen verbessern“ macht daraus einen genauen Prompt. Ein Entwurf
        dauert etwa {approx(est)}.
      </p>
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
  const studio = useStudio()
  const { draft, setDraft, helper, status, connection } = studio
  const [submitting, setSubmitting] = useState(false)
  const slow = useSlow(submitting)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [showOptions, setShowOptions] = useState(() => !!draft.negative.trim())
  const promptRef = useRef<HTMLTextAreaElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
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

  // "Prompt übernehmen" with a negative prompt: show it, it changes the result
  useEffect(() => {
    if (draft.negative.trim()) setShowOptions(true)
  }, [draft.negative])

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

  const offline = connection === 'offline'
  const canGenerate = !!draft.prompt.trim() && !helperRunning && !submitting && !offline

  // optimistic: the waiting tile is already in the feed, so there is no toast here
  const generate = async () => {
    if (!canGenerate) return
    setSubmitting(true)
    setSubmitError(null)
    try {
      await studio.submitDraft()
    } catch (err) {
      // "Final auf Akku?" closed without a choice: nothing to report
      if (!(err instanceof FinalDeclined)) setSubmitError(errorText(err))
    } finally {
      setSubmitting(false)
    }
  }

  // ⌘↵ / Ctrl+↵ starts the job: from the composer or with nothing focused, only in Bild mode,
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
  const estEntwurf = expectedSeconds('entwurf', draft.width, draft.height, status)
  const estFinal = expectedSeconds('final', draft.width, draft.height, status)
  const engine = status?.engine
  const engineDown = !!status && !!engine && !engine.ready
  const engineName = engine ? engineNameOf(engine) : null

  const helperStatus = helperRunning
    ? helper.phase === 'writing'
      ? 'Qwen schreibt den Prompt …'
      : helper.phase === 'loading'
        ? loadingText(Math.max(0, Math.round((helperNow - (helper.loadingAt ?? helperNow)) / 1000)))
        : helper.note || 'Qwen wird vorbereitet …'
    : null

  // a quiet label shows the choice at chip size; the real select sits on top, invisible,
  // so the native picker (and iOS's 16px rule) still applies
  const sizeSelect = (
    <div className="chip-select">
      <span className="chip-select__label" aria-hidden>
        {size?.label ?? 'Größe'}
        <span className="chip-select__dims">
          {draft.width} × {draft.height}
        </span>
      </span>
      <ChevronDown width={14} height={14} aria-hidden className="chip-select__chev" />
      <label htmlFor="image-size" className="sr-only">
        Größe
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
        label="Zufälligen Seed einsetzen"
        size="sm"
        onClick={() => setDraft({ seed: String(randomSeed()) })}
        className="chip-seed__dice"
      >
        <Dices width={15} height={15} strokeWidth={1.75} aria-hidden />
      </IconButton>
      <label htmlFor="image-seed" className="sr-only">
        Seed
      </label>
      <input
        id="image-seed"
        className="chip-seed__input"
        inputMode="numeric"
        autoComplete="off"
        placeholder="Seed zufällig"
        value={draft.seed}
        onChange={(e) => setDraft({ seed: e.target.value.replace(/[^\d]/g, '').slice(0, 10) })}
      />
      {draft.seed && (
        <IconButton label="Seed leeren" size="sm" onClick={() => setDraft({ seed: '' })} className="chip-seed__clear">
          <X width={13} height={13} aria-hidden />
        </IconButton>
      )}
    </div>
  )

  const optionsSummary = [draft.seed ? `Seed ${draft.seed}` : null, draft.negative.trim() ? 'Negativ' : null]
    .filter(Boolean)
    .join(' · ')

  const hint: ReactNode = compact ? (
    <>
      {PRESET_LABEL[draft.preset]} · ~{approx(draft.preset === 'final' ? estFinal : estEntwurf)} · {draft.width} × {draft.height}
    </>
  ) : (
    <>
      {MODEL_LABEL[draft.preset]} · {PRESET_STEPS[draft.preset]} Schritte
      {engineName && <> · {engineName}</>}
    </>
  )

  return (
    <div className="composer-wrap composer-wrap--image" ref={wrapRef}>
      {engineDown && (
        <div className="composer-warn" role="status">
          <p className="composer-warn__text" title={engineProblem(engine) ?? undefined}>
            <strong>{engineName ?? 'Bild-Engine'} nicht bereit.</strong> Neue Aufträge warten.{' '}
            <span className="composer-warn__detail">{engineProblem(engine)}</span>
          </p>
          <button type="button" className="link-btn composer-warn__more" onClick={openEngineSettings}>
            Details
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
        <p className="composer-info composer-info--accent" id="helper-status" role="status">
          <Spinner size={13} /> {helperStatus}
        </p>
      )}
      {chatHelperBusy && draft.prompt.trim() && !offline && (
        <p className="composer-info" id="helper-busy-note">
          Prompt-Helfer läuft im Chat. „Mit Qwen verbessern“ geht wieder, sobald er fertig ist.
        </p>
      )}
      {draftHelper && !helper.running && helper.previous && (
        <p className="composer-info">
          <button type="button" className="link-btn link-btn--muted" onClick={studio.restorePreviousPrompt}>
            <RotateCcw width={13} height={13} aria-hidden /> Ursprüngliche Idee wiederherstellen
          </button>
        </p>
      )}
      <form
        ref={formRef}
        className={cx('composer composer--image', offline && 'is-disabled')}
        onSubmit={(e) => {
          e.preventDefault()
          generate()
        }}
      >
        <label htmlFor="image-prompt" className="sr-only">
          Bild-Prompt
        </label>
        <textarea
          id="image-prompt"
          ref={promptRef}
          className={cx('composer__input', helperRunning && 'is-streaming')}
          rows={2}
          value={draft.prompt}
          readOnly={helperRunning}
          aria-busy={helperRunning}
          aria-describedby={helperStatus ? 'helper-status' : undefined}
          placeholder={
            offline ? 'Server nicht erreichbar' : compact ? 'Was soll aufs Bild?' : 'Was soll auf dem Bild sein? Eine kurze Idee reicht.'
          }
          onChange={(e) => setDraft({ prompt: e.target.value })}
          disabled={offline}
        />

        {showOptions && (
          <div className="composer__opts" id="image-options">
            <div className="composer__opts-row">
              {compact && sizeSelect}
              {seedInput}
            </div>
            <div className="composer__neg">
              <label htmlFor="image-negative" className="composer__neg-label">
                Negativ-Prompt
              </label>
              <textarea
                id="image-negative"
                className="composer__neg-input"
                rows={1}
                value={draft.negative}
                placeholder="Was nicht auf dem Bild sein soll (englisch)"
                onChange={(e) => setDraft({ negative: e.target.value })}
              />
            </div>
          </div>
        )}

        <div className="composer__bar composer__bar--image">
          {helperRunning ? (
            <button type="button" className="chip is-on" onClick={studio.cancelPromptHelper} aria-label="Verbessern abbrechen">
              <Square width={11} height={11} fill="currentColor" aria-hidden />
              <span className="chip-label">Abbrechen</span>
            </button>
          ) : (
            <button
              type="button"
              className="chip chip--collapse"
              disabled={!draft.prompt.trim() || offline || chatHelperBusy}
              onClick={() => studio.runPromptHelper(draft.prompt, 'draft')}
              title={chatHelperBusy ? 'Prompt-Helfer läuft im Chat' : 'Qwen macht aus deiner Idee einen detaillierten englischen Prompt'}
              aria-label="Mit Qwen verbessern"
              aria-describedby={chatHelperBusy && draft.prompt.trim() && !offline ? 'helper-busy-note' : undefined}
            >
              {chatHelperBusy ? <Spinner size={14} /> : <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />}
              <span className="chip-label">Mit Qwen verbessern</span>
            </button>
          )}
          <Segmented
            name="preset"
            label="Qualität"
            size="sm"
            value={draft.preset}
            onChange={(v) => setDraft({ preset: v })}
            options={[
              {
                value: 'entwurf',
                label: (
                  <span title={`${MODEL_LABEL.entwurf}, ${PRESET_STEPS.entwurf} Schritte`}>
                    Entwurf <span className="seg__inline">~{approx(estEntwurf)}</span>
                  </span>
                ),
              },
              {
                value: 'final',
                label: (
                  <span title={`${MODEL_LABEL.final}, ${PRESET_STEPS.final} Schritte`}>
                    Final <span className="seg__inline">~{approx(estFinal)}</span>
                  </span>
                ),
              },
            ]}
          />
          {!compact && sizeSelect}
          <button
            type="button"
            className={cx('chip chip--collapse', (showOptions || optionsSummary) && 'is-on')}
            aria-expanded={showOptions}
            aria-controls="image-options"
            aria-label={compact ? 'Größe, Seed und Negativ-Prompt' : `Seed und Negativ-Prompt${optionsSummary ? `: ${optionsSummary}` : ''}`}
            title={optionsSummary || 'Seed und Negativ-Prompt'}
            onClick={() => setShowOptions((v) => !v)}
          >
            <SlidersHorizontal width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span className="chip-label">{optionsSummary || 'Seed · Negativ'}</span>
            {optionsSummary && <span className="chip__dot" aria-hidden />}
          </button>
          {compact ? (
            <button type="submit" className="send" aria-label="Generieren" title="Generieren" disabled={!canGenerate}>
              {slow ? <Spinner size={16} /> : <ArrowUp width={18} height={18} aria-hidden strokeWidth={2.25} />}
            </button>
          ) : (
            <button type="submit" className="btn btn--primary composer__go" disabled={!canGenerate}>
              <span className="composer__go-label">
                {slow ? <Spinner size={15} /> : null}
                Generieren
              </span>
              <span className="btn__kbd" aria-hidden>
                <Kbd>{MOD}</Kbd>
                <Kbd>↵</Kbd>
              </span>
            </button>
          )}
        </div>
      </form>
      <p className="composer-hint">{hint}</p>
      {firstRun && (
        <div className="suggest-row" aria-label="Ideen">
          {IDEAS.map((idea) => (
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
