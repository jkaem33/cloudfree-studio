import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { CircleCheck } from 'lucide-react'
import { modelsApi, type Model, type PresetName, type Recommendations } from '../api/models'
import { errorText, useStudio } from '../state/studio'
import { openModelsPage, useModelList } from '../state/models'
import {
  DISK_MARGIN_BYTES,
  PRESET_NAMES,
  backendText,
  downloadOrder,
  fitLabel,
  fitTone,
  formatBytes,
  formatPercent,
  formatRam,
  isBusy,
  jobErrorText,
  jobFraction,
  licenseNotice,
  setProgress,
  shouldOnboard,
  stateLabel,
} from '../lib/models'
import { BrandMark, ErrorNote, Segmented, Spinner, cx, useAnnounce, useToastHost } from './ui'
import { LicenseLink } from './Models'
import { getLang, setLang, t as translate, useLang, useT, type Lang } from '../i18n'
import { featureList, isMacUI, platformOff } from '../lib/platform'
import '../styles/models.css'

/** "Later" holds for this browser session; the next start asks again while no chat model exists. */
const LATER_KEY = 'studio.onboarding.later'

function setAsideNow(): boolean {
  try {
    return sessionStorage.getItem(LATER_KEY) === '1'
  } catch {
    return false
  }
}

/**
 * First-run onboarding: shown while no chat model is installed (status.models.needs_setup) and
 * the person has not finished it. Language, a hardware summary, the recommended set for this
 * computer (sizes, licenses), one button to download it, and the progress until it is ready.
 * After this, nobody needs a terminal: everything else lives on the Models page.
 */
/** `suppressed`: the Models page is open, so the person manages models there already. */
export function Onboarding({ onFinish, suppressed = false }: { onFinish: () => void; suppressed?: boolean }) {
  const { status, connection } = useStudio()
  const needsSetup = !status?.enterprise && !!status?.models?.needs_setup
  const [rec, setRec] = useState<Recommendations | null>(null)
  const [setAside, setSetAside] = useState(setAsideNow)
  const [open, setOpen] = useState(false)

  // ask the server once it says setup is needed (onboarding_done lives there)
  useEffect(() => {
    if (!needsSetup || setAside || open || suppressed || connection === 'offline') return
    let cancelled = false
    modelsApi
      .recommendations()
      .then((r) => {
        if (cancelled) return
        setRec(r)
        if (shouldOnboard({ needs_setup: r.needs_setup }, r.onboarding_done, setAsideNow())) setOpen(true)
      })
      .catch(() => {
        /* no onboarding without the server; the Models page still works */
      })
    return () => {
      cancelled = true
    }
  }, [needsSetup, setAside, open, suppressed, connection])

  // The dialog opened on its own, so there is no control to give the focus back to: the input is next
  const wasOpen = useRef(false)
  useEffect(() => {
    if (wasOpen.current && !open && focusIsNowhere())
      (document.getElementById('composer-input') ?? document.getElementById('image-prompt'))?.focus()
    wasOpen.current = open
  }, [open])

  if (!open || !rec) return null
  return (
    <OnboardingDialog
      initial={rec}
      onLater={() => {
        try {
          sessionStorage.setItem(LATER_KEY, '1')
        } catch {
          /* private mode: it just asks again next time */
        }
        setSetAside(true)
        setOpen(false)
      }}
      onDone={() => {
        setOpen(false)
        setSetAside(true)
        void modelsApi.finishOnboarding(true).catch(() => undefined)
        onFinish()
      }}
    />
  )
}

/** A control that disappeared leaves the focus on the page or, in WebKit, on the dialog. */
const focusIsNowhere = () => document.activeElement === document.body || document.activeElement instanceof HTMLDialogElement

