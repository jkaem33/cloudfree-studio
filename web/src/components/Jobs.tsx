import { useEffect, useRef, useState, type CSSProperties, type ReactNode, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'
import { ArrowUpToLine, ChevronDown, CircleAlert, GripVertical, MoonStar, Pause, Play, RotateCw, X } from 'lucide-react'
import { ApiError } from '../api/client'
import type { Job } from '../api/types'
import { errorText, useStudio, type TrackedJob } from '../state/studio'
import {
  approx,
  artAction,
  artLabel,
  chipLine,
  clock,
  clockAt,
  CLOCK_FROM_SECONDS,
  engineName,
  expectedSeconds,
  isActive,
  jobProgress,
  finishLine,
  progressLine,
  queueCompare,
  queueSchedule,
  remainingLine,
  shortPrompt,
  shownPrompt,
  stepShort,
  type JobProgress,
} from '../lib/format'
import { groupBy } from '../lib/groupBy'
import { promptLang } from '../lib/promptTools'
import { ConfirmDialog, IconButton, Spinner, copyText, cx, isMac, keepFocus, undoHint, useNow, useToast } from './ui'
import { t, useT } from '../i18n'

/** Active jobs split into running (incl. model handoff) and waiting, in queue order. */
export function useActiveJobs() {
  const { jobs } = useStudio()
  const active = jobs.filter((t) => isActive(t.job))
  return {
    running: active.filter((t) => t.job.state !== 'wartet'),
    // the server's order: normal jobs by their place (drag, "Next"), "Render later" last
    waiting: active.filter((t) => t.job.state === 'wartet').sort((a, b) => queueCompare(a.job, b.job)),
  }
}

/**
 * When everything is done: running job's real remaining time, then the waiting jobs one after
 * the other. Re-computed every 5 s, so the clock times stay right while the queue waits.
 */
const NO_TIMES = new Map<string, number>()

export function useQueueSchedule() {
  const { status } = useStudio()
  const { running, waiting } = useActiveJobs()
  const now = useNow(running.length > 0 || waiting.length > 0, 5000)
  const runningLeft = running.reduce((sum, t) => sum + (jobProgress(t.job, t.at, now).remaining ?? 0), 0)
  const schedule = queueSchedule(runningLeft, waiting.map((t) => t.job), status)
  const paused = !!status?.queue?.paused
  /** Studio starts nothing right now, and nobody knows for how long: then a time would be made up. */
  const held = !paused && waiting.length > 0 ? (status?.betrieb?.pause_kind ?? null) : null
  return { ...schedule, ...(held ? { finishIn: NO_TIMES, allIn: null } : {}), now, running, waiting, paused, held }
}

/** Live progress of a running job, re-rendered every second. */
export function useJobProgress(tracked: TrackedJob): JobProgress {
  const now = useNow(tracked.job.state === 'druckt' || tracked.job.state === 'laedt_modell')
  return jobProgress(tracked.job, tracked.at, now)
}

/** Says what was cancelled, with "Undo": the jobs go back to their places in the queue. */
function useUndoCancel() {
  const t = useT()
  const { restoreJobs } = useStudio()
  const toast = useToast()
  return (text: string, ids: string[]) =>
    toast(text, 'neutral', {
      label: t('common.action.undo'),
      undo: true,
      onClick: () => void restoreJobs(ids).catch((err) => toast(errorText(err), 'error')),
    })
}

/** Where the focus goes when the button of a picture in the queue has gone with it. */
const queueFocus = () => document.querySelector<HTMLElement>('.queue-head__title') ?? document.querySelector<HTMLElement>('.images .pane-head__title')

/** From here on a running job asks before it is cancelled. */
const LONG_RUN_SECONDS = 120

/**
 * Cancel for waiting and running jobs, the same in the queue and in the chat. A waiting job and a short
 * run go at once; a run of minutes asks first (`question`), because it may already hold minutes of work.
 * `next`: where the focus goes when the button is gone.
 */
export function useCancelJob(job: Pick<Job, 'id' | 'sheet'> & Partial<Pick<Job, 'state' | 'expected_seconds'>>, next: () => HTMLElement | null | undefined) {
  const t = useT()
  const { cancelJob } = useStudio()
  const toast = useToast()
  const undo = useUndoCancel()
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const running = !!job.state && job.state !== 'wartet'
  // another model or a slow computer: minutes of work are not lost to one stray click
  const needsConfirm = running && (job.expected_seconds ?? 0) >= LONG_RUN_SECONDS

  const run = async () => {
    const back = keepFocus(next)
    setBusy(true)
    setError(null)
    try {
      const result = await cancelJob(job.id)
      setConfirm(false)
      if (!result || result.state === 'abgebrochen') undo(t('image.jobs.cancel.cancelled', { sheet: job.sheet, hint: undoHint() }), [job.id])
      else if (isActive(result)) toast(t('image.jobs.cancel.slow', { sheet: job.sheet }), 'error')
      else toast(t('image.jobs.cancel.alreadyDone', { sheet: job.sheet }))
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // finished before the cancel took effect: not an error, the result stays
        setConfirm(false)
        toast(t('image.jobs.cancel.alreadyDone', { sheet: job.sheet }))
        return
      }
      const text = t('image.jobs.cancel.failed', { error: errorText(err) })
      if (confirm) setError(text)
      else toast(text, 'error')
    } finally {
      setBusy(false)
      back()
    }
  }

  const question = needsConfirm && (
    <ConfirmDialog
      open={confirm}
      title={t('image.jobs.cancel.title', { sheet: job.sheet })}
      confirmLabel={t('image.jobs.cancel.confirm')}
      cancelLabel={t('image.jobs.cancel.keep')}
      danger
      busy={busy}
      error={error}
      onCancel={() => {
        setConfirm(false)
        setError(null)
      }}
      onConfirm={run}
    >
      {t('image.jobs.cancel.text')}
    </ConfirmDialog>
  )
  return { cancel: () => (needsConfirm ? setConfirm(true) : void run()), cancelling: busy, question }
}

