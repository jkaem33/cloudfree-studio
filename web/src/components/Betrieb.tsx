import { useEffect, useId, useRef, useState } from 'react'
import { BatteryCharging, BatteryLow, BatteryMedium, Check, CircleAlert, Copy, Download, Gauge, Plug, RotateCw, X } from 'lucide-react'
import { api, exportUrl } from '../api/client'
import type { BetriebStatus, Diagnose, Preset, RenderMetric } from '../api/types'
import { useStudio } from '../state/studio'
import { approx, parseDate } from '../lib/format'
import { BETRIEB_EVENT, ErrorNote, IconButton, Spinner, copyText, cx } from './ui'

type Tone = 'ok' | 'warn' | 'idle'

const GB = 1024 ** 3
const MB = 1024 ** 2
const nf1 = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 1, minimumFractionDigits: 1 })
const nf0 = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 0 })

/** "412 GB", "7,9 GB", "340 MB", "12 KB". */
export function bytes(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return '–'
  if (n >= 100 * GB) return `${nf0.format(n / GB)} GB`
  if (n >= GB) return `${nf1.format(n / GB)} GB`
  if (n >= MB) return `${nf0.format(n / MB)} MB`
  return `${nf0.format(Math.max(1, n / 1024))} KB`
}

/** "14:02" today, "15.12., 14:02" before. */
function when(iso: string | null | undefined): string {
  const d = parseDate(iso)
  if (!d) return ''
  const time = d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' })
  if (d.toDateString() === new Date().toDateString()) return time
  return `${d.toLocaleDateString('de-DE', { day: 'numeric', month: 'numeric' })}, ${time}`
}

function seconds(s: number | null | undefined, digits = 1): string {
  if (s == null || !Number.isFinite(s)) return '–'
  return `${s.toLocaleString('de-DE', { maximumFractionDigits: digits, minimumFractionDigits: digits })} s`
}

function powerLine(b: BetriebStatus): string {
  const { source, percent, has_battery, charging } = b.power
  if (!has_battery) return source === 'netzteil' ? 'Am Netzteil' : 'Unbekannt'
  const pct = percent != null ? `Akku ${percent} %` : 'Akku'
  if (source === 'netzteil') return `Am Netzteil · ${pct}${charging ? ', lädt' : ''}`
  if (source === 'akku') return `${pct}, entlädt`
  return pct
}

/** The footer row: the first thing that holds the queue, otherwise power and free disk. */
function summary(b: BetriebStatus | undefined): { label: string; tone: Tone } {
  if (!b) return { label: 'Betrieb', tone: 'idle' }
  if (b.pause_kind === 'akku') return { label: `Pausiert · Akku ${b.power.percent ?? '?'} %`, tone: 'warn' }
  if (b.pause_kind === 'engine') return { label: 'Pausiert · Engine-Prüfung', tone: 'warn' }
  if (b.pause_kind === 'platz') return { label: `Wenig Platz · ${bytes(b.disk.free)} frei`, tone: 'warn' }
  if (b.broken_chats.length > 0)
    return { label: b.broken_chats.length === 1 ? '1 Chat beschädigt' : `${b.broken_chats.length} Chats beschädigt`, tone: 'warn' }
  if (b.memory.pressure === 'kritisch') return { label: 'Arbeitsspeicher knapp', tone: 'warn' }
  const disk = b.disk.free != null ? ` · ${bytes(b.disk.free)} frei` : ''
  if (b.power.source === 'akku') return { label: `Akku ${b.power.percent ?? '?'} %${disk}`, tone: 'ok' }
  if (b.power.source === 'netzteil' && b.power.has_battery) return { label: `Am Netzteil${disk}`, tone: 'ok' }
  return { label: `Betrieb${disk}`, tone: 'ok' }
}

