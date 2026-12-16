import { useEffect, useRef, useState, type CSSProperties, type ReactNode, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'
import { ArrowUpToLine, ChevronDown, CircleAlert, GripVertical, MoonStar, Pause, Play, RotateCw, X } from 'lucide-react'
import { ApiError } from '../api/client'
import type { Job } from '../api/types'
import { errorText, useStudio, type TrackedJob } from '../state/studio'
import {
  PRESET_LABEL,
  approx,
  artAction,
  artLabel,
  chipLine,
  clock,
  clockAt,
  CLOCK_FROM_SECONDS,
  engineName,
  expectedSeconds,
  integer,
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
import { promptLang } from '../lib/promptTools'
import { ConfirmDialog, IconButton, Spinner, copyText, cx, useNow, useToast } from './ui'

/** Active jobs split into running (incl. model handoff) and waiting, in queue order. */
export function useActiveJobs() {
  const { jobs } = useStudio()
  const active = jobs.filter((t) => isActive(t.job))
  return {
    running: active.filter((t) => t.job.state !== 'wartet'),
    // the server's order: normal jobs by their place (drag, "Als Nächstes"), "Später rechnen" last
    waiting: active.filter((t) => t.job.state === 'wartet').sort((a, b) => queueCompare(a.job, b.job)),
  }
}

/**
 * When everything is done: running job's real remaining time, then the waiting jobs one after
 * the other. Re-computed every 5 s, so the clock times stay right while the queue waits.
 */
export function useQueueSchedule() {
  const { status } = useStudio()
  const { running, waiting } = useActiveJobs()
  const now = useNow(running.length > 0 || waiting.length > 0, 5000)
  const runningLeft = running.reduce((sum, t) => sum + (jobProgress(t.job, t.at, now).remaining ?? 0), 0)
  const schedule = queueSchedule(runningLeft, waiting.map((t) => t.job), status)
  return { ...schedule, now, running, waiting, paused: !!status?.queue?.paused }
}

/** Live progress of a running job, re-rendered every second. */
export function useJobProgress(tracked: TrackedJob): JobProgress {
  const now = useNow(tracked.job.state === 'druckt' || tracked.job.state === 'laedt_modell')
  return jobProgress(tracked.job, tracked.at, now)
}

/**
 * Cancel for waiting and running jobs. A waiting job and a running draft go at once;
 * a running Final asks first, because it may already hold minutes of work.
 */
export function CancelJob({ job, className }: { job: Job; className?: string }) {
  const { cancelJob } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const running = job.state !== 'wartet'
  const needsConfirm = running && job.preset === 'final'

  const run = async () => {
    setBusy(true)
    setError(null)
    try {
      const result = await cancelJob(job.id)
      setConfirm(false)
      if (!result || result.state === 'abgebrochen') toast(`${job.sheet} abgebrochen`)
      else if (isActive(result)) toast(`${job.sheet}: Abbrechen dauert länger als erwartet.`, 'error')
      else toast(`${job.sheet} war schon fertig.`)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // finished before the cancel took effect: not an error, the result stays
        setConfirm(false)
        toast(`${job.sheet} war schon fertig.`)
        return
      }
      const text = `Abbrechen fehlgeschlagen: ${errorText(err)}`
      if (confirm) setError(text)
      else toast(text, 'error')
    } finally {
      setBusy(false)
    }
  }

  const label = `${job.sheet} abbrechen`
  return (
    <>
      <IconButton
        label={label}
        size="sm"
        className={className}
        disabled={busy}
        onClick={() => (needsConfirm ? setConfirm(true) : run())}
      >
        {busy && !confirm ? <Spinner size={14} /> : <X width={15} height={15} aria-hidden />}
      </IconButton>
      {needsConfirm && (
        <ConfirmDialog
          open={confirm}
          title={`Final ${job.sheet} abbrechen?`}
          confirmLabel="Final abbrechen"
          cancelLabel="Weiterrechnen"
          danger
          busy={busy}
          error={error}
          onCancel={() => {
            setConfirm(false)
            setError(null)
          }}
          onConfirm={run}
        >
          Die Bild-Engine hört sofort auf. Was bisher gerechnet wurde, wird verworfen.
        </ConfirmDialog>
      )}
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
      aria-label={`${label}: ${p.estimated ? 'geschätzter ' : ''}Fortschritt`}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct}
      aria-valuetext={`${progressLine(p)}${left ? `, ${left}` : ''}`}
    >
      <i style={{ transform: `scaleX(${p.progress})` }} />
    </div>
  )
}

