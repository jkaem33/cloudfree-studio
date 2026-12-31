import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { BatteryCharging, BatteryLow, BatteryMedium, Check, CircleAlert, Copy, Download, Gauge, Plug, RotateCw, X } from 'lucide-react'
import { api, exportUrl } from '../api/client'
import type { BetriebStatus, Diagnose, RenderMetric, Status } from '../api/types'
import { useStudio } from '../state/studio'
import { approx, hourStyle, parseDate } from '../lib/format'
import { BETRIEB_EVENT, ErrorNote, IconButton, Spinner, copyText, cx, useCopyAllowed, useToastHost } from './ui'
import { dateFormat, formatList, numberFormat, t, useLang, useT } from '../i18n'
import { formatBytes } from '../lib/models'
import { MoreButtons } from './MoreSection'

type Tone = 'ok' | 'warn' | 'idle'

const GB = 1024 ** 3
const MB = 1024 ** 2
const nf1 = () => numberFormat({ maximumFractionDigits: 1, minimumFractionDigits: 1 })
const nf0 = () => numberFormat({ maximumFractionDigits: 0 })

/** Memory: "412 GB", "7.9 GB" (German "7,9 GB"), "340 MB", "12 KB". Files and disks: `formatBytes`. */
export function bytes(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return '–'
  if (n >= 100 * GB) return `${nf0().format(n / GB)} GB`
  if (n >= GB) return `${nf1().format(n / GB)} GB`
  if (n >= MB) return `${nf0().format(n / MB)} MB`
  return `${nf0().format(Math.max(1, n / 1024))} KB`
}

/** "2:02 PM" today, "12/15, 2:02 PM" before (German "14:02", "15.12., 14:02"). */
function when(iso: string | null | undefined): string {
  const d = parseDate(iso)
  if (!d) return ''
  const time = dateFormat({ hour: hourStyle(), minute: '2-digit' }).format(d)
  if (d.toDateString() === new Date().toDateString()) return time
  return `${dateFormat({ day: 'numeric', month: 'numeric' }).format(d)}, ${time}`
}

function seconds(s: number | null | undefined, digits = 1): string {
  if (s == null || !Number.isFinite(s)) return '–'
  return t('common.unit.seconds', { n: numberFormat({ maximumFractionDigits: digits, minimumFractionDigits: digits }).format(s) })
}

function powerLine(b: BetriebStatus): string {
  const { source, percent, has_battery, charging } = b.power
  if (!has_battery) return source === 'netzteil' ? t('shell.ops.power.adapter') : t('shell.ops.power.unknown')
  const pct = percent != null ? t('shell.ops.power.batteryPct', { n: percent }) : t('shell.ops.power.battery')
  if (source === 'netzteil') return t(charging ? 'shell.ops.power.adapterCharging' : 'shell.ops.power.adapterBattery', { battery: pct })
  if (source === 'akku') return t('shell.ops.power.discharging', { battery: pct })
  return pct
}

/** The folder of the copies of broken chats ("data/broken/chats/", legacy "daten/defekt/chats/"), when all lie in one. */
function copyFolder(broken: { copy?: string | null }[]): string | null {
  const dirs = new Set(broken.map((b) => (b.copy && b.copy.includes('/') ? b.copy.slice(0, b.copy.lastIndexOf('/') + 1) : null)))
  if (dirs.size !== 1) return null
  return [...dirs][0]
}

/** The footer row: the first thing that holds the queue, otherwise power and free disk. */
function summary(b: BetriebStatus | undefined, noDrive = false, noBackup = false): { label: string; tone: Tone } {
  if (!b) return { label: t('shell.ops.title'), tone: 'idle' }
  const pct = b.power.percent != null ? b.power.percent : '?'
  if (b.pause_kind === 'akku') return { label: t('shell.ops.sum.pausedBattery', { n: pct }), tone: 'warn' }
  if (b.pause_kind === 'engine') return { label: t('shell.ops.sum.pausedEngine'), tone: 'warn' }
  if (b.pause_kind === 'platz') return { label: t('shell.ops.sum.lowDisk', { free: formatBytes(b.disk.free) }), tone: 'warn' }
  if (b.broken_chats.length > 0) return { label: t('shell.ops.sum.brokenChats', { count: b.broken_chats.length }), tone: 'warn' }
  if (noDrive) return { label: t('backup.drive.summary'), tone: 'warn' }
  if (b.broken_files?.length) return { label: t('backup.files.summary', { count: b.broken_files.length }), tone: 'warn' }
  if (b.memory.pressure === 'kritisch') return { label: t('shell.ops.sum.memoryLow'), tone: 'warn' }
  if (noBackup) return { label: t('backup.auto.overdue'), tone: 'warn' }
  const disk = b.disk.free != null ? t('shell.ops.sum.free', { free: formatBytes(b.disk.free) }) : null
  const parts = (head: string) => [head, disk].filter(Boolean).join(' · ')
  if (b.power.source === 'akku') return { label: parts(t('shell.ops.power.batteryPct', { n: pct })), tone: 'ok' }
  if (b.power.source === 'netzteil' && b.power.has_battery) return { label: parts(t('shell.ops.power.adapter')), tone: 'ok' }
  return { label: parts(t('shell.ops.title')), tone: 'ok' }
}