function PowerIcon({ b }: { b: BetriebStatus | undefined }) {
  const props = { className: 'engine-row__icon', width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
  // a warning that is not about power (disk, broken chat, memory) gets the alert glyph
  if (b && b.pause_kind !== 'akku' && summary(b).tone === 'warn') return <CircleAlert {...props} />
  if (!b || !b.power.has_battery) return <Gauge {...props} />
  if (b.power.source === 'netzteil') return b.power.charging ? <BatteryCharging {...props} /> : <Plug {...props} />
  if ((b.power.percent ?? 100) < 25) return <BatteryLow {...props} />
  return <BatteryMedium {...props} />
}

/**
 * Sidebar footer: power and disk in one line, warning tone when something holds the queue.
 * Opens the "Betrieb" dialog (state, measurements, versions, recent errors, export).
 */
export function BetriebRow() {
  const { status, connection } = useStudio()
  const [open, setOpen] = useState(false)
  useEffect(() => {
    const on = () => setOpen(true)
    window.addEventListener(BETRIEB_EVENT, on)
    return () => window.removeEventListener(BETRIEB_EVENT, on)
  }, [])
  const b = status?.betrieb
  const { label, tone } = connection === 'offline' ? { label: 'Betrieb', tone: 'idle' as Tone } : summary(b)
  return (
    <div className="engine">
      <button
        type="button"
        className={cx('engine-row', tone === 'warn' && 'is-warn')}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(true)}
        title={label === 'Betrieb' ? 'Betrieb: Akku, Speicher, Messwerte, Export' : `Betrieb: ${label} – Akku, Speicher, Messwerte, Export`}
      >
        <span className={cx('dot', `dot--${tone}`)} aria-hidden />
        <span className="engine-row__label">
          <span className="sr-only">Betrieb: </span>
          {label}
        </span>
        <PowerIcon b={b} />
      </button>
      <BetriebDialog open={open} onClose={() => setOpen(false)} />
    </div>
  )
}

function Row({ name, tone, children }: { name: string; tone?: Tone; children: React.ReactNode }) {
  return (
    <div className={cx('bt-row', tone && `is-${tone}`)}>
      <dt>
        {tone && <span className={cx('dot', `dot--${tone}`)} aria-hidden />}
        {tone && <span className="sr-only">{tone === 'warn' ? 'Achtung: ' : tone === 'ok' ? 'In Ordnung: ' : ''}</span>}
        {name}
      </dt>
      <dd>{children}</dd>
    </div>
  )
}

const USAGE_LABEL: [keyof Diagnose['usage'], string][] = [
  ['bilder', 'Bilder'],
  ['vorschau', 'Vorschau'],
  ['papierkorb', 'Papierkorb'],
  ['chats', 'Chats'],
  ['modelle', 'Modelle'],
  ['engine', 'Engine'],
  ['logs', 'Logs'],
]

function renderLine(m: RenderMetric | undefined): string {
  if (!m || !m.count) return 'Noch kein Lauf'
  const parts = [`~${approx(m.median_seconds ?? m.last?.seconds ?? 0)}`]
  if (m.median_seconds_per_step != null) parts.push(`${seconds(m.median_seconds_per_step)}/Schritt`)
  parts.push(m.count === 1 ? '1 Lauf' : `${m.count} Läufe`)
  return parts.join(' · ')
}

const PRESETS: [Preset, string][] = [
  ['entwurf', 'Entwurf'],
  ['final', 'Final'],
]

/** Plain text for "Diagnose kopieren": numbers, versions and error lines only. */
function diagnoseText(d: Diagnose): string {
  const b = d.betrieb
  const lines = [
    `Cloudfree-Studio-Diagnose ${new Date().toLocaleString('de-DE')}`,
    '',
    ...d.versions.map((v) => `${v.name}: ${v.version}`),
    `Bild-Engine: ${d.engine.version}${d.engine.released ? '' : ' (nicht freigegeben)'}`,
    '',
    `Strom: ${powerLine(b)}`,
    `Arbeitsspeicher: ${bytes(b.memory.available)} frei von ${bytes(b.memory.total)}, Speicherdruck ${b.memory.pressure ?? '–'}, Auslagerung ${bytes(b.memory.swap_used)}`,
    `Speicherplatz: ${bytes(b.disk.free)} frei`,
    `Bildrechner: ${b.worker.state}, Neustarts ${b.worker.restarts}`,
    `Bis die Antwort beginnt (Median, Qwen geladen): ${seconds(d.metrics.chat.median_first_token_seconds, 2)}; mit Laden: ${seconds(d.metrics.chat.median_first_token_seconds_with_load, 1)}`,
    ...PRESETS.map(([k, name]) => `${name}: ${renderLine(d.metrics.render[k])}`),
    '',
    'Letzte Fehler:',
    ...(d.errors.length ? d.errors.map((e) => `${e.at} ${e.level} ${e.source}: ${e.message}`) : ['keine']),
    ...d.job_errors.map((e) => `${e.at ?? ''} Auftrag ${e.sheet ?? ''}: ${e.message}`),
  ]
  return lines.join('\n')
}

