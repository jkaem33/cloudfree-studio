import { useEffect, useId, useRef, useState } from 'react'
import { RotateCw, ShieldAlert, ShieldCheck } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { NetCheck, SecurityStatus as Security } from '../api/types'
import { useStudio } from '../state/studio'
import { parseDate } from '../lib/format'
import { ConfirmDialog, cx, usePresence, useToast } from './ui'

type Tone = 'ok' | 'warn' | 'idle'

/** "14:02" today, "15.12., 14:02" before. */
function when(iso: string | null | undefined): string {
  const d = parseDate(iso)
  if (!d) return ''
  const time = d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' })
  const today = new Date()
  if (d.toDateString() === today.toDateString()) return time
  return `${d.toLocaleDateString('de-DE', { day: 'numeric', month: 'numeric' })}, ${time}`
}

/** Long model paths may break after a slash or underscore, never inside a word. */
function breakable(path: string) {
  return path.split(/(?<=[/_])/).map((part, i) => (
    <span key={i}>
      {i > 0 && <wbr />}
      {part}
    </span>
  ))
}

function samples(n: number) {
  return n === 1 ? '1 Probe' : `${n.toLocaleString('de-DE')} Proben`
}

function files(n: number) {
  return n === 1 ? '1 Datei' : `${n.toLocaleString('de-DE')} Dateien`
}

function netLine(name: string, c: NetCheck | null) {
  if (!c) return null
  return `${name}: ${when(c.at)}, ${samples(c.samples)}${c.clean ? '' : ', Befund'}`
}

function Check({ tone, name, children }: { tone: Tone; name: string; children?: React.ReactNode }) {
  return (
    <li className={cx('sec-check', `is-${tone}`)}>
      <span className={cx('dot', `dot--${tone}`)} aria-hidden />
      <div className="sec-check__text">
        <p className="sec-check__name">
          <span className="sr-only">{tone === 'ok' ? 'In Ordnung: ' : tone === 'warn' ? 'Achtung: ' : ''}</span>
          {name}
        </p>
        {children}
      </div>
    </li>
  )
}

/** What the footer row says: the first problem, otherwise the promise that holds. */
function summary(s: Security | undefined): { label: string; tone: Tone } {
  if (!s) return { label: 'Nur auf diesem Mac', tone: 'idle' }
  if (s.network.state === 'verkehr') return { label: 'Netzverkehr entdeckt', tone: 'warn' }
  if (s.integrity.engine.state === 'abweichend') return { label: 'Bild-Engine verändert', tone: 'warn' }
  if (s.integrity.models.state === 'abweichend') return { label: 'Modelle verändert', tone: 'warn' }
  return { label: 'Nur auf diesem Mac', tone: 'ok' }
}

/**
 * Sidebar footer: what keeps Studio on this Mac. Opens upward into a read-only card with
 * four checks (loopback only, no network traffic, engine checksum, model manifest).
 */