/** Nothing holds the queue and nothing is broken. */
export const operationsQuiet = (status: Status | null | undefined) => summary(status?.betrieb, !!status?.models?.drive_missing, !!status?.backup_overdue).tone === 'ok'

function PowerIcon({ b, tone }: { b: BetriebStatus | undefined; tone: Tone }) {
  const props = { className: 'engine-row__icon', width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
  // a warning that is not about power (disk, broken chat, memory) gets the alert glyph
  if (b && b.pause_kind !== 'akku' && tone === 'warn') return <CircleAlert {...props} />
  if (!b || !b.power.has_battery) return <Gauge {...props} />
  if (b.power.source === 'netzteil') return b.power.charging ? <BatteryCharging {...props} /> : <Plug {...props} />
  if ((b.power.percent ?? 100) < 25) return <BatteryLow {...props} />
  return <BatteryMedium {...props} />
}

/**
 * Sidebar footer: power and disk in one line, warning tone when something holds the queue.
 * Opens the "Operations" dialog (state, measurements, versions, recent errors, export).
 */
export function BetriebRow() {
  const { status, connection } = useStudio()
  const tr = useT()
  const [open, setOpen] = useState(false)
  useEffect(() => {
    const on = () => setOpen(true)
    window.addEventListener(BETRIEB_EVENT, on)
    return () => window.removeEventListener(BETRIEB_EVENT, on)
  }, [])
  const b = status?.betrieb
  const plain = tr('shell.ops.title')
  const { label, tone } = connection === 'offline' ? { label: plain, tone: 'idle' as Tone } : summary(b, !!status?.models?.drive_missing, !!status?.backup_overdue)
  return (
    <div className="engine" data-quiet={tone !== 'warn' || undefined}>
      <button
        type="button"
        className={cx('engine-row', tone === 'warn' && 'is-warn')}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(true)}
        title={label === plain ? tr('shell.ops.rowTitle') : tr('shell.ops.rowTitleWith', { label })}
      >
        <span className={cx('dot', `dot--${tone}`)} aria-hidden />
        <span className="engine-row__label">
          {label !== plain && <span className="sr-only">{tr('shell.ops.srPrefix')}</span>}
          {label}
        </span>
        <PowerIcon b={b} tone={tone} />
      </button>
      <BetriebDialog open={open} onClose={() => setOpen(false)} />
    </div>
  )
}

function Row({ name, tone, children }: { name: string; tone?: Tone; children: React.ReactNode }) {
  const tr = useT()
  return (
    <div className={cx('bt-row', tone && `is-${tone}`)}>
      <dt>
        {tone && <span className={cx('dot', `dot--${tone}`)} aria-hidden />}
        {tone && <span className="sr-only">{tone === 'warn' ? tr('shell.word.toneWarn') : tone === 'ok' ? tr('shell.word.toneOk') : ''}</span>}
        {name}
      </dt>
      <dd>{children}</dd>
    </div>
  )
}

/** Parts of the archive and what each one takes on the disk. */
const EXPORT = [['chats', 'chats'], ['dateien', 'anhaenge'], ['bilder', 'bilder'], ['videos', 'videos']] as const
const USAGE_KEYS = ['bilder', 'videos', 'anhaenge', 'vorschau', 'papierkorb', 'chats', 'modelle', 'engine', 'logs', 'knowledge', 'render_cache', 'kept', 'rest'] as const satisfies readonly (keyof Diagnose['usage'])[]