/* ---------- sidebar (Bild mode): one quiet row per running job, one for the queue ---------- */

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
        aria-label={`${job.sheet} ${PRESET_LABEL[job.preset]}: ${progressLine(p)}${left ? `, ${left}` : ''}${chipLine(job) ? `, ${chipLine(job)}` : ''}. Im Feed zeigen`}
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
  return p.remaining >= CLOCK_FROM_SECONDS ? <> · bis {clockAt(p.remaining)}</> : <> · {clock(p.remaining)}</>
}

export function SideJobs({ onShow }: { onShow: (id: string) => void }) {
  const { running, waiting, allIn, now, paused } = useQueueSchedule()
  if (running.length === 0 && waiting.length === 0 && !paused) return null
  const count = waiting.length === 1 ? '1 wartet' : `${integer(waiting.length)} warten`
  const later = waiting.filter((t) => t.job.spaeter).length
  const eta = paused ? 'pausiert' : allIn != null ? `bis ${clockAt(allIn, now)}` : later ? 'später' : null
  return (
    <section className="side-group" aria-labelledby="side-running">
      <h2 className="sidebar__label" id="side-running">
        In Arbeit
      </h2>
      <ul className="side-jobs">
        {running.map((t) => (
          <SideRunning key={t.job.id} tracked={t} onShow={onShow} />
        ))}
        {(waiting.length > 0 || paused) && (
          <li className="side-queue-row">
            {waiting.length > 0 ? (
              <button
                type="button"
                className="side-queue"
                onClick={() => onShow(waiting[0].job.id)}
              >
                {/* the name starts with the visible text ("2 warten pausiert"), for voice control too */}
                <span className="side-queue__label">{count}</span>
                {eta && <span className={cx('side-queue__eta', paused && 'is-paused')}>{eta}</span>}
                <span className="sr-only">
                  {!paused && allIn != null ? `, alles fertig gegen ${clockAt(allIn, now)}` : ''}, im Feed zeigen
                </span>
              </button>
            ) : (
              <span className="side-queue side-queue--idle">Warteschlange pausiert</span>
            )}
            <QueuePauseButton compact />
          </li>
        )}
      </ul>
    </section>
  )
}

