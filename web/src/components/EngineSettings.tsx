import { useEffect, useId, useRef, useState } from 'react'
import { Info } from 'lucide-react'
import type { EngineEstimate, EngineStatus, Preset } from '../api/types'
import { useStudio } from '../state/studio'
import { PRESET_LABEL, approx, engineName, engineProblem } from '../lib/format'
import { ENGINE_SETTINGS_EVENT, cx, usePresence } from './ui'
import { t, useT } from '../i18n'

/** Time for one preset as the server reports it (measured runs or a guide value). */
function estimate(e: EngineStatus, preset: Preset): EngineEstimate | null {
  const est = e.estimates?.[preset]
  if (!est || typeof est !== 'object' || !(est.seconds > 0)) return null
  return est
}

function runs(n: number) {
  return t('shell.ops.runs', { count: n })
}

/**
 * One time row: "~44 s · 9 runs" when measured, "~4 min · guide value" when nothing has
 * run at this size yet. Same formatter as the composer's draft/final segment.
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

/**
 * Sidebar footer: the image engine and its state. Opens upward from the footer into a
 * read-only status card (readiness, version, learned Draft and Final times).
 */
export function EngineSettings() {
  const { status, connection } = useStudio()
  const tr = useT()
  const [open, setOpen] = useState(false)
  const { mounted, closing } = usePresence(open, 120)
  const wrap = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const popId = useId()

  const engine = status?.engine
  const label = engineName(engine)
  const tone = connection === 'offline' ? 'err' : !engine ? 'idle' : engine.ready ? 'ok' : 'warn'
  // the state in words, not only as the dot's colour
  const stateText = tone === 'err' ? tr('shell.engine.unreachable') : tone === 'warn' ? tr('shell.engine.notReady') : ''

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

  const entwurf = engine ? estimate(engine, 'entwurf') : null
  const final = engine ? estimate(engine, 'final') : null
  const known = entwurf != null || final != null
  const problem = engine && !engine.ready ? (engineProblem(engine) ?? tr('shell.engine.notReadyTitle')) : null
  const missing = engine && !engine.ready ? engine.models_missing : []

  return (
    <div className="engine" ref={wrap}>
      <button
        type="button"
        className={cx('engine-row', tone === 'err' && 'is-err')}
        aria-expanded={open}
        aria-controls={popId}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        title={problem ?? tr('shell.engine.rowTitle')}
      >
        <span className={cx('dot', `dot--${tone}`)} aria-hidden />
        <span className="engine-row__label">
          <span className="sr-only">{tr('shell.engine.srPrefix')}</span>
          {label}
          {tone === 'ok' && <span className="sr-only">{tr('shell.engine.srReady')}</span>}
        </span>
        {stateText && (
          <span className="engine-row__state">
            <span className="sr-only">, </span>
            {stateText}
          </span>
        )}
        <Info className="engine-row__icon" width={16} height={16} strokeWidth={1.75} aria-hidden />
      </button>

      {mounted && (
        <div
          ref={pop}
          id={popId}
          className="pop engine-pop"
          role="dialog"
          aria-label={tr('shell.word.imageEngine')}
          tabIndex={-1}
          data-closing={closing || undefined}
        >
          <p className="pop__title">{tr('shell.word.imageEngine')}</p>

          {!engine ? (
            <p className="engine-pop__note">
              {connection === 'offline' ? tr('shell.word.unreachable') : tr('shell.word.loadingState')}
            </p>
          ) : (
            <div className="engine-pop__body">
              {/* the footer row already names the engine: here only its version (no third "Draw Things Engine") */}
              {engine.version && (
                <div className="engine-pop__id">
                  <span className="engine-pop__label">{tr('shell.engine.version')}</span>
                  <span className="engine-pop__version">{engine.version}</span>
                </div>
              )}
              <p className={cx('engine-pop__state', engine.ready ? 'is-ready' : 'is-problem')}>
                <span className={cx('dot', engine.ready ? 'dot--ok' : 'dot--warn')} aria-hidden />
                <span>{engine.ready ? tr('shell.engine.ready') : problem}</span>
              </p>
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
              {known ? (
                <dl className="engine-pop__times">
                  <TimeRow name={PRESET_LABEL.entwurf} est={entwurf} />
                  <TimeRow name={PRESET_LABEL.final} est={final} />
                </dl>
              ) : (
                <p className="engine-pop__unmeasured">{tr('shell.engine.noTimes')}</p>
              )}
            </div>
          )}

          <p className="engine-pop__note">{tr('shell.engine.note')}</p>
        </div>
      )}
    </div>
  )
}