function renderLine(m: RenderMetric | undefined): string {
  if (!m || !m.count) return t('shell.ops.noRun')
  const parts = [`~${approx(m.median_seconds ?? m.last?.seconds ?? 0)}`]
  if (m.median_seconds_per_step != null) parts.push(t('shell.ops.perStep', { s: seconds(m.median_seconds_per_step) }))
  parts.push(t('shell.ops.runs', { count: m.count }))
  return parts.join(' · ')
}

function pressureText(p: string): string {
  return p === 'normal' || p === 'erhoeht' || p === 'kritisch' ? t(`shell.ops.pressureLevel.${p}`) : p
}

/** Plain text for "Diagnose kopieren": numbers, versions and error lines only. */
function diagnoseText(d: Diagnose): string {
  const b = d.betrieb
  const lines = [
    t('shell.ops.diag.head', { date: dateFormat({ dateStyle: 'medium', timeStyle: 'medium' }).format(new Date()) }),
    '',
    ...d.versions.map((v) => `${v.name}: ${v.version}`),
    t(d.engine.released ? 'shell.ops.diag.engine' : 'shell.ops.diag.engineUnreleased', { version: d.engine.version ?? '–' }),
    '',
    t('shell.ops.diag.power', { line: powerLine(b) }),
    t('shell.ops.diag.memory', {
      free: bytes(b.memory.available),
      total: bytes(b.memory.total),
      pressure: b.memory.pressure ? pressureText(b.memory.pressure) : '–',
      swap: bytes(b.memory.swap_used),
    }),
    t('shell.ops.diag.disk', { free: formatBytes(b.disk.free) }),
    t('shell.ops.diag.worker', { state: b.worker.state, n: String(b.worker.restarts) }),
    t('shell.ops.diag.firstToken', {
      loaded: seconds(d.metrics.chat.median_first_token_seconds, 2),
      withLoad: seconds(d.metrics.chat.median_first_token_seconds_with_load, 1),
    }),
    `${t('shell.word.image')}: ${renderLine(d.metrics.render.entwurf)}`,
    '',
    t('shell.ops.diag.errors'),
    ...(d.errors.length ? d.errors.map((e) => `${e.at} ${e.level} ${e.source}: ${e.message}`) : [t('shell.ops.diag.none')]),
    ...d.job_errors.map((e) => t('shell.ops.diag.jobError', { at: e.at ?? '', sheet: e.sheet ?? '', message: e.message })),
  ]
  return lines.join('\n')
}

/**
 * "Operations": what keeps Studio running on this Mac. Read-only except the export. Never shows
 * prompts or chat text; the server leaves them out of /api/diagnose.
 */