export function CancelJob({ job, className }: { job: Job; className?: string }) {
  const t = useT()
  const { cancel, cancelling, question } = useCancelJob(job, queueFocus)
  return (
    <>
      <IconButton label={t('image.jobs.cancel.label', { sheet: job.sheet })} size="sm" className={className} disabled={cancelling} onClick={cancel}>
        {cancelling && !question ? <Spinner size={14} /> : <X width={15} height={15} aria-hidden />}
      </IconButton>
      {question}
    </>
  )
}

function ProgressBar({ p, label, edge }: { p: JobProgress; label: string; edge?: boolean }) {
  if (p.kind === 'unloading' || p.kind === 'loading-model')
    return (
      <div className={cx('bar bar--indeterminate', edge && 'bar--edge')} role="progressbar" aria-label={`${label}: ${progressLine(p)}`}>
        <i />
      </div>
    )
  const pct = Math.round(p.progress * 100)
  const left = remainingLine(p)
  return (
    <div
      className={cx('bar', edge && 'bar--edge')}
      role="progressbar"
      aria-label={t(p.estimated ? 'image.jobs.progress.estimated' : 'image.jobs.progress.plain', { label })}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
      aria-valuetext={`${progressLine(p)}${left ? `, ${left}` : ''}`}
    >
      <i style={{ transform: `scaleX(${p.progress})` }} />
    </div>
  )
}

/* ---------- sidebar (Image mode): one quiet row per running job, one for the queue ---------- */

function SideRunning({ tracked, onShow }: { tracked: TrackedJob; onShow: (id: string) => void }) {
  const { job } = tracked
  const p = useJobProgress(tracked)
  const left = finishLine(p)
  return (
    <li>
      <button
        type="button"
        className="side-job"
        onClick={() => onShow(job.id)}
        title={shownPrompt(job)}
        aria-label={`${job.sheet}: ${progressLine(p)}${left ? `, ${left}` : ''}${chipLine(job) ? `, ${chipLine(job)}` : ''}${t('image.jobs.side.showInFeed')}`}
      >
        <span className="side-job__row">
          <span className="side-job__name">{shortPrompt(shownPrompt(job), 60)}</span>
          <span className="side-job__step">
            {stepShort(p)}
            <ShortLeft p={p} />
          </span>
        </span>
        <ProgressBar p={p} label={job.sheet} />
      </button>
    </li>
  )
}

/** Compact time for tight rows: "· 14:32" for long runs, "· 0:42" for short ones. */
function ShortLeft({ p }: { p: JobProgress }) {
  if (p.remaining == null || p.kind === 'saving' || p.overdue || p.remaining <= 0) return null
  return p.remaining >= CLOCK_FROM_SECONDS ? <>{t('image.jobs.side.until', { time: clockAt(p.remaining) })}</> : <> · {clock(p.remaining)}</>
}

