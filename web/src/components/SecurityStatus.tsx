import { useEffect, useId, useRef, useState } from 'react'
import { RotateCw, ShieldAlert, ShieldCheck } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { NetCheck, SecurityStatus as Security, Status } from '../api/types'
import { useStudio } from '../state/studio'
import { hourStyle, parseDate } from '../lib/format'
import { plain } from '../lib/plainText'
import { ConfirmDialog, cx, usePresence, useToast } from './ui'
import { dateFormat, t, useT } from '../i18n'

type Tone = 'ok' | 'warn' | 'idle'

/** "2:02 PM" today, "12/15, 2:02 PM" before (German "14:02", "15.12., 14:02"). */
function when(iso: string | null | undefined): string {
  const d = parseDate(iso)
  if (!d) return ''
  const time = dateFormat({ hour: hourStyle(), minute: '2-digit' }).format(d)
  const today = new Date()
  if (d.toDateString() === today.toDateString()) return time
  return `${dateFormat({ day: 'numeric', month: 'numeric' }).format(d)}, ${time}`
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

function netLine(name: string, c: NetCheck | null) {
  if (!c) return null
  return t(c.clean ? 'shell.security.netLine' : 'shell.security.netLineFinding', {
    name,
    when: when(c.at),
    samples: t('shell.security.samples', { count: c.samples }),
  })
}

function Check({ tone, name, children }: { tone: Tone; name: string; children?: React.ReactNode }) {
  const tr = useT()
  return (
    <li className={cx('sec-check', `is-${tone}`)}>
      <span className={cx('dot', `dot--${tone}`)} aria-hidden />
      <div className="sec-check__text">
        <p className="sec-check__name">
          <span className="sr-only">{tone === 'ok' ? tr('shell.word.toneOk') : tone === 'warn' ? tr('shell.word.toneWarn') : ''}</span>
          {name}
        </p>
        {children}
      </div>
    </li>
  )
}

/** What the footer row says: the first problem, otherwise the promise that holds. */
function summary(s: Security | undefined): { label: string; tone: Tone } {
  if (!s) return { label: t('shell.security.localOnly'), tone: 'idle' }
  if (s.network.state === 'verkehr') return { label: t('shell.security.traffic'), tone: 'warn' }
  if (s.integrity.engine.state === 'abweichend') return { label: t('shell.security.engineChanged'), tone: 'warn' }
  if (s.integrity.models.state === 'abweichend') return { label: t('shell.security.modelsChanged'), tone: 'warn' }
  return { label: t('shell.security.localOnly'), tone: 'ok' }
}

/** The checks found nothing, and no mode is on that the sidebar should name. */
export const securityQuiet = (status: Status | null | undefined) =>
  summary(status?.security).tone !== 'warn' && !(status?.protection?.switchable ? status.protection.mode !== 'standard' : status?.enterprise)

/**
 * Sidebar footer: what keeps Studio on this Mac. Opens upward into a read-only card with
 * four checks (loopback only, no network traffic, engine checksum, model manifest).
 */
export function SecurityStatus() {
  const { status, connection } = useStudio()
  const toast = useToast()
  const tr = useT()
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

  const { label, tone } = connection === 'offline' ? { label: tr('shell.security.localOnly'), tone: 'idle' as Tone } : summary(security)
  const Icon = tone === 'warn' ? ShieldAlert : ShieldCheck
  const modeName = status?.protection?.switchable ? tr(`models.workspace.mode_${status.protection.mode}`)
    : status?.enterprise ? tr('models.workspace.enterprise') : null

  const verify = async () => {
    setBusy(true)
    try {
      setFresh(await api.verifyModels())
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 409)) toast(err instanceof Error ? err.message : t('shell.security.verifyFailed'), 'error')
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
      toast(t('shell.security.accepted'))
    } catch (err) {
      setConfirmError(err instanceof Error ? err.message : t('shell.security.acceptFailed'))
    } finally {
      setBusy(false)
    }
  }

  const host = typeof window !== 'undefined' ? window.location.host : 'localhost:8790'
  const net = security?.network
  const engine = security?.integrity.engine
  const models = security?.integrity.models
  // the model manager's downloads (newer servers): their connections are no finding
  const downloading = !!(net as { download_active?: boolean } | undefined)?.download_active

  return (
    <div className="engine sec" data-quiet={(tone !== 'warn' && securityQuiet(status)) || undefined} ref={wrap}>
      <button
        type="button"
        className={cx('engine-row', tone === 'warn' && 'is-warn')}
        aria-expanded={open}
        aria-controls={popId}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        title={tr('shell.security.rowTitle')}
      >
        <span className={cx('dot', `dot--${tone}`)} aria-hidden />
        <span className="engine-row__label">
          <span className="sr-only">{tr('shell.security.srPrefix')}</span>
          {label}
        </span>
        {modeName && (
          <span className="engine-row__state engine-row__state--mode">
            <span className="sr-only">, </span>
            {modeName}
          </span>
        )}
        <Icon className="engine-row__icon" width={16} height={16} strokeWidth={1.75} aria-hidden />
      </button>

      {mounted && (
        <div
          ref={pop}
          id={popId}
          className="pop engine-pop sec-pop"
          role="dialog"
          aria-label={tr('shell.word.security')}
          tabIndex={-1}
          data-closing={closing || undefined}
        >
          <p className="pop__title">{tr('shell.word.security')}</p>

          {!security ? (
            <p className="engine-pop__note">
              {connection === 'offline' ? tr('shell.word.unreachable') : tr('shell.word.loadingState')}
            </p>
          ) : (
            <ul className="sec-list">
              <Check tone="ok" name={tr('shell.security.localOnly')}>
                <p className="sec-check__detail">{tr('shell.security.reachable', { host })}</p>
              </Check>

              {net && (
                <Check
                  tone={net.state === 'verkehr' ? 'warn' : net.state === 'sauber' ? 'ok' : 'idle'}
                  name={
                    net.state === 'verkehr'
                      ? tr('shell.security.traffic')
                      : net.state === 'nicht_verfuegbar'
                        ? tr('shell.security.notCheckable')
                        : tr('shell.security.noTraffic')
                  }
                >
                  {net.state === 'nicht_verfuegbar' ? (
                    <p className="sec-check__detail">{tr('shell.security.lsofMissing')}</p>
                  ) : net.state === 'ungeprueft' && !net.active ? (
                    <p className="sec-check__detail">{tr('shell.security.nextCheck')}</p>
                  ) : (
                    <p className="sec-check__detail">
                      {net.active && <span className="sec-check__live">{tr('shell.security.checkingNow')}</span>}
                      {[netLine(tr('shell.security.lastRender'), net.render), netLine(tr('shell.security.lastChat'), net.chat)]
                        .filter(Boolean)
                        .map((line) => (
                          <span key={line} className="sec-check__line">
                            {line}
                          </span>
                        ))}
                    </p>
                  )}
                  {downloading && <p className="sec-check__detail">{tr('shell.security.downloadActive')}</p>}
                  {!!status?.connections?.running.length && <p className="sec-check__detail">{tr('connect.mcp.watch', { names: status.connections.running.map(plain).join(', ') })}</p>}
                  {net.state === 'verkehr' && (
                    <ul className="sec-check__files" aria-label={tr('shell.security.findings')}>
                      {[...(net.render?.findings ?? []), ...(net.chat?.findings ?? [])].map((f, i) => (
                        <li key={`${f.command}-${f.address}-${i}`}>
                          {tr(f.kind === 'verbindung' ? 'shell.security.findingTo' : 'shell.security.findingOpen', {
                            command: f.command,
                            address: f.address,
                          })}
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
                      ? tr('shell.security.engineChanged')
                      : engine.state === 'fehlt'
                        ? tr('shell.security.engineMissing')
                        : engine.state === 'ungeprueft'
                          ? tr('shell.security.engineUnchecked')
                          : tr('shell.security.engineChecked')
                  }
                >
                  <p className="sec-check__detail">
                    {engine.state === 'ok' && tr('shell.security.engineOk')}
                    {engine.state === 'abweichend' && tr('shell.security.engineDiffers')}
                    {engine.state === 'fehlt' && tr('shell.security.engineAbsent')}
                    {engine.state === 'ungeprueft' && tr('shell.security.engineNoSum')}
                  </p>
                  {engine.sha256 && <p className="sec-check__hash">sha256 {engine.sha256}</p>}
                </Check>
              )}

              {models && (
                <Check
                  tone={models.state === 'ok' ? 'ok' : models.state === 'abweichend' ? 'warn' : 'idle'}
                  name={
                    models.state === 'abweichend'
                      ? tr('shell.security.modelsChanged')
                      : models.state === 'prueft'
                        ? tr('shell.security.modelsChecking')
                        : models.state === 'leer'
                          ? tr('shell.security.modelsNone')
                          : tr('shell.security.modelsChecked')
                  }
                >
                  <p className="sec-check__detail">
                    {models.state === 'prueft'
                      ? models.progress != null
                        ? tr('shell.security.computing', { pct: tr('common.unit.percent', { n: Math.round(models.progress * 100) }) })
                        : tr('shell.security.computingNoPct')
                      : models.state === 'leer'
                        ? tr('shell.security.modelsEmpty')
                        : models.last_full_check
                          ? tr('shell.security.inManifestChecked', {
                              files: tr('shell.security.files', { count: models.files }),
                              when: when(models.last_full_check),
                            })
                          : tr('shell.security.inManifest', { files: tr('shell.security.files', { count: models.files }) })}
                  </p>
                  {models.problems.length > 0 && (
                    <ul className="sec-check__files" aria-label={tr('shell.security.changedFiles')}>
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
                      <RotateCw width={13} height={13} aria-hidden /> {tr('shell.word.checkNow')}
                    </button>
                    {models.state === 'abweichend' && (
                      <button type="button" className="link-btn link-btn--muted" onClick={() => setConfirm(true)} disabled={busy}>
                        {tr('shell.security.accept')}
                      </button>
                    )}
                  </div>
                </Check>
              )}
            </ul>
          )}

          <p className="engine-pop__note">{tr('shell.security.note')}</p>
        </div>
      )}

      <ConfirmDialog
        open={confirm}
        title={tr('shell.security.confirmTitle')}
        confirmLabel={tr('shell.security.confirmLabel')}
        busy={busy}
        error={confirmError}
        onConfirm={accept}
        onCancel={() => {
          setConfirm(false)
          setConfirmError(null)
        }}
      >
        {tr('shell.security.confirmBody')}
      </ConfirmDialog>
    </div>
  )
}