export function BetriebDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { status } = useStudio()
  const tr = useT()
  const lang = useLang()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, open)
  const titleId = useId()
  const [data, setData] = useState<Diagnose | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  /** What the archive takes along. The files of the chats only come with the chats. */
  const [parts, setParts] = useState({ chats: true, dateien: true, bilder: true, videos: true })
  const wanted = { ...parts, dateien: parts.chats && parts.dateien }
  const nothing = !parts.chats && !parts.bilder && !parts.videos
  const [copied, setCopied] = useState(false)
  const mayCopy = useCopyAllowed()

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await api.diagnose())
    } catch (err) {
      setError(err instanceof Error ? err.message : t('shell.ops.loadFailed'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) {
      d.showModal()
      void load()
    }
    if (!open && d.open) d.close()
  }, [open])

  // live state from the status stream; the dialog's own fetch fills in what is not streamed
  const b = status?.betrieb ?? data?.betrieb
  const usage = data?.usage
  const exportSize = usage ? EXPORT.reduce((sum, [part, key]) => sum + (wanted[part] ? usage[key] : 0), 0) : null
  const brokenChats = b?.broken_chats ?? []
  const restarted = (b?.worker.restarts ?? 0) > 0

  // Outside the sidebar: the palette opens it while the sidebar is collapsed (display: none), and a
  // modal inside a hidden parent is invisible but still blocks the whole page.
  return createPortal(
    <dialog
      ref={ref}
      className="confirm bt-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="bt">
        <header className="bt__head">
          <h2 id={titleId} className="confirm__title">
            {tr('shell.ops.title')}
          </h2>
          <IconButton label={tr('common.action.close')} onClick={onClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>

        <div className="bt__body">
          {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}
          <MoreButtons onOpen={onClose} />

          {b && (
            <section className="bt-sec" aria-labelledby={`${titleId}-zustand`}>
              <h3 className="bt-sec__title" id={`${titleId}-zustand`}>
                {tr('shell.ops.state')}
              </h3>
              <dl className="bt-list">
                <Row name={tr('shell.ops.powerRow')} tone={b.pause_kind === 'akku' ? 'warn' : 'ok'}>
                  <span>{powerLine(b)}</span>
                  {b.pause_kind === 'akku' && <span className="bt-note bt-note--warn">{b.paused}</span>}
                </Row>
                {b.pause_kind === 'engine' && (
                  <Row name={tr('shell.word.imageEngine')} tone="warn">
                    <span className="bt-note bt-note--warn">{b.paused}</span>
                  </Row>
                )}
                <Row name={tr('shell.ops.memory')} tone={b.memory.pressure === 'kritisch' ? 'warn' : 'ok'}>
                  <span>
                    {b.memory.total
                      ? tr('shell.ops.memFreeOf', { free: bytes(b.memory.available), total: bytes(b.memory.total) })
                      : tr('shell.ops.memFree', { free: bytes(b.memory.available) })}
                    {b.memory.pressure ? ` · ${tr('shell.ops.pressure', { level: pressureText(b.memory.pressure) })}` : ''}
                  </span>
                  {b.memory.swap_used != null && <span className="bt-sub">{tr('shell.ops.swap', { size: bytes(b.memory.swap_used) })}</span>}
                </Row>
                <Row name={tr('shell.ops.disk')} tone={b.pause_kind === 'platz' ? 'warn' : 'ok'}>
                  <span>
                    {b.disk.total
                      ? tr('shell.ops.memFreeOf', { free: formatBytes(b.disk.free), total: formatBytes(b.disk.total) })
                      : tr('shell.ops.memFree', { free: formatBytes(b.disk.free) })}
                  </span>
                  {usage && (
                    <span className="bt-sub">
                      {USAGE_KEYS.filter((k) => usage[k] > 0)
                        .map((k) => `${tr(`shell.ops.usage.${k}`)} ${formatBytes(usage[k])}`)
                        .join(' · ')}
                    </span>
                  )}
                  {b.pause_kind === 'platz' && <span className="bt-note bt-note--warn">{b.paused}</span>}
                </Row>
                <Row name={tr('shell.ops.awake')} tone={b.awake.available ? 'ok' : 'idle'}>
                  <span>
                    {!b.awake.available
                      ? tr('shell.ops.awakeUnavailable')
                      : b.awake.active.length
                        ? tr('shell.ops.awakeActive', {
                            what: formatList(b.awake.active.map((a) => (a === 'bild' ? tr('shell.ops.awakeImage') : tr('shell.ops.awakeQwen')))),
                          })
                        : tr('shell.ops.awakeReady')}
                  </span>
                  <span className="bt-sub">{tr('shell.ops.awakeLid')}</span>
                </Row>
                <Row name={tr('shell.ops.worker')} tone={restarted ? 'warn' : 'ok'}>
                  <span>
                    {b.worker.state === 'working'
                      ? tr('shell.ops.working')
                      : b.worker.state === 'stopped'
                        ? tr('shell.ops.stopped')
                        : tr('shell.ops.ready')}
                    {restarted &&
                      ` · ${
                        b.worker.last_restart
                          ? tr('shell.ops.restartedLast', {
                              restarted: tr('shell.ops.restarted', { count: b.worker.restarts }),
                              when: when(b.worker.last_restart),
                            })
                          : tr('shell.ops.restarted', { count: b.worker.restarts })
                      }`}
                  </span>
                </Row>
                {status?.models?.drive_missing && (
                  <Row name={tr('backup.drive.row')} tone="warn">
                    <span className="bt-note bt-note--warn">{tr('backup.drive.text', { path: status.models.drive_missing })}</span>
                  </Row>
                )}
                {!!b.broken_files?.length && (
                  <Row name={tr('backup.files.row')} tone="warn">
                    <span>{tr('backup.files.text')}</span>
                    {b.broken_files.map((f) => (
                      <span className="bt-sub" key={f.copy}>
                        {f.copy}
                      </span>
                    ))}
                  </Row>
                )}
                {brokenChats.length > 0 && (
                  <Row name={tr('shell.ops.chats')} tone="warn">
                    <span>
                      {tr('shell.sidebar.broken', { count: brokenChats.length })}{' '}
                      {copyFolder(brokenChats) ? tr('shell.ops.copyIn', { folder: copyFolder(brokenChats) ?? '' }) : tr('shell.ops.copyBelow')}
                    </span>
                    <ul className="bt-files">
                      {brokenChats.map((c) => (
                        <li key={c.file}>{c.copy ?? c.file}</li>
                      ))}
                    </ul>
                  </Row>
                )}
              </dl>
              <p className="bt-rule">{tr('shell.ops.rule')}</p>
            </section>
          )}

          <section className="bt-sec" aria-labelledby={`${titleId}-mess`}>
            <h3 className="bt-sec__title" id={`${titleId}-mess`}>
              {tr('shell.ops.measurements')}
            </h3>
            {!data ? (
              <p className="bt-sub">{loading ? tr('common.state.loading') : '–'}</p>
            ) : (
              <dl className="bt-list">
                <Row name={tr('shell.ops.firstToken')}>
                  {data.metrics.chat.count ? (
                    <>
                      <span>
                        {data.metrics.chat.median_first_token_seconds != null
                          ? tr('shell.ops.withLoaded', { s: seconds(data.metrics.chat.median_first_token_seconds, 2) })
                          : tr('shell.ops.noLoaded')}
                        {data.metrics.chat.median_tokens_per_second != null &&
                          ` · ${tr('shell.ops.tokensPerSecond', { n: nf1().format(data.metrics.chat.median_tokens_per_second) })}`}
                      </span>
                      <span className="bt-sub">
                        {data.metrics.chat.median_first_token_seconds_with_load != null &&
                          `${tr('shell.ops.whenLoading', { s: seconds(data.metrics.chat.median_first_token_seconds_with_load, 1) })} · `}
                        {tr('shell.ops.average', { count: data.metrics.chat.count })}
                      </span>
                    </>
                  ) : (
                    <span className="bt-sub">{tr('shell.ops.noneMeasured')}</span>
                  )}
                </Row>
                <Row name={tr('shell.word.image')}>
                  <span>{renderLine(data.metrics.render.entwurf)}</span>
                </Row>
              </dl>
            )}
          </section>

          <section className="bt-sec" aria-labelledby={`${titleId}-fehler`}>
            <h3 className="bt-sec__title" id={`${titleId}-fehler`}>
              {tr('shell.ops.errors')}
            </h3>
            {!data ? (
              <p className="bt-sub">{loading ? tr('common.state.loading') : '–'}</p>
            ) : data.errors.length === 0 && data.job_errors.length === 0 ? (
              <p className="bt-sub">{tr('shell.ops.noErrors')}</p>
            ) : (
              <ul className="bt-errors">
                {data.job_errors.map((e, i) => (
                  <li key={`job-${i}`}>
                    <span className="bt-errors__at">{when(e.at)}</span>
                    <span className="bt-errors__msg">
                      <span className="bt-errors__src">{e.sheet ?? tr('shell.ops.job')}</span> {e.message}
                    </span>
                  </li>
                ))}
                {data.errors.slice(0, 12).map((e, i) => (
                  <li key={`log-${i}`} className={cx(e.level === 'fehler' && 'is-err')}>
                    <span className="bt-errors__at">{when(e.at)}</span>
                    <span className="bt-errors__msg">
                      <span className="bt-errors__src">{e.source}</span> {e.message}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {data?.log_file && <p className="bt-sub">{tr('shell.ops.logFile', { file: data.log_file })}</p>}
          </section>

          {data && (
            <section className="bt-sec" aria-labelledby={`${titleId}-versionen`}>
              <h3 className="bt-sec__title" id={`${titleId}-versionen`}>
                {tr('shell.ops.versions')}
              </h3>
              <dl className="bt-versions">
                <div>
                  <dt>{tr('shell.word.imageEngine')}</dt>
                  <dd>
                    {data.engine.version ?? '–'}
                    {!data.engine.released && <span className="bt-note--warn"> · {tr('shell.ops.notReleased')}</span>}
                  </dd>
                </div>
                {data.versions.map((v) => (
                  <div key={v.name}>
                    <dt>{v.name}</dt>
                    <dd>{v.version}</dd>
                  </div>
                ))}
              </dl>
              <p className="bt-sub bt-update">
                {withNode(tr('shell.ops.update'), 'cmd', <code>scripts/verify-engine.sh &lt;version&gt; --release</code>)}
                {data.engine.installed.length > 1 &&
                  ` ${tr('shell.ops.installed', {
                    list: data.engine.installed
                      .map((v) => (v.released ? v.version : tr('shell.ops.unchecked', { version: v.version })))
                      .join(', '),
                  })}`}
              </p>
            </section>
          )}

          <section className="bt-sec" aria-labelledby={`${titleId}-export`}>
            <h3 className="bt-sec__title" id={`${titleId}-export`}>
              {tr('shell.ops.export')}
            </h3>
            <div className="bt-export">
              {EXPORT.map(([part, key]) => (
                <label key={part} className="bt-check">
                  <input type="checkbox" checked={wanted[part]} disabled={part === 'dateien' && !parts.chats} onChange={(e) => setParts({ ...parts, [part]: e.target.checked })} />
                  {tr(`shell.ops.exportPart.${part}`)}
                  {usage && <span className="bt-check__size">{formatBytes(usage[key])}</span>}
                </label>
              ))}
              <a
                className="btn btn--secondary btn--sm"
                href={nothing ? undefined : exportUrl(wanted, lang)}
                aria-disabled={nothing}
                download
              >
                <Download width={15} height={15} aria-hidden />
                {tr('shell.ops.download')}
              </a>
            </div>
            <p className="bt-sub">
              {exportSize != null ? tr('shell.ops.zipSize', { size: formatBytes(exportSize) }) : tr('shell.ops.zip')}
            </p>
          </section>
        </div>

        <footer className="bt__foot">
          <button type="button" className="link-btn link-btn--muted" onClick={load} disabled={loading}>
            {loading ? <Spinner size={13} /> : <RotateCw width={13} height={13} aria-hidden />} {tr('shell.ops.reload')}
          </button>
          <button
            type="button"
            className="link-btn"
            hidden={!mayCopy}
            disabled={!data}
            onClick={async () => {
              if (data && (await copyText(diagnoseText({ ...data, betrieb: b ?? data.betrieb })))) {
                setCopied(true)
                window.setTimeout(() => setCopied(false), 1600)
              }
            }}
          >
            {copied ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
            {copied ? tr('common.state.copied') : tr('shell.ops.copy')}
          </button>
        </footer>
      </div>
    </dialog>,
    document.body,
  )
}

/**
 * "Render on battery?": asked once before another image model starts while the Mac runs on battery.
 * Start now, collect it for later (on power, when nothing else waits), or back out.
 */
export function AkkuDialog() {
  const { akkuAsk } = useStudio()
  const tr = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const open = !!akkuAsk
  useToastHost(ref, open)
  const paused = !!akkuAsk?.paused
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])
  const answer = (c: 'jetzt' | 'spaeter' | null) => akkuAsk?.answer(c)
  return (
    <dialog
      ref={ref}
      className="confirm"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        answer(null)
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) answer(null)
      }}
    >
      <div className="confirm__box">
        <h2 id={titleId} className="confirm__title">
          {tr('shell.battery.title')}
        </h2>
        {paused ? (
          <div className="confirm__text">{tr('shell.battery.paused', { n: akkuAsk?.percent != null ? akkuAsk.percent : '?' })}</div>
        ) : (
          <div className="confirm__text">
            {akkuAsk?.percent != null ? tr('shell.battery.onBatteryPct', { n: akkuAsk.percent }) : tr('shell.battery.onBattery')}{' '}
            {tr('shell.battery.load')} {tr('shell.battery.later')}
          </div>
        )}
        <div className="confirm__actions">
          <button type="button" className="btn btn--ghost" onClick={() => answer(null)}>
            {tr('common.action.cancel')}
          </button>
          <button type="button" className="btn btn--secondary" onClick={() => answer('jetzt')}>
            {paused ? tr('shell.battery.queue') : tr('shell.battery.anyway')}
          </button>
          <button type="button" className="btn btn--primary" onClick={() => answer('spaeter')} autoFocus>
            {tr('shell.battery.renderLater')}
          </button>
        </div>
      </div>
    </dialog>
  )
}

/** A translated sentence with one React node in place of `{name}` (e.g. a <code> command). */
function withNode(text: string, name: string, node: React.ReactNode): React.ReactNode {
  const [before, after = ''] = text.split(`{${name}}`)
  return (
    <>
      {before}
      {node}
      {after}
    </>
  )
}
