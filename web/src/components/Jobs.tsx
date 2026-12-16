import { useState, type CSSProperties } from 'react'
import { ChevronDown, CircleAlert, MoonStar, RotateCw, X } from 'lucide-react'
import { ApiError } from '../api/client'
import type { Job } from '../api/types'
import { errorText, useStudio, type TrackedJob } from '../state/studio'
import {
  PRESET_LABEL,
  approx,
  artAction,
  artLabel,
  clock,
  engineName,
  expectedSeconds,
  integer,
  isActive,
  jobProgress,
  progressLine,
  remainingLine,
  shortPrompt,
  shownPrompt,
  stepShort,
  type JobProgress,
} from '../lib/format'
import { ConfirmDialog, IconButton, Spinner, copyText, cx, useNow, useToast } from './ui'

/** Active jobs split into running (incl. model handoff) and waiting, oldest first. */
export function useActiveJobs() {
  const { jobs } = useStudio()
  const active = jobs.filter((t) => isActive(t.job))
  const waiting = active.filter((t) => t.job.state === 'wartet')
  return {
    running: active.filter((t) => t.job.state !== 'wartet'),
    // "Später rechnen" goes last: it only starts when nothing else waits
    waiting: [...waiting.filter((t) => !t.job.spaeter), ...waiting.filter((t) => t.job.spaeter)],
  }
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
  const left = remainingLine(p)
  return (
    <li>
      <button
        type="button"
        className="side-job"
        onClick={() => onShow(job.id)}
        title={shownPrompt(job)}
        aria-label={`${job.sheet} ${PRESET_LABEL[job.preset]}: ${progressLine(p)}${left ? `, ${left}` : ''}. Im Feed zeigen`}
      >
        <span className="side-job__row">
          <span className="side-job__name">{shortPrompt(shownPrompt(job), 60)}</span>
          <span className="side-job__step">
            {stepShort(p)}
            {p.remaining != null && p.kind !== 'saving' && !p.overdue && p.remaining > 0 && <> · {clock(p.remaining)}</>}
          </span>
        </span>
        <ProgressBar p={p} label={job.sheet} />
      </button>
    </li>
  )
}

export function SideJobs({ onShow }: { onShow: (id: string) => void }) {
  const { status } = useStudio()
  const { running, waiting } = useActiveJobs()
  const now = useNow(waiting.length > 0, 5000)
  if (running.length === 0 && waiting.length === 0) return null
  const headLeft = running.reduce((sum, t) => sum + (jobProgress(t.job, t.at, now).remaining ?? 0), 0)
  const totalWait =
    headLeft +
    waiting.reduce((sum, t) => sum + (t.job.expected_seconds ?? expectedSeconds(t.job.preset, t.job.width, t.job.height, status)), 0)
  return (
    <section className="side-group" aria-labelledby="side-running">
      <h2 className="sidebar__label" id="side-running">
        In Arbeit
      </h2>
      <ul className="side-jobs">
        {running.map((t) => (
          <SideRunning key={t.job.id} tracked={t} onShow={onShow} />
        ))}
        {waiting.length > 0 && (
          <li>
            <button
              type="button"
              className="side-queue"
              onClick={() => onShow(waiting[0].job.id)}
              title={`Alle fertig in ~${approx(totalWait)}`}
            >
              <span className="side-queue__label">{waiting.length === 1 ? '1 wartet' : `${integer(waiting.length)} warten`}</span>
              <span className="side-queue__eta">~{approx(totalWait)}</span>
            </button>
          </li>
        )}
      </ul>
    </section>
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
  const left = remainingLine(p)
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
        <p className="tile__job-prompt">{shownPrompt(job)}</p>
        <p className="tile__job-line">
          <span className="tile__job-long">
            <span className="tile__job-step">{progressLine(p)}</span>
            {left && <span className="tile__job-left"> · {left}</span>}
          </span>
          <span className="tile__job-short" aria-hidden>
            <span className="tile__job-step">{stepShort(p)}</span>
            {p.remaining != null && p.kind !== 'saving' && !p.overdue && p.remaining > 0 && (
              <span className="tile__job-left"> · {clock(p.remaining)}</span>
            )}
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
 */
export function WaitingRow({ tracked, position }: { tracked: TrackedJob; position: number }) {
  const { status } = useStudio()
  const { job } = tracked
  const est = job.expected_seconds ?? expectedSeconds(job.preset, job.width, job.height, status)
  const engine = status?.engine
  const engineDown = engine ? !engine.ready : false
  // short on purpose: the composer warning and the footer already say which engine and why
  const hold = job.hold ?? null
  const line = engineDown
    ? 'Engine pausiert'
    : hold
      ? hold
      : job.note
        ? job.note
        : job.spaeter
          ? 'Später rechnen'
          : `Platz ${position} · ~${approx(est)}${job.group_index && job.group_size ? ` · Variante ${job.group_index}/${job.group_size}` : ''}`
  const waitTone = engineDown || !!job.note || (!!hold && job.hold_kind !== 'spaeter')
  return (
    <div className="qrow" role="group" aria-label={`${job.sheet} wartet: ${shortPrompt(shownPrompt(job), 80)}`}>
      <JobTag job={job} />
      <span className="qrow__body">
        <span className="qrow__prompt" title={shownPrompt(job)}>
          {shownPrompt(job)}
        </span>
        <span className={cx('qrow__meta', waitTone && 'qrow__meta--wait')} title={engineDown ? `${engineName(engine)} nicht bereit` : (hold ?? job.note ?? undefined)}>
          <span className="qrow__sheet">{job.sheet}</span>
          <span className="qrow__line"> · {line}</span>
        </span>
      </span>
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
export function QueueMore({
  hidden,
  open,
  onToggle,
}: {
  hidden: TrackedJob[]
  open: boolean
  onToggle: () => void
}) {
  const { status } = useStudio()
  const total = hidden.reduce(
    (sum, t) => sum + (t.job.expected_seconds ?? expectedSeconds(t.job.preset, t.job.width, t.job.height, status)),
    0,
  )
  return (
    <button type="button" className="qrow qrow--more" aria-expanded={open} onClick={onToggle}>
      <ChevronDown className="qrow__chev" width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span className="qrow__more-label">
        {open
          ? 'Weniger anzeigen'
          : `${integer(hidden.length)} ${hidden.length === 1 ? 'weiterer wartet' : 'weitere warten'}`}
      </span>
      {!open && <span className="qrow__more-eta">~{approx(total)}</span>}
    </button>
  )
}

export function FailedTile({ job, onDismiss }: { job: Job; onDismiss: () => void }) {
  const { retryJob } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [showError, setShowError] = useState(false)
  const message = job.error || 'Die Bild-Engine hat kein Bild geliefert.'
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
        <p className="tile__job-prompt" title={message}>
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
          <button type="button" className="link-btn tile__more" onClick={() => setShowError(true)}>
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