export function SecurityStatus() {
  const { status, connection } = useStudio()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [fresh, setFresh] = useState<Security | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [confirmError, setConfirmError] = useState<string | null>(null)
  const { mounted, closing } = usePresence(open, 120)
  const wrap = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const popId = useId()

  // the status stream carries the checks; a direct poll fills in progress while the card is open
  const security = fresh ?? status?.security
  useEffect(() => setFresh(null), [status?.security])
  const checking = security?.integrity.models.state === 'prueft' || security?.network.active
  useEffect(() => {
    if (!open || !checking) return
    const t = window.setInterval(() => {
      api.security().then(setFresh, () => {})
    }, 1500)
    return () => window.clearInterval(t)
  }, [open, checking])

  useEffect(() => {
    if (!open) return
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    requestAnimationFrame(() => pop.current?.focus())
    const onDown = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || document.querySelector('dialog[open]')) return
      e.stopPropagation()
      setOpen(false)
      const back =
        opener && opener.isConnected && !opener.closest('[hidden], [inert]') && !pop.current?.contains(opener)
          ? opener
          : wrap.current?.querySelector<HTMLButtonElement>('.engine-row')
      back?.focus()
    }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey, true)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey, true)
    }
  }, [open])

  const { label, tone } = connection === 'offline' ? { label: 'Nur auf diesem Mac', tone: 'idle' as Tone } : summary(security)
  const Icon = tone === 'warn' ? ShieldAlert : ShieldCheck

  const verify = async () => {
    setBusy(true)
    try {
      setFresh(await api.verifyModels())
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 409)) toast(err instanceof Error ? err.message : 'Prüfen ging nicht.', 'error')
    } finally {
      setBusy(false)
    }
  }

  const accept = async () => {
    setBusy(true)
    setConfirmError(null)
    try {
      setFresh(await api.acceptModels())
      setConfirm(false)
      toast('Stand übernommen. Cloudfree Studio rechnet die Prüfsummen neu.')
    } catch (err) {
      setConfirmError(err instanceof Error ? err.message : 'Übernehmen ging nicht.')
    } finally {
      setBusy(false)
    }
  }

  const host = typeof window !== 'undefined' ? window.location.host : 'localhost:8790'
  const net = security?.network
  const engine = security?.integrity.engine
  const models = security?.integrity.models

  return (
    <div className="engine sec" ref={wrap}>
      <button
        type="button"
        className={cx('engine-row', tone === 'warn' && 'is-warn')}
        aria-expanded={open}
        aria-controls={popId}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        title="Sicherheit: nur lokal, Netzverkehr, Prüfsummen"
      >
        <span className={cx('dot', `dot--${tone}`)} aria-hidden />
        <span className="engine-row__label">
          <span className="sr-only">Sicherheit: </span>
          {label}
        </span>
        <Icon className="engine-row__icon" width={16} height={16} strokeWidth={1.75} aria-hidden />
      </button>

      {mounted && (
        <div
          ref={pop}
          id={popId}
          className="pop engine-pop sec-pop"
          role="dialog"
          aria-label="Sicherheit"
          tabIndex={-1}
          data-closing={closing || undefined}
        >
          <p className="pop__title">Sicherheit</p>

          {!security ? (
            <p className="engine-pop__note">
              {connection === 'offline' ? 'Cloudfree Studio ist nicht erreichbar.' : 'Zustand wird geladen …'}
            </p>
          ) : (
            <ul className="sec-list">
              <Check tone="ok" name="Nur auf diesem Mac">
                <p className="sec-check__detail">Erreichbar unter {host}, nicht im WLAN. Kein Login nötig.</p>
              </Check>

              {net && (
                <Check
                  tone={net.state === 'verkehr' ? 'warn' : net.state === 'sauber' ? 'ok' : 'idle'}
                  name={
                    net.state === 'verkehr'
                      ? 'Netzverkehr entdeckt'
                      : net.state === 'nicht_verfuegbar'
                        ? 'Netzverkehr nicht prüfbar'
                        : 'Kein Netzverkehr'
                  }
                >
                  {net.state === 'nicht_verfuegbar' ? (
                    <p className="sec-check__detail">lsof fehlt auf diesem Mac, die Stichprobe läuft nicht.</p>
                  ) : net.state === 'ungeprueft' && !net.active ? (
                    <p className="sec-check__detail">Wird beim nächsten Render oder bei der nächsten Chat-Antwort geprüft.</p>
                  ) : (
                    <p className="sec-check__detail">
                      {net.active && <span className="sec-check__live">Prüft gerade … </span>}
                      {[netLine('Letzter Render', net.render), netLine('Letzte Chat-Antwort', net.chat)]
                        .filter(Boolean)
                        .map((line) => (
                          <span key={line} className="sec-check__line">
                            {line}
                          </span>
                        ))}
                    </p>
                  )}
                  {net.state === 'verkehr' && (
                    <ul className="sec-check__files" aria-label="Befunde">
                      {[...(net.render?.findings ?? []), ...(net.chat?.findings ?? [])].map((f, i) => (
                        <li key={`${f.command}-${f.address}-${i}`}>
                          {f.command} {f.kind === 'verbindung' ? 'nach' : 'offen auf'} {f.address}
                        </li>
                      ))}
                    </ul>
                  )}
                </Check>
              )}

              {engine && (
                <Check
                  tone={engine.state === 'ok' ? 'ok' : engine.state === 'abweichend' ? 'warn' : 'idle'}
                  name={
                    engine.state === 'abweichend'
                      ? 'Bild-Engine verändert'
                      : engine.state === 'fehlt'
                        ? 'Bild-Engine fehlt'
                        : engine.state === 'ungeprueft'
                          ? 'Bild-Engine nicht geprüft'
                          : 'Bild-Engine geprüft'
                  }
                >
                  <p className="sec-check__detail">
                    {engine.state === 'ok' && <>Prüfsumme stimmt mit der geprüften Fassung überein.</>}
                    {engine.state === 'abweichend' && (
                      <>Die Prüfsumme stimmt nicht mit der geprüften Fassung überein. Bildaufträge sind gesperrt.</>
                    )}
                    {engine.state === 'fehlt' && <>Das Programm ist nicht da, es gibt nichts zu prüfen.</>}
                    {engine.state === 'ungeprueft' && <>Für diese Engine ist keine Prüfsumme hinterlegt.</>}
                  </p>
                  {engine.sha256 && <p className="sec-check__hash">sha256 {engine.sha256}</p>}
                </Check>
              )}

              {models && (
                <Check
                  tone={models.state === 'ok' ? 'ok' : models.state === 'abweichend' ? 'warn' : 'idle'}
                  name={
                    models.state === 'abweichend'
                      ? 'Modelle verändert'
                      : models.state === 'prueft'
                        ? 'Modelle werden geprüft'
                        : models.state === 'leer'
                          ? 'Keine Modelle gefunden'
                          : 'Modelle geprüft'
                  }
                >
                  <p className="sec-check__detail">
                    {models.state === 'prueft' ? (
                      <>
                        Prüfsummen werden berechnet
                        {models.progress != null ? `, ${Math.round(models.progress * 100)} %` : ' …'}. Läuft nur, wenn
                        nichts rechnet.
                      </>
                    ) : models.state === 'leer' ? (
                      <>Im Ordner modelle liegen keine Gewichtsdateien.</>
                    ) : (
                      <>
                        {files(models.files)} im Manifest
                        {models.last_full_check ? `, zuletzt ganz geprüft ${when(models.last_full_check)}` : ''}.
                      </>
                    )}
                  </p>
                  {models.problems.length > 0 && (
                    <ul className="sec-check__files" aria-label="Abweichende Dateien">
                      {models.problems.map((p) => (
                        <li key={p.file}>
                          <span className="sec-check__path">{breakable(p.file)}</span>
                          <span className="sec-check__problem">{p.problem}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  <div className="sec-check__actions">
                    <button
                      type="button"
                      className="link-btn"
                      onClick={verify}
                      disabled={busy || models.state === 'prueft'}
                    >
                      <RotateCw width={13} height={13} aria-hidden /> Jetzt prüfen
                    </button>
                    {models.state === 'abweichend' && (
                      <button type="button" className="link-btn link-btn--muted" onClick={() => setConfirm(true)} disabled={busy}>
                        Stand übernehmen …
                      </button>
                    )}
                  </div>
                </Check>
              )}
            </ul>
          )}

          <p className="engine-pop__note">
            Den Netzverkehr prüft Cloudfree Studio alle 2 s, solange ein Bild rechnet oder Qwen antwortet. Das ist eine Stichprobe,
            kein Filter.
          </p>
        </div>
      )}

      <ConfirmDialog
        open={confirm}
        title="Aktuellen Stand übernehmen?"
        confirmLabel="Übernehmen"
        busy={busy}
        error={confirmError}
        onConfirm={accept}
        onCancel={() => {
          setConfirm(false)
          setConfirmError(null)
        }}
      >
        Cloudfree Studio nimmt die Modelldateien, wie sie jetzt sind, als neue Referenz und rechnet alle Prüfsummen neu. Mach das
        nur, wenn du ein Modell absichtlich ersetzt hast.
      </ConfirmDialog>
    </div>
  )
}