/** "Pausieren" / "Fortsetzen" for the whole queue; the running job always finishes. */
export function QueuePauseButton({ compact }: { compact?: boolean }) {
  const { status, setQueuePaused } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const paused = !!status?.queue?.paused
  const label = paused ? 'Warteschlange fortsetzen' : 'Warteschlange pausieren'
  const run = async () => {
    setBusy(true)
    try {
      await setQueuePaused(!paused)
      toast(paused ? 'Warteschlange läuft weiter' : 'Warteschlange pausiert. Der laufende Auftrag rechnet zu Ende.')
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
      {paused ? 'Fortsetzen' : 'Pausieren'}
    </button>
  )
}

/* ---------- feed tiles: placeholders the shape of the image they become ---------- */

/** Tag of a job: its kind when it has an input picture ("Verfeinert", "2×"), else the preset. */
function JobTag({ job }: { job: Job }) {
  const art = artLabel(job.art, job.upscale)
  return <span className={cx('tag', job.preset === 'final' && 'tag--final')}>{art && job.art !== 'verfeinern' ? art : PRESET_LABEL[job.preset]}</span>
}

export function RunningTile({ tracked }: { tracked: TrackedJob }) {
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
      aria-label={`${job.sheet} in Arbeit${action ? ` (${action})` : ''}: ${shortPrompt(shownPrompt(job), 80)}`}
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
          <p className="tile__job-heat" title="Das lüfterlose Air drosselt unter Dauerlast. Die Restzeit rechnet damit.">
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
  const { status } = useStudio()
  const { job } = tracked
  const est = job.expected_seconds ?? expectedSeconds(job.preset, job.width, job.height, status)
  const engine = status?.engine
  const engineDown = engine ? !engine.ready : false
  // short on purpose: the composer warning and the footer already say which engine and why
  const hold = job.hold_kind === 'nutzer' ? null : (job.hold ?? null)
  const variant = job.group_index && job.group_size ? ` · ${job.storyboard_id ? 'Shot' : 'Variante'} ${job.group_index}/${job.group_size}` : ''
  const when =
    finishIn != null && finishIn >= CLOCK_FROM_SECONDS ? `fertig gegen ${clockAt(finishIn)}` : `~${approx(est)}`
  const line = engineDown
    ? 'Engine pausiert'
    : paused || job.hold_kind === 'nutzer'
      ? `Platz ${position} · pausiert`
      : hold
        ? hold
        : job.note
          ? job.note
          : job.spaeter
            ? 'Später rechnen'
            : `Platz ${position} · ${when}${variant}`
  const waitTone = engineDown || !!job.note || (!!hold && job.hold_kind !== 'spaeter')
  return (
    <div className="qrow" role="group" aria-label={`${job.sheet} wartet: ${shortPrompt(shownPrompt(job), 80)}`}>
      {handle}
      <JobTag job={job} />
      <span className="qrow__body">
        <span className="qrow__prompt" title={shownPrompt(job)} lang={promptLang(shownPrompt(job)) ?? undefined}>
          {shownPrompt(job)}
        </span>
        <span className={cx('qrow__meta', waitTone && 'qrow__meta--wait')} title={engineDown ? `${engineName(engine)} nicht bereit` : (hold ?? job.note ?? `${job.sheet} · ${line}`)}>
          <span className="qrow__sheet">{job.sheet}</span>
          <span className="qrow__line"> · {line}</span>
        </span>
      </span>
      {canNext && onNext && !tracked.optimistic && (
        <IconButton
          label={`${job.sheet} als Nächstes rechnen`}
          size="sm"
          className="qrow__next"
          onClick={() => onNext(job)}
        >
          <ArrowUpToLine width={15} height={15} strokeWidth={1.75} aria-hidden />
        </IconButton>
      )}
      {job.preset === 'final' && !tracked.optimistic && <LaterToggle job={job} />}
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
 * The queue in the feed: a head line ("alles fertig gegen 14:51", Pausieren), the waiting rows
 * in the server's order, draggable by their grip (pointer or ↑/↓ on the grip), and
 * "Als Nächstes" per row. A long queue folds into one row for the rest.
 */
export function QueueBlock({ waiting, open, onToggle }: { waiting: QueueEntry[]; open: boolean; onToggle: () => void }) {
  const { reorderJobs, moveJobNext } = useStudio()
  const toast = useToast()
  const { finishIn, allIn, now, paused } = useQueueSchedule()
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
  // only normal jobs move: "Später rechnen" always waits behind them
  const movable = shown.filter((w) => !w.tracked.job.spaeter && !w.tracked.optimistic)
  const movableIds = movable.map((w) => w.tracked.job.id)
  const canDrag = movable.length > 1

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
      setSay(`${sheet} jetzt auf Platz ${Math.min(n, place)}`)
    } catch (err) {
      toast(`Umsortieren fehlgeschlagen: ${errorText(err)}`, 'error')
    }
  }

  const next = async (job: Job) => {
    try {
      await moveJobNext(job.id)
      setSay(`${job.sheet} kommt als Nächstes dran`)
      toast(`${job.sheet} kommt als Nächstes dran`)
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
    <div className={cx('queue', paused && 'is-paused')}>
      <div className="queue-head">
        <h3 className="queue-head__title">Warteschlange</h3>
        <span className="queue-head__eta">
          {paused
            ? 'Pausiert · der laufende Auftrag rechnet zu Ende'
            : allIn != null && waiting.length > 0
              ? `alles fertig gegen ${clockAt(allIn, now)}`
              : null}
        </span>
        <QueuePauseButton />
      </div>
      <ol className={cx('feed__queue', dragging && 'is-dragging')} aria-label="Warteschlange" ref={listRef}>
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
                      aria-label={`${w.tracked.job.sheet} verschieben, Platz ${w.position}`}
                      aria-describedby="queue-grip-hint"
                      title="Ziehen oder mit ↑ ↓ verschieben"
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
        Mit Pfeil hoch und runter verschieben, fn und Pfeil links an den Anfang, fn und Pfeil rechts ans Ende.
      </p>
      <p className="sr-only" role="status">
        {say}
      </p>
    </div>
  )
}

/**
 * "Später rechnen" for a waiting Final: it then starts only when nothing else waits, on
 * power, after a cool-down. Pressed again, it goes back into the normal queue.
 */
function LaterToggle({ job }: { job: Job }) {
  const { setJobLater } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const on = !!job.spaeter
  const label = on ? `${job.sheet} jetzt einreihen` : `${job.sheet} später rechnen (am Netzteil)`
  return (
    <IconButton
      label={label}
      title={on ? 'Wieder normal einreihen' : 'Später rechnen: am Netzteil, wenn nichts anderes wartet'}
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
  return (
    <button type="button" className="qrow qrow--more" aria-expanded={open} onClick={onToggle}>
      <ChevronDown className="qrow__chev" width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span className="qrow__more-label">
        {open ? 'Weniger anzeigen' : `${integer(count)} ${count === 1 ? 'weiterer wartet' : 'weitere warten'}`}
      </span>
      {!open && total > 0 && <span className="qrow__more-eta">~{approx(total)}</span>}
    </button>
  )
}

export function FailedTile({ job, onDismiss }: { job: Job; onDismiss: () => void }) {
  const { retryJob } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [showError, setShowError] = useState(false)
  const message = job.error || 'Die Bild-Engine hat kein Bild geliefert.'
  // the message fills the tile and scrolls only when it does not fit: then the keyboard can scroll it too
  const msgRef = useRef<HTMLParagraphElement>(null)
  const [scrolls, setScrolls] = useState(false)
  useEffect(() => {
    const el = msgRef.current
    if (!el) return
    const check = () => setScrolls(el.scrollHeight > el.clientHeight + 1)
    check()
    const ro = new ResizeObserver(check)
    ro.observe(el)
    return () => ro.disconnect()
  }, [message])
  return (
    <div className="tile tile--failed" role="group" aria-label={`${job.sheet} fehlgeschlagen`}>
      <div className="tile__job">
        <div className="tile__job-top">
          <span className="tile__failed-icon" aria-hidden>
            <CircleAlert width={15} height={15} />
          </span>
          <span className="tile__job-sheet tile__job-sheet--err">
            <span>{job.sheet}</span> <span className="tile__job-err">fehlgeschlagen</span>
          </span>
          <IconButton label={`Meldung zu ${job.sheet} ausblenden`} size="sm" onClick={onDismiss} className="tile__dismiss">
            <X width={15} height={15} aria-hidden />
          </IconButton>
        </div>
        <p
          ref={msgRef}
          className="tile__job-prompt"
          title={message}
          tabIndex={scrolls ? 0 : undefined}
          role={scrolls ? 'region' : undefined}
          aria-label={scrolls ? `Meldung zu ${job.sheet}` : undefined}
        >
          {message}
        </p>
        <div className="tile__job-foot">
          <button
            type="button"
            className="btn btn--secondary btn--xs"
            disabled={busy}
            title="Gleicher Prompt, gleicher Seed, gleiche Größe"
            onClick={async () => {
              setBusy(true)
              try {
                const again = await retryJob(job)
                toast(`${again.sheet} · erneut in der Warteschlange`)
                onDismiss()
              } catch (err) {
                toast(`Erneut starten fehlgeschlagen: ${errorText(err)}`, 'error')
              } finally {
                setBusy(false)
              }
            }}
          >
            {busy ? <Spinner size={13} /> : <RotateCw width={13} height={13} aria-hidden />}
            Erneut
          </button>
          <button type="button" className="link-btn tile__more" aria-label={`Meldung zu ${job.sheet}`} onClick={() => setShowError(true)}>
            Meldung
          </button>
        </div>
      </div>
      <ConfirmDialog
        open={showError}
        title={`${job.sheet} fehlgeschlagen`}
        confirmLabel="Kopieren"
        cancelLabel="Schließen"
        onCancel={() => setShowError(false)}
        onConfirm={async () => {
          if (await copyText(message)) toast('Meldung kopiert')
        }}
      >
        <p className="confirm__message">{message}</p>
      </ConfirmDialog>
    </div>
  )
}
