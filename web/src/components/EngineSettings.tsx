import { useEffect, useId, useRef, useState } from 'react'
import { Info } from 'lucide-react'
import type { EngineEstimate, EngineStatus, Status } from '../api/types'
import { useStudio } from '../state/studio'
import { approx, engineName, engineProblem } from '../lib/format'
import { openModelsPage } from '../state/models'
import { ENGINE_SETTINGS_EVENT, cx, usePresence } from './ui'
import { t, useT } from '../i18n'

/** Time for one image as the server reports it (measured runs or a guide value). */
function estimate(e: EngineStatus): EngineEstimate | null {
  const est = e.estimates?.entwurf
  if (!est || typeof est !== 'object' || !(est.seconds > 0)) return null
  return est
}

function runs(n: number) {
  return t('shell.ops.runs', { count: n })
}

/**
 * One time row: "~44 s · 9 runs" when measured, "~4 min · guide value" when nothing has
 * run at this size yet. Same formatter as the composer's hint line.
 */
function TimeRow({ name, est }: { name: string; est: EngineEstimate | null }) {
  const tr = useT()
  const guide = !est || est.source !== 'gemessen' || est.count < 1
  return (
    <div>
      <dt>{name}</dt>
      <dd
        className={cx(guide && 'is-guide')}
        title={
          !est
            ? undefined
            : guide
              ? tr('shell.engine.guideTitle')
              : tr('shell.engine.measuredTitle', { count: est.count })
        }
      >
        {est ? (
          <>
            <span className="engine-pop__time">~{approx(est.seconds)}</span>
            <span className="engine-pop__basis">{guide ? tr('shell.engine.guide') : runs(est.count)}</span>
          </>
        ) : (
          '–'
        )}
      </dd>
    </div>
  )
}

export function engineTone(status: Status | null | undefined, connection: string) {
  if (connection === 'offline') return 'err'
  return !status?.engine ? 'idle' : status.engine.ready ? 'ok' : 'warn'
}

/** True: nothing to make pictures with is installed yet. Then the card leads to the image models. */
const notSetUp = (status: Status | null | undefined) => {
  const reason = status?.features?.images?.reason
  return reason === 'engine_missing' || reason === 'model_missing' || !!status?.engine?.models_missing.length
}

/**
 * Sidebar footer: can Studio make pictures? In plain words; the name and the version of the engine
 * and the learned time for one image stand in the card that opens upward from the footer.
 */
export function EngineSettings({ quiet }: {
  /** Nobody makes pictures right now: the row waits behind "Status". */
  quiet?: boolean
}) {
  const { status, connection } = useStudio()
  const tr = useT()
  const [open, setOpen] = useState(false)
  const { mounted, closing } = usePresence(open, 120)
  const wrap = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const popId = useId()

  const engine = status?.engine
  const tone = engineTone(status, connection)
  const setUp = tone === 'warn' && notSetUp(status)
  // the state in words, not only as the dot's colour
  const label =
    tone === 'ok'
      ? tr('shell.engine.picturesReady')
      : setUp
        ? tr('shell.engine.picturesSetUp')
        : tone === 'warn'
          ? tr('shell.engine.picturesProblem')
          : tone === 'err'
            ? tr('shell.engine.unreachable')
            : tr('shell.engine.pictures')

  // "Details" in the composer and the footer's warning open this popover
  useEffect(() => {
    const onOpen = () => setOpen(true)
    window.addEventListener(ENGINE_SETTINGS_EVENT, onOpen)
    return () => window.removeEventListener(ENGINE_SETTINGS_EVENT, onOpen)
  }, [])

  useEffect(() => {
    if (!open) return
    // where the popover was opened from (footer row, footer warning, composer "Details")
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    requestAnimationFrame(() => pop.current?.focus())
    const onDown = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
        // back to the opener; the footer row if it is gone or behind the phone drawer
        const back =
          opener && opener.isConnected && !opener.closest('[hidden], [inert]') && !pop.current?.contains(opener)
            ? opener
            : wrap.current?.querySelector<HTMLButtonElement>('.engine-row')
        back?.focus()
      }
    }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey, true)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey, true)
    }
  }, [open])

  const time = engine ? estimate(engine) : null
  const problem = engine && !engine.ready ? (engineProblem(engine) ?? tr('shell.engine.notReadyTitle')) : null
  const missing = engine && !engine.ready ? engine.models_missing : []

  return (
    <div className="engine" data-quiet={quiet || tone !== 'warn' || undefined} ref={wrap}>
      <button
        type="button"
        className={cx('engine-row', tone === 'err' && 'is-err')}
        aria-expanded={open}
        aria-controls={popId}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        title={tr('shell.engine.rowTitle')}
      >
        <span className={cx('dot', `dot--${tone}`)} aria-hidden />
        <span className="engine-row__label">{label}</span>
        <Info className="engine-row__icon" width={16} height={16} strokeWidth={1.75} aria-hidden />
      </button>

      {mounted && (
        <div
          ref={pop}
          id={popId}
          className="pop engine-pop"
          role="dialog"
          aria-label={tr('shell.engine.pictures')}
          tabIndex={-1}
          data-closing={closing || undefined}
        >
          <p className="pop__title">{tr('shell.engine.pictures')}</p>

          {!engine ? (
            <p className="engine-pop__note">
              {connection === 'offline' ? tr('shell.word.unreachable') : tr('shell.word.loadingState')}
            </p>
          ) : (
            <div className="engine-pop__body">
              <p className={cx('engine-pop__state', engine.ready ? 'is-ready' : 'is-problem')}>
                <span className={cx('dot', engine.ready ? 'dot--ok' : 'dot--warn')} aria-hidden />
                <span>{engine.ready ? tr('shell.engine.ready') : setUp ? tr('shell.engine.setUpHint') : problem}</span>
              </p>
              {setUp && (
                <button type="button" className="btn btn--primary btn--sm engine-pop__go" onClick={() => { setOpen(false); openModelsPage('image') }}>
                  {tr('shell.engine.setUp')}
                </button>
              )}
              <div className="engine-pop__id">
                <span className="engine-pop__label">{tr('shell.engine.program')}</span>
                <span className="engine-pop__version">{[engineName(engine), engine.version].filter(Boolean).join(' ')}</span>
              </div>
              {missing.length > 0 && (
                <div className="engine-pop__missing">
                  <p>{tr('shell.engine.affected', { count: missing.length })}</p>
                  <ul>
                    {missing.map((m) => (
                      <li key={m}>{m}</li>
                    ))}
                  </ul>
                </div>
              )}
              {!engine.ready ? null : time ? (
                <dl className="engine-pop__times">
                  <TimeRow name={tr('shell.word.image')} est={time} />
                </dl>
              ) : (
                <p className="engine-pop__unmeasured">{tr('shell.engine.noTimes')}</p>
              )}
            </div>
          )}

          {engine?.ready && <p className="engine-pop__note">{tr('shell.engine.note')}</p>}
        </div>
      )}
    </div>
  )
}