/**
 * "Betrieb": what keeps Studio running on this Mac. Read-only except the export. Never shows
 * prompts or chat text; the server leaves them out of /api/diagnose.
 */
export function BetriebDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { status } = useStudio()
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const [data, setData] = useState<Diagnose | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [withChats, setWithChats] = useState(true)
  const [withImages, setWithImages] = useState(true)
  const [copied, setCopied] = useState(false)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await api.diagnose())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Diagnose ließ sich nicht laden.')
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
  const exportSize = usage ? (withChats ? usage.chats : 0) + (withImages ? usage.bilder : 0) : null
  const brokenChats = b?.broken_chats ?? []
  const restarted = (b?.worker.restarts ?? 0) > 0

  return (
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
            Betrieb
          </h2>
          <IconButton label="Schließen" onClick={onClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>

        <div className="bt__body">
          {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}

          {b && (
            <section className="bt-sec" aria-labelledby={`${titleId}-zustand`}>
              <h3 className="bt-sec__title" id={`${titleId}-zustand`}>
                Zustand
              </h3>
              <dl className="bt-list">
                <Row name="Strom" tone={b.pause_kind === 'akku' ? 'warn' : 'ok'}>
                  <span>{powerLine(b)}</span>
                  {b.pause_kind === 'akku' && <span className="bt-note bt-note--warn">{b.paused}</span>}
                </Row>
                {b.pause_kind === 'engine' && (
                  <Row name="Bild-Engine" tone="warn">
                    <span className="bt-note bt-note--warn">{b.paused}</span>
                  </Row>
                )}
                <Row name="Arbeitsspeicher" tone={b.memory.pressure === 'kritisch' ? 'warn' : 'ok'}>
                  <span>
                    {bytes(b.memory.available)} frei
                    {b.memory.total ? ` von ${bytes(b.memory.total)}` : ''}
                    {b.memory.pressure ? ` · Speicherdruck ${b.memory.pressure === 'erhoeht' ? 'erhöht' : b.memory.pressure}` : ''}
                  </span>
                  {b.memory.swap_used != null && <span className="bt-sub">Auslagerung {bytes(b.memory.swap_used)}</span>}
                </Row>
                <Row name="Speicherplatz" tone={b.pause_kind === 'platz' ? 'warn' : 'ok'}>
                  <span>
                    {bytes(b.disk.free)} frei{b.disk.total ? ` von ${bytes(b.disk.total)}` : ''}
                  </span>
                  {usage && (
                    <span className="bt-sub">
                      {USAGE_LABEL.filter(([k]) => usage[k] > 0)
                        .map(([k, name]) => `${name} ${bytes(usage[k])}`)
                        .join(' · ')}
                    </span>
                  )}
                  {b.pause_kind === 'platz' && <span className="bt-note bt-note--warn">{b.paused}</span>}
                </Row>
                <Row name="Wach halten" tone={b.awake.available ? 'ok' : 'idle'}>
                  <span>
                    {!b.awake.available
                      ? 'Wachhalten nicht verfügbar (caffeinate fehlt), der Mac kann beim Rechnen einschlafen'
                      : b.awake.active.length
                        ? `Aktiv: ${b.awake.active.map((a) => (a === 'bild' ? 'Bild rechnet' : 'Qwen antwortet')).join(', ')}`
                        : 'Bereit, sobald ein Bild rechnet oder Qwen antwortet'}
                  </span>
                  <span className="bt-sub">Zugeklappt auf Akku schläft das MacBook trotzdem.</span>
                </Row>
                <Row name="Bildrechner" tone={restarted ? 'warn' : 'ok'}>
                  <span>
                    {b.worker.state === 'working'
                      ? 'Rechnet'
                      : b.worker.state === 'stopped'
                        ? 'Gestoppt'
                        : 'Bereit'}
                    {restarted &&
                      ` · ${b.worker.restarts === 1 ? 'einmal' : `${b.worker.restarts}×`} neu gestartet${b.worker.last_restart ? `, zuletzt ${when(b.worker.last_restart)}` : ''}`}
                  </span>
                </Row>
                {brokenChats.length > 0 && (
                  <Row name="Chats" tone="warn">
                    <span>
                      {brokenChats.length === 1 ? 'Ein Chat ließ sich nicht lesen.' : `${brokenChats.length} Chats ließen sich nicht lesen.`}{' '}
                      Eine Kopie liegt in daten/defekt/chats/.
                    </span>
                    <ul className="bt-files">
                      {brokenChats.map((c) => (
                        <li key={c.file}>{c.copy ?? c.file}</li>
                      ))}
                    </ul>
                  </Row>
                )}
              </dl>
              <p className="bt-rule">
                Unter 20 % Akku startet kein neuer Auftrag, am Netzteil geht es weiter. Finals mit „Später rechnen“ starten
                am Netzteil, wenn nichts anderes wartet, mit 3 min Abkühlpause dazwischen.
              </p>
            </section>
          )}

          <section className="bt-sec" aria-labelledby={`${titleId}-mess`}>
            <h3 className="bt-sec__title" id={`${titleId}-mess`}>
              Messwerte
            </h3>
            {!data ? (
              <p className="bt-sub">{loading ? 'Wird geladen …' : '–'}</p>
            ) : (
              <dl className="bt-list">
                <Row name="Bis die Antwort beginnt">
                  {data.metrics.chat.count ? (
                    <>
                      <span>
                        {data.metrics.chat.median_first_token_seconds != null
                          ? `${seconds(data.metrics.chat.median_first_token_seconds, 2)} mit geladenem Qwen`
                          : 'Noch keine Antwort mit geladenem Qwen'}
                        {data.metrics.chat.median_tokens_per_second != null &&
                          ` · ${nf1.format(data.metrics.chat.median_tokens_per_second)} Token/s`}
                      </span>
                      <span className="bt-sub">
                        {data.metrics.chat.median_first_token_seconds_with_load != null &&
                          `${seconds(data.metrics.chat.median_first_token_seconds_with_load, 1)} wenn Qwen erst laden muss · `}
                        Mittel der letzten {data.metrics.chat.count === 1 ? 'Antwort' : `${data.metrics.chat.count} Antworten`}
                      </span>
                    </>
                  ) : (
                    <span className="bt-sub">Noch keine Antwort gemessen</span>
                  )}
                </Row>
                {PRESETS.map(([k, name]) => (
                  <Row key={k} name={name}>
                    <span>{renderLine(data.metrics.render[k])}</span>
                  </Row>
                ))}
              </dl>
            )}
          </section>

          <section className="bt-sec" aria-labelledby={`${titleId}-fehler`}>
            <h3 className="bt-sec__title" id={`${titleId}-fehler`}>
              Letzte Fehler
            </h3>
            {!data ? (
              <p className="bt-sub">{loading ? 'Wird geladen …' : '–'}</p>
            ) : data.errors.length === 0 && data.job_errors.length === 0 ? (
              <p className="bt-sub">Keine Fehler seit dem Start.</p>
            ) : (
              <ul className="bt-errors">
                {data.job_errors.map((e, i) => (
                  <li key={`job-${i}`}>
                    <span className="bt-errors__at">{when(e.at)}</span>
                    <span className="bt-errors__msg">
                      <span className="bt-errors__src">{e.sheet ?? 'Auftrag'}</span> {e.message}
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
            {data?.log_file && <p className="bt-sub">Ausführlich in {data.log_file}</p>}
          </section>

          {data && (
            <section className="bt-sec" aria-labelledby={`${titleId}-versionen`}>
              <h3 className="bt-sec__title" id={`${titleId}-versionen`}>
                Versionen
              </h3>
              <dl className="bt-versions">
                <div>
                  <dt>Bild-Engine</dt>
                  <dd>
                    {data.engine.version}
                    {!data.engine.released && <span className="bt-note--warn"> · nicht freigegeben</span>}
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
                Neue Engine: Ordner engine/&lt;version&gt;/ anlegen, dann{' '}
                <code>scripts/engine-pruefen.sh &lt;version&gt; --freigeben</code>. Das Skript vergleicht Seed 42 mit den
                Referenzbildern und schaltet engine/aktuell erst um, wenn das Bild stimmt.
                {data.engine.installed.length > 1 &&
                  ` Installiert: ${data.engine.installed.map((v) => v.version + (v.released ? '' : ' (ungeprüft)')).join(', ')}.`}
              </p>
            </section>
          )}

          <section className="bt-sec" aria-labelledby={`${titleId}-export`}>
            <h3 className="bt-sec__title" id={`${titleId}-export`}>
              Export
            </h3>
            <div className="bt-export">
              <label className="bt-check">
                <input type="checkbox" checked={withChats} onChange={(e) => setWithChats(e.target.checked)} />
                Chats
              </label>
              <label className="bt-check">
                <input type="checkbox" checked={withImages} onChange={(e) => setWithImages(e.target.checked)} />
                Bilder mit Metadaten
              </label>
              <a
                className="btn btn--secondary btn--sm"
                href={withChats || withImages ? exportUrl({ chats: withChats, bilder: withImages }) : undefined}
                aria-disabled={!withChats && !withImages}
                download
              >
                <Download width={15} height={15} aria-hidden />
                Archiv herunterladen
              </a>
            </div>
            <p className="bt-sub">
              Ein ZIP{exportSize != null ? `, etwa ${bytes(exportSize)}` : ''}, direkt auf diesem Mac. Ohne Papierkorb,
              Logdateien und Modelle; Zugangsdaten sind nie dabei.
            </p>
          </section>
        </div>

        <footer className="bt__foot">
          <button type="button" className="link-btn link-btn--muted" onClick={load} disabled={loading}>
            {loading ? <Spinner size={13} /> : <RotateCw width={13} height={13} aria-hidden />} Neu laden
          </button>
          <button
            type="button"
            className="link-btn"
            disabled={!data}
            onClick={async () => {
              if (data && (await copyText(diagnoseText({ ...data, betrieb: b ?? data.betrieb })))) {
                setCopied(true)
                window.setTimeout(() => setCopied(false), 1600)
              }
            }}
          >
            {copied ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
            {copied ? 'Kopiert' : 'Diagnose kopieren'}
          </button>
        </footer>
      </div>
    </dialog>
  )
}

/**
 * "Final auf Akku?": asked once before a Final starts while the Mac runs on battery.
 * Start now, collect it for later (on power, when nothing else waits), or back out.
 */
export function AkkuFinalDialog() {
  const { akkuAsk, status } = useStudio()
  const finalSeconds = status?.engine?.estimates?.final?.seconds ?? status?.estimates?.final ?? null
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const open = !!akkuAsk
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
          Final auf Akku rechnen?
        </h2>
        {paused ? (
          <div className="confirm__text">
            Der Akku steht bei {akkuAsk?.percent ?? '?'} %. Unter 20 % pausiert Cloudfree Studio alle Aufträge; am Netzteil oder
            ab 25 % geht es weiter. „Einreihen“ stellt das Final in die Warteschlange, „Später rechnen“ wartet aufs
            Netzteil.
          </div>
        ) : (
          <div className="confirm__text">
            Der Mac läuft auf Akku{akkuAsk?.percent != null ? ` (${akkuAsk.percent} %)` : ''}. Ein Final hält den Chip
            {finalSeconds ? ` etwa ${approx(finalSeconds)}` : ' einige Minuten'} unter Volllast und kostet spürbar Akku. „Später rechnen“ startet es am Netzteil, sobald nichts anderes
            wartet.
          </div>
        )}
        <div className="confirm__actions">
          <button type="button" className="btn btn--ghost" onClick={() => answer(null)}>
            Abbrechen
          </button>
          <button type="button" className="btn btn--secondary" onClick={() => answer('jetzt')}>
            {paused ? 'Einreihen' : 'Trotzdem jetzt'}
          </button>
          <button type="button" className="btn btn--primary" onClick={() => answer('spaeter')} autoFocus>
            Später rechnen
          </button>
        </div>
      </div>
    </dialog>
  )
}