export function SideJobs({ onShow }: { onShow: (id: string) => void }) {
  const t = useT()
  const { running, waiting, allIn, now, paused, held } = useQueueSchedule()
  if (running.length === 0 && waiting.length === 0 && !paused) return null
  const count = t('image.jobs.side.waiting', { count: waiting.length })
  const later = waiting.filter((w) => w.job.spaeter).length
  const eta = paused
    ? t('image.jobs.side.paused')
    : held
      ? t(`image.jobs.side.held.${held}`)
    : allIn != null
      ? t('image.jobs.side.etaUntil', { time: clockAt(allIn, now) })
      : later
        ? t('image.jobs.side.later')
        : null
  return (
    <section className="side-group" aria-labelledby="side-running">
      <h2 className="sidebar__label" id="side-running">
        {t('image.jobs.side.title')}
      </h2>
      <ul className="side-jobs">
        {running.map((r) => (
          <SideRunning key={r.job.id} tracked={r} onShow={onShow} />
        ))}
        {(waiting.length > 0 || paused) && (
          <li className="side-queue-row">
            {waiting.length > 0 ? (
              <button
                type="button"
                className="side-queue"
                onClick={() => onShow(waiting[0].job.id)}
              >
                {/* the name starts with the visible text ("2 waiting paused"), for voice control too */}
                <span className="side-queue__label">{count}</span>
                {eta && <span className={cx('side-queue__eta', (paused || held) && 'is-paused')}>{eta}</span>}
                <span className="sr-only">
                  {!paused && allIn != null ? t('image.jobs.side.allDoneAt', { time: clockAt(allIn, now) }) : ''}
                  {t('image.jobs.side.showFeed')}
                </span>
              </button>
            ) : (
              <span className="side-queue side-queue--idle">{t('image.jobs.side.queuePaused')}</span>
            )}
            <QueuePauseButton compact />
          </li>
        )}
      </ul>
    </section>
  )
}

/** "Pause" / "Resume" for the whole queue; the running job always finishes. */
export function QueuePauseButton({ compact }: { compact?: boolean }) {
  const t = useT()
  const { status, setQueuePaused } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const paused = !!status?.queue?.paused
  const label = paused ? t('image.jobs.pause.resumeQueue') : t('image.jobs.pause.pauseQueue')
  const run = async () => {
    setBusy(true)
    try {
      await setQueuePaused(!paused)
      toast(paused ? t('image.jobs.pause.resumed') : status?.queue?.running ? t('image.jobs.pause.paused') : t('image.jobs.side.queuePaused'))
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setBusy(false)
    }
  }
  const icon = busy ? <Spinner size={13} /> : paused ? <Play width={14} height={14} aria-hidden /> : <Pause width={14} height={14} aria-hidden />
  if (compact)
    return (
      <IconButton label={label} size="sm" className={cx('side-queue__pause', paused && 'is-on')} disabled={busy} onClick={run}>
        {icon}
      </IconButton>
    )
  return (
    <button type="button" className={cx('btn btn--secondary btn--xs queue-head__pause', paused && 'is-on')} disabled={busy} onClick={run}>
      {icon}
      {paused ? t('image.jobs.pause.resume') : t('image.jobs.pause.pause')}
    </button>
  )
}