function OnboardingDialog({ initial, onLater, onDone }: { initial: Recommendations; onLater: () => void; onDone: () => void }) {
  const tr = useT()
  const lang = useLang()
  const { patchSettings, connection, status } = useStudio()
  const announce = useAnnounce()
  // Windows/Linux: name once what this version does not have here (images on an ARM processor)
  const notHere = isMacUI(status) ? [] : platformOff(status?.features)
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const leadId = useId()
  const licId = useId()
  const blockId = useId()
  const licRef = useRef<HTMLInputElement>(null)
  const [rec, setRec] = useState(initial)
  const { list } = useModelList(true)
  const [preset, setPreset] = useState<PresetName>(() => firstFitting(initial))
  const [accepted, setAccepted] = useState(false)
  const [started, setStarted] = useState<string[] | null>(null)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useToastHost(ref)

  // descriptions and texts come from the server in the UI language
  useEffect(() => {
    let cancelled = false
    modelsApi
      .recommendations()
      .then((r) => !cancelled && setRec(r))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [lang])

  useEffect(() => {
    const d = ref.current
    if (d && !d.open) {
      d.showModal()
      // It would start on the first language, also when the other one is chosen: Space would change it
      d.querySelector<HTMLElement>('[role=radio][aria-checked=true]')?.focus()
    }
    return () => {
      if (d?.open) d.close()
    }
  }, [])

  const models = useMemo(() => list?.models ?? [], [list])
  const byId = useMemo(() => new Map(models.map((m) => [m.id, m])), [models])
  const p = rec.presets[preset]
  // a set that is already on its way (after a reload of the page) shows its progress
  const runningIds = useMemo(() => {
    if (started) return started
    const ids = p.ids.filter((id) => {
      const m = byId.get(id)
      return !!m && (isBusy(m) || m.state === 'paused' || m.state === 'failed')
    })
    return ids.length ? p.ids : null
  }, [started, p.ids, byId])
  const progress = runningIds ? setProgress(models, runningIds) : null
  const phase: 'choose' | 'progress' | 'ready' = progress?.done ? 'ready' : runningIds ? 'progress' : 'choose'

  // "Download" goes away with its step: a keyboard and a screen reader go on at the new heading
  const titleRef = useRef<HTMLHeadingElement>(null)
  const shownPhase = useRef(phase)
  useEffect(() => {
    if (shownPhase.current !== phase && focusIsNowhere()) titleRef.current?.focus()
    shownPhase.current = phase
  }, [phase])

  // the chosen chat model becomes the chat model once it is there (a helper model that can
  // also chat, as in "Minimal", is not made active by the server on its own)
  const chatId = rec.presets[preset].chat
  const activeChat = list?.active.chat ?? null
  const activating = useRef(false)
  useEffect(() => {
    if (phase !== 'ready' || !chatId || activeChat === chatId || activating.current) return
    if (byId.get(chatId)?.state !== 'installed') return
    activating.current = true
    modelsApi.setActiveChat(chatId).catch((err) => {
      activating.current = false
      setError(errorText(err))
    })
  }, [phase, chatId, activeChat, byId])

  const needsLicense = p.licenses.length > 0 && !accepted
  const free = rec.disk_free_bytes
  const lacksDisk = !p.fits_disk
  // The chat model of the chosen set does not fit this computer well (too large, CPU only, …).
  const chatFit = p.chat ? rec.chat.find((c) => c.id === p.chat)?.fit : undefined
  const chatFitsBadly = !!chatFit && chatFit !== 'good' && chatFit !== 'tight'
  const nothingToDo = p.missing_bytes === 0 && p.ids.every((id) => byId.get(id)?.state === 'installed')
  const blocked = needsLicense || lacksDisk || starting || connection === 'offline'

  const chooseLang = (next: Lang) => {
    if (next === getLang()) return
    setLang(next)
    announce(translate('common.language.changed'))
    if (connection !== 'offline') patchSettings({ language: next }).catch(() => undefined)
  }

  const start = async () => {
    if (blocked) {
      // The license can lie below the edge of the list: go there instead of doing nothing
      if (!starting && !lacksDisk && connection !== 'offline') {
        licRef.current?.focus()
        licRef.current?.scrollIntoView?.({ block: 'center' })
      }
      return
    }
    setStarting(true)
    setError(null)
    try {
      for (const id of p.licenses) await modelsApi.acceptLicense(id, true)
      const order = downloadOrder(rec, preset, models)
      for (const id of order) await modelsApi.download(id, p.licenses.includes(id))
      setStarted(p.ids)
      announce(translate('models.onboarding.progressTitle'))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setStarting(false)
    }
  }

  const resumeStopped = async () => {
    if (!runningIds) return
    setError(null)
    try {
      for (const id of runningIds) {
        const m = byId.get(id)
        if (m && (m.state === 'paused' || m.state === 'failed' || m.state === 'partial' || m.state === 'not_installed')) await modelsApi.resume(id)
      }
      // The button leaves as soon as the download runs and would take the focus along
      titleRef.current?.focus()
    } catch (err) {
      setError(errorText(err))
    }
  }

  const chatName = (rec.presets[preset].chat && byId.get(rec.presets[preset].chat!)?.name) || null
  const hw = rec.hardware
  const gpu = hw.gpus.find((g) => g.vendor !== 'apple' && g.vram_bytes)
  // on a PC the graphics card has its own part with its memory: do not name it twice
  const first = hw.gpus[0]?.name || hw.arch
  const hwLine = [
    gpu && !hw.apple_silicon && first === gpu.name ? hw.arch : first,
    hw.budget.unified ? tr('models.hardware.unified', { size: formatRam(hw.ram_bytes) }) : tr('models.hardware.memory', { size: formatRam(hw.ram_bytes) }),
    gpu ? tr('models.hardware.gpu', { name: gpu.name, size: formatRam(gpu.vram_bytes) }) : null,
    free != null ? tr('models.hardware.free', { size: formatBytes(free) }) : null,
  ]
    .filter(Boolean)
    .join(' · ')

  const presetLabel = (n: PresetName) =>
    n === 'recommended' ? tr('models.onboarding.presets.recommended') : n === 'without_extras' ? tr('models.onboarding.presets.without_extras') : tr('models.onboarding.presets.minimal')
  const presetHint = (n: PresetName) =>
    n === 'recommended'
      ? tr('models.onboarding.presets.recommendedHint')
      : n === 'without_extras'
        ? tr('models.onboarding.presets.without_extrasHint')
        : tr('models.onboarding.presets.minimalHint')
  const licenseModels = p.licenses.map((id) => byId.get(id)).filter((m): m is Model => !!m)

  return (
    <dialog
      ref={ref}
      className="ob"
      aria-labelledby={titleId}
      aria-describedby={leadId}
      onCancel={(e) => {
        // Esc: the same as "Later" (or "Close" while downloading)
        e.preventDefault()
        if (phase === 'ready') onDone()
        else onLater()
      }}
    >
      <div className="ob__scroll">
        <div>
          <div className="ob__brand">
            <BrandMark size={32} />
            <h1 className="ob__title" id={titleId}>
              {phase === 'ready' ? tr('models.onboarding.readyTitle') : tr('models.onboarding.title')}
            </h1>
          </div>
          <p className="ob__lead" id={leadId}>
            {tr('models.onboarding.lead')}
          </p>
        </div>

        <div className="ob__row">
          <span className="ob__h" id={`${titleId}-lang`}>
            {tr('models.onboarding.language')}
          </span>
          <Segmented<Lang>
            name="onboarding-language"
            label={tr('common.language.title')}
            value={lang}
            onChange={chooseLang}
            options={[
              { value: 'en', label: <span lang="en">{tr('common.language.en')}</span> },
              { value: 'de', label: <span lang="de">{tr('common.language.de')}</span> },
            ]}
          />
        </div>

        <section className="ob__sec" aria-labelledby={`${titleId}-hw`}>
          <h2 className="ob__h" id={`${titleId}-hw`}>
            {tr('models.onboarding.hardwareTitle')}
          </h2>
          <p className="ob__total">{hwLine}</p>
          <p className="ob__note">{tr('models.hardware.backend', { backend: backendText(rec.backend) })}</p>
          {notHere.length > 0 && <p className="ob__note">{tr('platform.onboarding.notHere', { features: featureList(notHere) })}</p>}
        </section>

        {phase === 'choose' && (
          <section className="ob__sec" aria-labelledby={`${titleId}-choose`}>
            <h2 className="ob__h" id={`${titleId}-choose`}>
              {tr('models.onboarding.choose')}
            </h2>
            <fieldset className="ob__presets">
              <legend className="sr-only">{tr('models.onboarding.choose')}</legend>
              {PRESET_NAMES.map((n) => {
                const pr = rec.presets[n]
                if (!pr.ids.length) return null
                return (
                  <label key={n} className="ob__preset">
                    <input
                      type="radio"
                      name="ob-preset"
                      value={n}
                      checked={preset === n}
                      onChange={() => {
                        setPreset(n)
                        setError(null)
                      }}
                    />
                    <span className="ob__preset-name">{presetLabel(n)}</span>
                    <span className="ob__preset-hint">{presetHint(n)}</span>
                    <span className="ob__preset-size">{formatBytes(pr.missing_bytes || pr.download_bytes)}</span>
                  </label>
                )
              })}
            </fieldset>
            <h3 className="sr-only">{tr('models.onboarding.list')}</h3>
            <ul className="ob__items">
              {shownOrder(p).map((id) => {
                const m = byId.get(id)
                if (!m) return null
                return (
                  <li key={id} className="ob__item">
                    <span className="ob__item-name">
                      {m.name} <span className="mm-row__variant">· {m.variant}</span>
                      <small>
                        {m.description} <LicenseLink license={m.license} />
                      </small>
                    </span>
                    {m.fit && <span className={cx('mm-badge', `mm-badge--${fitTone(m.fit.fit)}`)}>{fitLabel(m.fit.fit)}</span>}
                    <span className="ob__item-size">{m.state === 'installed' ? stateLabel(m) : formatBytes(m.size_bytes)}</span>
                  </li>
                )
              })}
            </ul>
            <p className="ob__total">
              {p.missing_bytes < p.download_bytes && p.missing_bytes > 0
                ? tr('models.onboarding.totalMissing', { size: formatBytes(p.missing_bytes), total: formatBytes(p.download_bytes) })
                : tr('models.onboarding.total', { size: formatBytes(p.download_bytes) })}
            </p>
            {nothingToDo && <p className="ob__note">{tr('models.onboarding.nothing')}</p>}
            {chatFitsBadly && (
              <p className="mm-warn" role="note">
                {tr('models.onboarding.noFit')}
              </p>
            )}
            {licenseModels.length > 0 && (
              <label className="ob__check" id={licId}>
                <input type="checkbox" ref={licRef} checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />
                <span>
                  {licenseModels.map((m) => (
                    <span key={m.id}>
                      {tr('models.license.acceptOnly', { license: m.license.name })} ({m.name}). {licenseNotice(m)}{' '}
                      <LicenseLink license={m.license} />
                    </span>
                  ))}
                </span>
              </label>
            )}
          </section>
        )}

        {phase !== 'choose' && progress && runningIds && (
          <section className="ob__sec ob__progress" aria-labelledby={`${titleId}-prog`}>
            {phase === 'ready' ? (
              <div className="ob__ready" role="status">
                <CircleCheck width={20} height={20} strokeWidth={1.75} aria-hidden />
                <span>
                  <strong>{tr('models.onboarding.readyTitle')}</strong>
                  {chatName ? tr('models.onboarding.readyBody', { name: chatName }) : tr('models.onboarding.readyBodyNoChat')}
                </span>
              </div>
            ) : (
              <>
                <h2 className="ob__h" id={`${titleId}-prog`} ref={titleRef} tabIndex={-1}>
                  {tr('models.onboarding.progressTitle')}
                </h2>
                <p className="ob__progress-line">
                  <span>{tr('models.onboarding.progressLine', { done: formatBytes(progress.bytesDone), total: formatBytes(progress.bytesTotal) })}</span>
                  <span>{formatPercent(progress.fraction)}</span>
                </p>
                <div
                  className="bar"
                  role="progressbar"
                  aria-label={tr('models.onboarding.progressAria')}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={Math.round(progress.fraction * 100)}
                  aria-valuetext={`${formatPercent(progress.fraction)} · ${tr('models.onboarding.progressLine', { done: formatBytes(progress.bytesDone), total: formatBytes(progress.bytesTotal) })}`}
                >
                  <i style={{ transform: `scaleX(${progress.fraction})` }} />
                </div>
              </>
            )}
            <ul className="ob__items">
              {shownOrder({ ...p, ids: runningIds }).map((id) => {
                const m = byId.get(id)
                if (!m) return null
                const frac = jobFraction(m.job)
                const tone = m.state === 'installed' ? 'ok' : m.state === 'failed' ? 'err' : m.state === 'paused' ? 'wait' : null
                return (
                  <li key={id} className="ob__item">
                    <span className="ob__item-name">
                      {m.name} <span className="mm-row__variant">· {m.variant}</span>
                      {m.state === 'failed' && <small>{jobErrorText(m.job?.error)}</small>}
                    </span>
                    <span className="ob__item-size">{formatBytes(m.size_bytes)}</span>
                    <span className={cx('ob__item-state', tone && `ob__item-state--${tone}`)}>
                      {m.state === 'installed' ? (
                        <>
                          <CircleCheck width={14} height={14} strokeWidth={2} aria-hidden />
                          {tr('models.onboarding.itemDone')}
                        </>
                      ) : m.state === 'downloading' ? (
                        <>
                          <Spinner size={12} />
                          {frac == null ? stateLabel(m) : formatPercent(frac)}
                        </>
                      ) : m.state === 'queued' ? (
                        tr('models.onboarding.itemWaiting')
                      ) : (
                        stateLabel(m)
                      )}
                    </span>
                  </li>
                )
              })}
            </ul>
            {phase === 'progress' && progress.stopped && <p className="ob__note ob__note--wait" role="alert">{tr('models.onboarding.failedNote')}</p>}
            {phase === 'progress' && <p className="ob__note">{tr('models.onboarding.keepOpen')}</p>}
          </section>
        )}
        {error && <ErrorNote>{error}</ErrorNote>}
      </div>

      <div className="ob__foot">
        {phase === 'choose' && (
          <>
            {/* why the button does nothing, always in sight next to it */}
            <p className="ob__note ob__note--wait ob__foot-reason" role="status" id={blockId}>
              {connection === 'offline' ? tr('models.onboarding.offline')
                : lacksDisk ? tr('models.onboarding.diskShort', { need: formatBytes(p.missing_bytes + DISK_MARGIN_BYTES), free: formatBytes(free) })
                  : needsLicense ? tr('models.onboarding.licenseBlocked') : ''}
            </p>
            <button type="button" className="btn btn--ghost ob__foot-start" onClick={onLater} aria-describedby={`${titleId}-later`}>
              {tr('models.onboarding.later')}
            </button>
            <span className="sr-only" id={`${titleId}-later`}>
              {tr('models.onboarding.laterHint')}
            </span>
            <button
              type="button"
              className="btn btn--secondary"
              onClick={() => {
                onLater()
                openModelsPage()
              }}
            >
              {tr('models.onboarding.individually')}
            </button>
            <button
              type="button"
              className="btn btn--primary"
              aria-disabled={blocked || nothingToDo || undefined}
              aria-describedby={blockId}
              onClick={() => {
                if (nothingToDo) {
                  setStarted(p.ids)
                  return
                }
                void start()
              }}
            >
              {starting && <Spinner size={14} />}
              {tr('models.onboarding.start', { size: formatBytes(p.missing_bytes) })}
            </button>
          </>
        )}
        {phase === 'progress' && (
          <>
            <button type="button" className="btn btn--secondary ob__foot-start" onClick={onLater}>
              {tr('models.onboarding.hide')}
            </button>
            {progress?.stopped && !progress.running && (
              <button type="button" className="btn btn--primary" onClick={() => void resumeStopped()}>
                {tr('models.onboarding.resumeAll')}
              </button>
            )}
          </>
        )}
        {phase === 'ready' && (
          <button type="button" className="btn btn--primary" onClick={onDone} autoFocus>
            {tr('models.onboarding.finish')}
          </button>
        )}
      </div>
    </dialog>
  )
}

/** The first preset whose chat model fits this computer at all (recommended on a normal Mac). */
function firstFitting(rec: Recommendations): PresetName {
  for (const n of PRESET_NAMES) {
    const pr = rec.presets[n]
    if (!pr.ids.length || !pr.chat) continue
    const chat = rec.chat.find((c) => c.id === pr.chat)
    if (!chat || chat.fit === 'good' || chat.fit === 'tight') return n
  }
  return 'minimal'
}

/** The set as a person reads it: chat model, image model, extras, then the engines they need. */
function shownOrder(p: { ids: string[]; chat: string | null; image: string | null; extras: string[]; engines: string[] }): string[] {
  const first = [p.chat, p.image, ...p.extras, ...p.engines].filter((x): x is string => !!x && p.ids.includes(x))
  return [...new Set([...first, ...p.ids])]
}