/** "Cancel all" for the waiting pictures; the running one goes on. */
function CancelWaiting({ jobs, running }: { jobs: Job[]; running: boolean }) {
  const t = useT()
  const { cancelJobs } = useStudio()
  const undo = useUndoCancel()
  /** What the question was about: a picture ordered or started meanwhile changes nothing. */
  const [asked, setAsked] = useState<Job[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const close = () => {
    setAsked(null)
    setError(null)
  }
  const count = asked?.length ?? 0
  const atNight = asked?.filter((j) => j.nachtschicht_id).length ?? 0
  return (
    <>
      <button type="button" className="btn btn--ghost btn--xs queue-head__pause" onClick={() => setAsked(jobs)}>
        <X width={14} height={14} aria-hidden />
        {t('image.jobs.cancelAll.button')}
      </button>
      <ConfirmDialog
        open={!!asked}
        title={t('image.jobs.cancelAll.title', { count })}
        confirmLabel={t('image.jobs.cancelAll.button')}
        cancelLabel={t('image.jobs.cancelAll.keep')}
        danger
        busy={busy}
        error={error}
        onCancel={close}
        onConfirm={async () => {
          const back = keepFocus(queueFocus)
          setBusy(true)
          setError(null)
          try {
            const gone = await cancelJobs((asked ?? []).map((j) => j.id))
            close()
            if (gone.length) undo(t('image.jobs.cancelAll.done', { count: gone.length, hint: undoHint() }), gone)
          } catch (err) {
            setError(t('image.jobs.cancel.failed', { error: errorText(err) }))
          } finally {
            setBusy(false)
            back()
          }
        }}
      >
        {t(running ? 'image.jobs.cancelAll.textRunning' : 'image.jobs.cancelAll.text')}
        {atNight > 0 && ` ${t('image.jobs.cancelAll.nightShift', { count: atNight })}`}
      </ConfirmDialog>
    </>
  )
}

/* ---------- feed tiles: placeholders the shape of the image they become ---------- */

/** Tag of a job: its kind when it has an input picture ("Edited", "2×"); a plain image needs none. */
function JobTag({ job }: { job: Job }) {
  const art = artLabel(job.art, job.upscale)
  return art ? <span className="tag">{art}</span> : null
}

export function RunningTile({ tracked }: { tracked: TrackedJob }) {
  const t = useT()
  const { job } = tracked
  const p = useJobProgress(tracked)
  const left = finishLine(p)
  const heat = p.kind === 'steps' ? chipLine(job) : null
  const action = artAction(job)
  // draw-things-cli has no live preview (LABOR.md h): the input picture stands in, dimmed under the progress
  const source = job.source_thumb_url
  return (
    <div
      className={cx('tile tile--job', source && 'has-source')}
      aria-label={
        action
          ? t('image.jobs.tile.workingAction', { sheet: job.sheet, action, prompt: shortPrompt(shownPrompt(job), 80) })
          : t('image.jobs.tile.working', { sheet: job.sheet, prompt: shortPrompt(shownPrompt(job), 80) })
      }
      role="group"
    >
      {source && <img className="tile__job-source" src={source} alt="" aria-hidden decoding="async" />}
      {/* progress veil: the part still to come stays under a lighter veil that recedes with each step */}
      {source && (
        <span
          className={cx('tile__job-veil', p.estimated && 'is-estimated')}
          style={{ '--p': Math.min(1, Math.max(0, p.progress)) } as CSSProperties}
          aria-hidden
        />
      )}
      <div className="tile__job">
        <div className="tile__job-top">
          <JobTag job={job} />
          <span className="tile__job-sheet">{job.sheet}</span>
          <CancelJob job={job} className="tile__dismiss" />
        </div>
        {action && <p className="tile__job-action">{action}</p>}
        <p className="tile__job-prompt" lang={promptLang(shownPrompt(job)) ?? undefined}>
          {shownPrompt(job)}
        </p>
        {heat && (
          <p className="tile__job-heat" title={t('image.jobs.tile.heatTitle')}>
            {heat}
          </p>
        )}
        <p className="tile__job-line">
          <span className="tile__job-long">
            <span className="tile__job-step">{progressLine(p)}</span>
            {left && <span className="tile__job-left"> · {left}</span>}
          </span>
          <span className="tile__job-short" aria-hidden>
            <span className="tile__job-step">{stepShort(p)}</span>
            <span className="tile__job-left">
              <ShortLeft p={p} />
            </span>
          </span>
        </p>
      </div>
      <ProgressBar p={p} label={job.sheet} edge />
    </div>
  )
}

/**
 * A waiting job in the feed: one quiet dashed row in queue order (Platz 1 first), never an
 * empty image-sized box. The running job above it is the only image-shaped placeholder.
 * `finishIn`: seconds until it is done (from the queue schedule); `handle`: the drag grip.
 */
export function WaitingRow({
  tracked,
  position,
  finishIn,
  paused,
  handle,
  canNext,
  onNext,
}: {
  tracked: TrackedJob
  position: number
  finishIn?: number | null
  paused?: boolean
  handle?: ReactNode
  canNext?: boolean
  onNext?: (job: Job) => void
}) {
  const t = useT()
  const { status } = useStudio()
  const { job } = tracked
  const est = job.expected_seconds ?? expectedSeconds(job.width, job.height, status)
  const engine = status?.engine
  const engineDown = engine ? !engine.ready : false
  // short on purpose: the composer warning and the footer already say which engine and why
  const hold = job.hold_kind === 'nutzer' ? null : (job.hold ?? null)
  const variant =
    job.group_index && job.group_size
      ? ` · ${job.storyboard_id ? t('image.jobs.waiting.shot') : t('image.jobs.waiting.variant')} ${job.group_index}/${job.group_size}`
      : ''
  const when =
    finishIn != null && finishIn >= CLOCK_FROM_SECONDS ? t('image.jobs.waiting.doneAt', { time: clockAt(finishIn) }) : `~${approx(est)}`
  const line = engineDown
    ? t('image.jobs.waiting.enginePaused')
    : paused || job.hold_kind === 'nutzer'
      ? t('image.jobs.waiting.placePaused', { n: position })
      : hold
        ? hold
        : job.note
          ? job.note
          : job.spaeter
            ? t('image.jobs.waiting.later')
            : `${t('image.jobs.waiting.place', { n: position, when })}${variant}`
  const waitTone = engineDown || !!job.note || (!!hold && job.hold_kind !== 'spaeter')
  return (
    <div className="qrow" role="group" aria-label={t('image.jobs.waiting.label', { sheet: job.sheet, prompt: shortPrompt(shownPrompt(job), 80) })}>
      {handle}
      <JobTag job={job} />
      <span className="qrow__body">
        <span className="qrow__prompt" title={shownPrompt(job)} lang={promptLang(shownPrompt(job)) ?? undefined}>
          {shownPrompt(job)}
        </span>
        <span className={cx('qrow__meta', waitTone && 'qrow__meta--wait')} title={engineDown ? t('image.jobs.waiting.engineNotReady', { engine: engineName(engine) }) : (hold ?? job.note ?? `${job.sheet} · ${line}`)}
        >
          <span className="qrow__sheet">{job.sheet}</span>
          <span className="qrow__line"> · {line}</span>
        </span>
      </span>
      {canNext && onNext && !tracked.optimistic && (
        <IconButton
          label={t('image.jobs.waiting.next', { sheet: job.sheet })}
          size="sm"
          className="qrow__next"
          onClick={() => onNext(job)}
        >
          <ArrowUpToLine width={15} height={15} strokeWidth={1.75} aria-hidden />
        </IconButton>
      )}
      {!tracked.optimistic && <LaterToggle job={job} />}
      {tracked.optimistic ? (
        <span className="tile__dismiss tile__dismiss--idle qrow__x" aria-hidden>
          <Spinner size={14} />
        </span>
      ) : (
        <CancelJob job={job} className="qrow__x" />
      )}
    </div>
  )
}

export type QueueEntry = { tracked: TrackedJob; position: number }

/** Longer queues show this many waiting rows, then one row for the rest. */
export const QUEUE_SHOWN = 3

/**
 * The queue in the feed: a head line ("all done around 2:51 PM", Pause), the waiting rows
 * in the server's order, draggable by their grip (pointer or ↑/↓ on the grip), and
 * "Next" per row. A long queue folds into one row for the rest.
 */
export function QueueBlock({ waiting, open, onToggle }: { waiting: QueueEntry[]; open: boolean; onToggle: () => void }) {
  const t = useT()
  const { reorderJobs, moveJobNext } = useStudio()
  const toast = useToast()
  const { running, finishIn, allIn, now, paused, held } = useQueueSchedule()
  const collapse = waiting.length > QUEUE_SHOWN + 1
  const shown = collapse && !open ? waiting.slice(0, QUEUE_SHOWN) : waiting
  const hidden = collapse ? waiting.slice(QUEUE_SHOWN) : []
  const listRef = useRef<HTMLOListElement>(null)
  const [dragging, setDragging] = useState<string | null>(null)
  const [say, setSay] = useState('')
  const refocus = useRef<string | null>(null)
  const drag = useRef<{
    id: string
    pointerId: number
    startY: number
    index: number
    target: number
    ids: string[]
    items: HTMLElement[]
    rects: DOMRect[]
  } | null>(null)
  // only normal jobs move: "Render later" always waits behind them
  const movable = shown.filter((w) => !w.tracked.job.spaeter && !w.tracked.optimistic)
  const movableIds = movable.map((w) => w.tracked.job.id)
  const canDrag = movable.length > 1
  const cancellable = waiting.filter((w) => !w.tracked.optimistic).map((w) => w.tracked.job)

  // after a keyboard move the row is re-inserted: keep focus on its grip
  useEffect(() => {
    const id = refocus.current
    if (!id) return
    refocus.current = null
    listRef.current?.querySelector<HTMLElement>(`[data-grip="${CSS.escape(id)}"]`)?.focus()
  })

  const commit = async (ids: string[], moved: string) => {
    const sheet = waiting.find((w) => w.tracked.job.id === moved)?.tracked.job.sheet ?? ''
    const place = waiting.filter((w) => w.tracked.job.spaeter == null || !w.tracked.job.spaeter).length
    try {
      await reorderJobs(ids)
      const n = ids.indexOf(moved) + 1
      setSay(t('image.jobs.queue.nowAt', { sheet, n: Math.min(n, place) }))
    } catch (err) {
      toast(t('image.jobs.queue.reorderFailed', { error: errorText(err) }), 'error')
    }
  }

  const next = async (job: Job) => {
    try {
      await moveJobNext(job.id)
      setSay(t('image.jobs.queue.nextUp', { sheet: job.sheet }))
      toast(t('image.jobs.queue.nextUp', { sheet: job.sheet }))
    } catch (err) {
      toast(errorText(err), 'error')
    }
  }

  const reset = () => {
    const d = drag.current
    if (!d) return
    for (const el of d.items) {
      el.style.transform = ''
    }
    drag.current = null
    setDragging(null)
  }

  const onDown = (e: ReactPointerEvent<HTMLButtonElement>, id: string) => {
    if (e.button !== 0 || !listRef.current) return
    const items = movableIds
      .map((x) => listRef.current!.querySelector<HTMLElement>(`li[data-queue-id="${CSS.escape(x)}"]`))
      .filter((el): el is HTMLElement => !!el)
    if (items.length !== movableIds.length) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    const index = movableIds.indexOf(id)
    drag.current = {
      id,
      pointerId: e.pointerId,
      startY: e.clientY,
      index,
      target: index,
      ids: movableIds,
      items,
      rects: items.map((el) => el.getBoundingClientRect()),
    }
    setDragging(id)
  }

  const onMove = (e: ReactPointerEvent<HTMLButtonElement>) => {
    const d = drag.current
    if (!d || d.pointerId !== e.pointerId) return
    const { rects, index, items } = d
    const first = rects[0]
    const last = rects[rects.length - 1]
    const me = rects[index]
    // the row stays within the list; the place follows the pointer, also past the ends
    const raw = e.clientY - d.startY
    const dy = Math.min(last.bottom - me.bottom, Math.max(first.top - me.top, raw))
    const center = me.top + me.height / 2 + raw
    let target = index
    for (let i = 0; i < rects.length; i++) {
      const mid = rects[i].top + rects[i].height / 2
      if (i < index && center < mid) target = Math.min(target, i)
      if (i > index && center > mid) target = Math.max(target, i)
    }
    d.target = target
    const gap = rects.length > 1 ? rects[1].top - rects[0].bottom : 8
    const step = me.height + gap
    items.forEach((el, i) => {
      if (i === index) el.style.transform = `translateY(${dy}px)`
      else if (target < index && i >= target && i < index) el.style.transform = `translateY(${step}px)`
      else if (target > index && i <= target && i > index) el.style.transform = `translateY(${-step}px)`
      else el.style.transform = ''
    })
  }

  const onUp = (e: ReactPointerEvent<HTMLButtonElement>) => {
    const d = drag.current
    if (!d || d.pointerId !== e.pointerId) return
    const { ids, index, target, id } = d
    reset()
    if (target === index) return
    const order = [...ids]
    order.splice(index, 1)
    order.splice(target, 0, id)
    void commit(order, id)
  }

  const onKey = (e: ReactKeyboardEvent<HTMLButtonElement>, id: string) => {
    const i = movableIds.indexOf(id)
    let to: number
    if (e.key === 'ArrowUp') to = i - 1
    else if (e.key === 'ArrowDown') to = i + 1
    else if (e.key === 'Home') to = 0
    else if (e.key === 'End') to = movableIds.length - 1
    else if (e.key === 'Escape' && drag.current) {
      reset()
      return
    } else return
    e.preventDefault()
    if (to < 0 || to >= movableIds.length || to === i) return
    const order = [...movableIds]
    order.splice(i, 1)
    order.splice(to, 0, id)
    refocus.current = id
    void commit(order, id)
  }

  const hiddenTotal = hidden.reduce((sum, w) => sum + (w.tracked.job.expected_seconds ?? 0), 0)
  return (
    <div className={cx('queue', (paused || held) && 'is-paused')}>
      <div className="queue-head">
        <h3 className="queue-head__title" tabIndex={-1}>{t('image.jobs.queue.title')}</h3>
        <span className="queue-head__eta">
          {paused
            ? running.length ? t('image.jobs.queue.paused') : t('image.jobs.side.paused')
            : held ? t(`image.jobs.queue.held.${held}`)
            : allIn != null && waiting.length > 0
              ? t('image.jobs.queue.allDoneAt', { time: clockAt(allIn, now) })
              : null}
        </span>
        {cancellable.length > 1 && <CancelWaiting jobs={cancellable} running={running.length > 0} />}
        <QueuePauseButton />
      </div>
      <ol className={cx('feed__queue', dragging && 'is-dragging')} aria-label={t('image.jobs.queue.title')} ref={listRef}>
        {shown.map((w) => {
          const id = w.tracked.job.id
          const draggable = canDrag && movableIds.includes(id)
          return (
            <li
              key={id}
              data-key={id}
              data-job-id={id}
              data-queue-id={id}
              className={cx('feed__item feed__item--waiting', dragging === id && 'is-dragged')}
            >
              <WaitingRow
                tracked={w.tracked}
                position={w.position}
                finishIn={finishIn.get(id) ?? null}
                paused={paused}
                canNext={!w.tracked.optimistic && (w.position > 1 || !!w.tracked.job.spaeter)}
                onNext={next}
                handle={
                  draggable ? (
                    <button
                      type="button"
                      className="qrow__grip"
                      data-grip={id}
                      aria-label={t('image.jobs.queue.move', { sheet: w.tracked.job.sheet, n: w.position })}
                      aria-describedby="queue-grip-hint"
                      title={t('image.jobs.queue.moveTitle')}
                      onPointerDown={(e) => onDown(e, id)}
                      onPointerMove={onMove}
                      onPointerUp={onUp}
                      onPointerCancel={reset}
                      onLostPointerCapture={() => drag.current && reset()}
                      onKeyDown={(e) => onKey(e, id)}
                    >
                      <GripVertical width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </button>
                  ) : undefined
                }
              />
            </li>
          )
        })}
        {collapse && (
          <li className="feed__queue-more">
            <QueueMore count={hidden.length} total={hiddenTotal} open={open} onToggle={onToggle} />
          </li>
        )}
      </ol>
      {/* visible while a grip has keyboard focus (CSS), always its description */}
      <p className="queue__hint" id="queue-grip-hint">
        {t('image.jobs.queue.hint', { start: isMac ? t('image.jobs.queue.keyStartMac') : t('image.jobs.queue.keyStart'), end: isMac ? t('image.jobs.queue.keyEndMac') : t('image.jobs.queue.keyEnd') })}
      </p>
      <p className="sr-only" role="status">
        {say}
      </p>
    </div>
  )
}

/**
 * "Render later" for a waiting job: it then starts only when nothing else waits, on
 * power, after a cool-down. Pressed again, it goes back into the normal queue.
 */
function LaterToggle({ job }: { job: Job }) {
  const t = useT()
  const { setJobLater } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const on = !!job.spaeter
  const label = on ? t('image.jobs.later.queueNow', { sheet: job.sheet }) : t('image.jobs.later.renderLater', { sheet: job.sheet })
  return (
    <IconButton
      label={label}
      title={on ? t('image.jobs.later.queueNowTitle') : t('image.jobs.later.renderLaterTitle')}
      size="sm"
      className={cx('qrow__later', on && 'is-on')}
      aria-pressed={on}
      disabled={busy}
      onClick={async () => {
        setBusy(true)
        try {
          await setJobLater(job.id, on ? null : 'netzteil')
        } catch (err) {
          toast(errorText(err), 'error')
        } finally {
          setBusy(false)
        }
      }}
    >
      <MoonStar width={15} height={15} strokeWidth={1.75} aria-hidden />
    </IconButton>
  )
}

/** The rest of a long queue as one row: "17 weitere warten · ~1 h 20 min". */
function QueueMore({ count, total, open, onToggle }: { count: number; total: number; open: boolean; onToggle: () => void }) {
  const t = useT()
  return (
    <button type="button" className="qrow qrow--more" aria-expanded={open} onClick={onToggle}>
      <ChevronDown className="qrow__chev" width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span className="qrow__more-label">
        {open ? t('image.jobs.queue.showLess') : t('image.jobs.queue.more', { count })}
      </span>
      {!open && total > 0 && <span className="qrow__more-eta">~{approx(total)}</span>}
    </button>
  )
}

/**
 * Failed pictures: which ones, why, and "Try again". Pictures that failed for the same reason share one
 * card, which is as high as its text and never sits between the pictures of the grid.
 */
export function FailedCard({ jobs, onDismiss }: { jobs: Job[]; onDismiss: (ids: string[]) => void }) {
  const t = useT()
  const { retryJob } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const card = useRef<HTMLDivElement>(null)
  /** What is left of the card, or the queue its pictures are in again. */
  const next = () => card.current?.querySelector<HTMLElement>('.failed__foot button') ?? queueFocus()
  const [first] = jobs
  const message = first.error || t('image.jobs.failed.noImage')
  // the server no longer renders an image a second time as a "final" (old jobs only)
  const again = jobs.filter((j) => j.art !== 'verfeinern')
  // variants share their description: it stands there once
  const orders = groupBy(jobs, shownPrompt)
  const title = jobs.length > 1 ? t('image.jobs.failed.many', { count: jobs.length }) : t('image.jobs.failed.label', { sheet: first.sheet })

  const retry = async (list: Job[]) => {
    const back = keepFocus(next)
    setBusy(true)
    const done: Job[] = []
    try {
      for (const job of list) {
        const next = await retryJob(job)
        onDismiss([job.id])
        done.push(next)
      }
    } catch (err) {
      toast(t('image.jobs.failed.retryFailed', { error: errorText(err) }), 'error')
    } finally {
      setBusy(false)
      if (done.length === 1) toast(t('image.jobs.failed.requeued', { sheet: done[0].sheet }))
      else if (done.length) toast(t('image.jobs.failed.requeuedMany', { count: done.length }))
      back()
    }
  }

  return (
    <div className="failed" role="group" aria-label={title} ref={card}>
      <div className="failed__top">
        <span className="tile__failed-icon" aria-hidden>
          <CircleAlert width={15} height={15} />
        </span>
        <span className="failed__title">{title}</span>
        <IconButton
          label={jobs.length > 1 ? t('image.jobs.failed.hideMany') : t('image.jobs.failed.hide', { sheet: first.sheet })}
          size="sm"
          onClick={() => {
            const back = keepFocus(next)
            onDismiss(jobs.map((j) => j.id))
            back()
          }}
          className="tile__dismiss"
        >
          <X width={15} height={15} aria-hidden />
        </IconButton>
      </div>
      <ul className="failed__orders">
        {orders.map(([prompt, list]) => (
          <li key={list[0].id}>
            <span className="failed__prompt" lang={promptLang(prompt) ?? undefined} title={prompt}>
              {prompt}
            </span>
            {orders.length > 1 && again.includes(list[0]) && (
              <IconButton label={t('image.jobs.failed.retryOne', { prompt: shortPrompt(prompt, 60) })} size="sm" disabled={busy} onClick={() => void retry(list)}>
                <RotateCw width={14} height={14} aria-hidden />
              </IconButton>
            )}
          </li>
        ))}
      </ul>
      <p className="failed__message">{message}</p>
      <div className="failed__foot">
        {again.length > 0 && (
          <button type="button" className="btn btn--secondary btn--xs" disabled={busy} title={t('image.jobs.failed.retryTitle')} onClick={() => void retry(again)}>
            {busy ? <Spinner size={13} /> : <RotateCw width={13} height={13} aria-hidden />}
            {again.length > 1 ? t('image.jobs.failed.retryAll') : t('image.jobs.failed.retry')}
          </button>
        )}
        <button
          type="button"
          className="link-btn tile__more"
          onClick={async () => {
            if (await copyText(message)) toast(t('image.jobs.failed.copied'))
          }}
        >
          {t('image.jobs.failed.copy')}
        </button>
      </div>
    </div>
  )
}
