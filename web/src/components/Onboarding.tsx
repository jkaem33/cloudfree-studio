import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { CircleCheck } from 'lucide-react'
import { modelsApi, type Model, type PresetName, type Recommendations } from '../api/models'
import { MODELS_EVENT, errorText, useStudio } from '../state/studio'
import { SETUP_EVENT, openModelsPage, useModelList } from '../state/models'
import {
  DISK_MARGIN_BYTES,
  backendText,
  downloadOrder,
  etaText,
  firstChatBytes,
  firstPreset,
  formatBytes,
  formatPercent,
  formatRam,
  graphicsCard,
  jobErrorText,
  jobFraction,
  licenseNotice,
  minimalIsBetter,
  nextPace,
  noImages,
  onlyProcessor,
  presetHint,
  quickChat,
  roughTime,
  runningPreset,
  setProgress,
  shouldOnboard,
  shownPresets,
  stateLabel,
  TYPICAL_MBIT,
  type Pace,
  type SetProgress,
} from '../lib/models'
import { useLanguageNotice } from './FirstLanguage'
import { BrandMark, ErrorNote, Segmented, Spinner, cx, useAnnounce, useToast, useToastHost } from './ui'
import { LicenseLink } from './Models'
import { getLang, setLang, t as translate, tDynamic, useLang, useT, type Lang } from '../i18n'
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
 * The small chat model answers until the large one is there. Kept across a reload, so the change
 * also happens when the welcome screen is long closed; gone as soon as the person picks a model.
 */
const NEXT_CHAT_KEY = 'studio.onboarding.nextChat'
interface NextChat {
  small: string
  big: string
}
function nextChat(): NextChat | null {
  try {
    const v = JSON.parse(localStorage.getItem(NEXT_CHAT_KEY) ?? 'null') as NextChat | null
    return v && typeof v.small === 'string' && typeof v.big === 'string' ? v : null
  } catch {
    return null
  }
}
function setNextChat(v: NextChat | null) {
  try {
    if (v) localStorage.setItem(NEXT_CHAT_KEY, JSON.stringify(v))
    else localStorage.removeItem(NEXT_CHAT_KEY)
  } catch {
    /* private mode: a restart of Studio uses the large model anyway */
  }
}

/** Moves the chat from the small model to the large one once it is installed and nobody waits for an answer. */
function useNextChat(paused: boolean) {
  const { status } = useStudio()
  const toast = useToast()
  const active = status?.models?.active_chat ?? null
  const idle = status?.llm?.state === 'unloaded'
  const [installed, setInstalled] = useState(false)
  useEffect(() => {
    const next = nextChat()
    if (!next) return
    let ended = false
    void modelsApi.list().then((l) => !ended && setInstalled(l.models.some((m) => m.id === next.big && m.state === 'installed'))).catch(() => undefined)
    return () => {
      ended = true
    }
  }, [])
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent).detail as { id?: string; state?: string } | undefined
      if (d?.state === 'installed' && d.id && d.id === nextChat()?.big) setInstalled(true)
    }
    window.addEventListener(MODELS_EVENT, on)
    return () => window.removeEventListener(MODELS_EVENT, on)
  }, [])
  useEffect(() => {
    const next = nextChat()
    if (!next || paused || !active) return
    if (active === next.big) {
      setNextChat(null)
      toast(translate('models.onboarding.bigChatReady'))
    } else if (active !== next.small) setNextChat(null)
    else if (installed && idle) void modelsApi.setActiveChat(next.big).catch(() => undefined)
  }, [active, idle, installed, paused, toast])
}

/**
 * First-run onboarding: shown while no chat model is installed (status.models.needs_setup) and
 * the person has not finished it. Language, a hardware summary, the recommended set for this
 * computer (sizes, licenses), one button to download it, and the progress until it is ready. The
 * chat can start as soon as its model is there; the rest loads in the background.
 * After this, nobody needs a terminal: everything else lives on the Models page.
 */
/** `suppressed`: the Models page is open, so the person manages models there already. */
export function Onboarding({ onFinish, suppressed = false }: { onFinish: () => void; suppressed?: boolean }) {
  const { status, connection } = useStudio()
  const needsSetup = !status?.enterprise && !!status?.models?.needs_setup
  const [rec, setRec] = useState<Recommendations | null>(null)
  const [setAside, setSetAside] = useState(setAsideNow)
  const [open, setOpen] = useState(false)
  const { keep: keepLanguage } = useLanguageNotice()

  useNextChat(open)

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

  // "See the selection" on the Models page: the same screen again, also after "Later"
  useEffect(() => {
    const on = () => {
      if (connection === 'offline') return
      void modelsApi.recommendations().then((r) => {
        setRec(r)
        setOpen(true)
      }).catch(() => undefined)
    }
    window.addEventListener(SETUP_EVENT, on)
    return () => window.removeEventListener(SETUP_EVENT, on)
  }, [connection])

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
        keepLanguage()
        try {
          sessionStorage.setItem(LATER_KEY, '1')
        } catch {
          /* private mode: it just asks again next time */
        }
        setSetAside(true)
        setOpen(false)
      }}
      onDone={() => {
        keepLanguage()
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

/** No byte for so long: the connection stalls, and nobody knows how long the rest takes. */
const STALL_MS = 15_000
/** After an error, the chat model is asked for again. */
const CHAT_RETRY_MS = 5000

/**
 * Time left for the whole set, from the measured speed of its downloads; null while it is unknown,
 * while the connection stalls, and while a part of the set has stopped (then it does not get done).
 */
function useTimeLeft(models: Model[], ids: string[] | null, progress: SetProgress | null): string | null {
  const pace = useRef<Pace | null>(null)
  const [left, setLeft] = useState<number | null>(null)
  const running = !!progress?.running && !progress.stopped
  const remaining = progress ? progress.bytesTotal - progress.bytesDone : 0
  const loading = models.find((m) => m.state === 'downloading' && ids?.includes(m.id))
  const active = running && !!loading
  const speed = loading?.job?.speed_bps ?? null
  useEffect(() => {
    if (!running) pace.current = null
    else if (speed) pace.current = nextPace(pace.current, speed, remaining, Date.now())
    setLeft(pace.current?.left ?? null)
    if (!active) return
    const timer = window.setTimeout(() => {
      pace.current = null
      setLeft(null)
    }, STALL_MS)
    return () => window.clearTimeout(timer)
  }, [running, active, speed, remaining])
  return etaText(left)
}

function OnboardingDialog({ initial, onLater, onDone }: { initial: Recommendations; onLater: () => void; onDone: () => void }) {
  const tr = useT()
  const lang = useLang()
  const language = useLanguageNotice()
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
  const { list, replace } = useModelList(true)
  const [preset, setPreset] = useState<PresetName>(() => firstPreset(initial))
  const [accepted, setAccepted] = useState(false)
  const [started, setStarted] = useState<PresetName | null>(null)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [chatError, setChatError] = useState<string | null>(null)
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
  // a set that is already on its way (after a reload of the page) shows its progress
  // that another window started: its downloads arrive one by one, so a larger set can follow a smaller one
  const [seen, setSeen] = useState<PresetName | null>(null)
  const found = started || starting ? null : runningPreset(rec, models)
  const grown = found && (!seen || rec.presets[found].ids.length > rec.presets[seen].ids.length)
  if (grown) setSeen(found)
  const underway = started ?? (grown ? found : seen)
  const p = rec.presets[underway ?? preset]
  const runningIds = underway ? p.ids : null
  const progress = runningIds ? setProgress(models, runningIds) : null
  const phase: 'choose' | 'progress' | 'ready' = progress?.done ? 'ready' : runningIds ? 'progress' : 'choose'
  const timeLeft = useTimeLeft(models, runningIds, progress)

  // "Download" goes away with its step: a keyboard and a screen reader go on at the new heading
  const titleRef = useRef<HTMLHeadingElement>(null)
  const shownPhase = useRef(phase)
  useEffect(() => {
    if (shownPhase.current !== phase && focusIsNowhere()) titleRef.current?.focus()
    shownPhase.current = phase
  }, [phase])

  const chat = p.chat ? byId.get(p.chat) : undefined
  const chatInstalled = phase !== 'choose' && chat?.state === 'installed' && chat.requires.every((r) => r.installed || byId.get(r.id)?.state === 'installed')
  const chatActive = !!p.chat && list?.active.chat === p.chat
  // The server uses the new chat model right after the download. If it did not, ask for it until it does.
  const chatId = p.chat
  useEffect(() => {
    if (!chatId || !chatInstalled || chatActive) return
    let ended = false
    const ask = () =>
      modelsApi.setActiveChat(chatId).then(
        () => setChatError(null),
        (err) => {
          if (ended) return
          setChatError(errorText(err))
          timer = window.setTimeout(ask, CHAT_RETRY_MS)
        },
      )
    let timer = window.setTimeout(ask, 1500)
    return () => {
      ended = true
      window.clearTimeout(timer)
      setChatError(null)
    }
  }, [chatId, chatInstalled, chatActive])
  // the small model of the set is there first: with it the chat can start while the large one loads
  const quick = useMemo(() => {
    const small = p.extras.map((id) => byId.get(id)).find((m) => m?.roles?.includes('chat') && m.id !== p.chat)
    const main = p.chat ? byId.get(p.chat) : undefined
    return small && main && small.size_bytes * 3 < main.size_bytes ? small : undefined
  }, [p, byId])
  const quickReady = !!quick && !chatInstalled && quick.state === 'installed' && list?.active.chat === quick.id
  // the wait that counts: until the first message, not until everything is here
  const firstModel = quick ?? chat
  const firstIds = useMemo(() => (underway && firstModel ? [firstModel.id, ...firstModel.requires.map((q) => q.id)] : null), [underway, firstModel])
  const firstLeft = useTimeLeft(models, firstIds, firstIds ? setProgress(models, firstIds) : null)
  const chatReady = phase === 'progress' && ((chatInstalled && chatActive) || quickReady)

  const needsLicense = p.licenses.length > 0 && !accepted
  const free = rec.disk_free_bytes
  const lacksDisk = !p.fits_disk
  // one number for the card, the total and the button: what is still to download
  const size = (n: PresetName) => formatBytes(rec.presets[n].remaining_bytes || rec.presets[n].download_bytes)
  const nothingToDo = p.remaining_bytes === 0 && p.ids.every((id) => byId.get(id)?.state === 'installed')
  const withoutImages = noImages(rec)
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
      const small = quickChat(rec, preset, models)
      setNextChat(small && p.chat ? { small, big: p.chat } : null)
      for (const id of downloadOrder(rec, preset, models)) {
        replace((await modelsApi.download(id, p.licenses.includes(id))).model)
        setStarted(preset)
      }
      setStarted(preset)
      announce(translate('models.onboarding.progressTitle'))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setStarting(false)
    }
  }

  const resumeStopped = async () => {
    if (!underway) return
    setError(null)
    try {
      for (const id of downloadOrder(rec, underway, models)) await modelsApi.resume(id)
      // The button leaves as soon as the download runs and would take the focus along
      titleRef.current?.focus()
    } catch (err) {
      setError(errorText(err))
    }
  }

  const hw = rec.hardware
  const gpu = graphicsCard(hw)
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

  const computer = [gpu?.name ?? hw.gpus[0]?.name ?? null, hw.ram_bytes ? tr('models.hardware.memory', { size: formatRam(hw.ram_bytes) }) : null].filter(Boolean).join(', ')
  // before the download: how long it takes on an ordinary line, and when the chat can start
  const firstBytes = firstChatBytes(rec, preset, models)
  const loadBytes = p.remaining_bytes || p.download_bytes
  const timing =
    firstBytes > 0 && firstBytes * 1.5 < loadBytes
      ? tr('models.onboarding.timeFirst', { mbit: TYPICAL_MBIT, first: roughTime(firstBytes), time: roughTime(loadBytes) })
      : tr('models.onboarding.time', { mbit: TYPICAL_MBIT, time: roughTime(loadBytes) })
  const partName = (m: Model) => m.id === quick?.id ? tr('models.onboarding.part.first') : tDynamic(`models.onboarding.part.${m.role}`, undefined, m.name)

  const presetLabel = (n: PresetName) =>
    n === 'recommended' ? tr('models.onboarding.presets.recommended') : n === 'without_extras' ? tr('models.onboarding.presets.without_extras') : tr('models.onboarding.presets.minimal')
  const progressText = progress
    ? [tr('models.onboarding.progressLine', { done: formatBytes(progress.bytesDone), total: formatBytes(progress.bytesTotal) }), timeLeft].filter(Boolean).join(' · ')
    : ''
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
          <div className="ob__top">
            <div className="ob__brand">
              <BrandMark size={32} />
              <h1 className="ob__title" id={titleId}>
                {phase === 'ready' ? tr('models.onboarding.readyTitle') : tr('models.onboarding.title')}
              </h1>
            </div>
            <Segmented<Lang>
              name="onboarding-language"
              label={tr('common.language.title')}
              value={lang}
              onChange={chooseLang}
              size="sm"
              options={[
                { value: 'en', label: <span lang="en">{tr('common.language.en')}</span> },
                { value: 'de', label: <span lang="de">{tr('common.language.de')}</span> },
              ]}
            />
          </div>
          <p className="ob__lead" id={leadId}>
            {phase === 'choose' ? tr('models.onboarding.lead') : phase === 'progress' && !chatReady ? (firstLeft ? tr('models.onboarding.leadProgressEta', { eta: firstLeft }) : tr('models.onboarding.leadProgress')) : tr('models.onboarding.leadReady')}
          </p>
          {language.text && <p className="ob__note">{language.text}</p>}
        </div>

        {phase === 'choose' && (
          <section className="ob__sec" aria-labelledby={`${titleId}-choose`}>
            <h2 className="ob__h" id={`${titleId}-choose`}>
              {computer ? tr('models.onboarding.chooseFor', { computer }) : tr('models.onboarding.choose')}
            </h2>
            <fieldset className="ob__presets">
              <legend className="sr-only">{tr('models.onboarding.choose')}</legend>
              {shownPresets(rec).map((n) => (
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
                  <span className="ob__preset-hint">{presetHint(rec, n)}</span>
                  <span className="ob__preset-size">{size(n)}</span>
                </label>
              ))}
            </fieldset>
            {nothingToDo ? <p className="ob__total">{tr('models.onboarding.nothing')}</p> : <p className="ob__total">{timing}</p>}
            {onlyProcessor(rec) && <p className="ob__note">{tr('models.onboarding.onlyProcessor')}</p>}
            {withoutImages && <p className="ob__note">{tr(`models.onboarding.noImages.${withoutImages}`)}</p>}
            {notHere.length > 0 && <p className="ob__note">{tr('platform.onboarding.notHere', { features: featureList(notHere) })}</p>}
            {minimalIsBetter(rec, preset) && (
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
            <details className="ob__more">
              <summary>{tr('models.onboarding.list')}</summary>
              <ul className="ob__items">
                {shownOrder(p, quick?.id).map((id) => {
                  const m = byId.get(id)
                  if (!m) return null
                  return (
                    <li key={id} className="ob__item">
                      <span className="ob__item-name">
                        {partName(m)}
                        <small>
                          {m.name} · {m.variant}. <LicenseLink license={m.license} />
                        </small>
                      </span>
                      <span className="ob__item-size">{m.state === 'installed' ? stateLabel(m) : formatBytes(m.size_bytes)}</span>
                    </li>
                  )
                })}
              </ul>
              <p className="ob__total">
                {p.remaining_bytes < p.download_bytes && p.remaining_bytes > 0
                  ? tr('models.onboarding.totalMissing', { size: size(preset), total: formatBytes(p.download_bytes) })
                  : tr('models.onboarding.total', { size: size(preset) })}
              </p>
              <p className="ob__note">
                {tr('models.onboarding.hardwareTitle')}: {hwLine}. {tr('models.hardware.backend', { backend: backendText(rec.backend) })}
              </p>
            </details>
          </section>
        )}

        {phase !== 'choose' && progress && runningIds && (
          <section className="ob__sec ob__progress" aria-labelledby={`${titleId}-prog`}>
            {phase === 'ready' && (
              <div className="ob__ready" role="status">
                <CircleCheck width={20} height={20} strokeWidth={1.75} aria-hidden />
                <span>
                  <strong>{tr('models.onboarding.readyTitle')}</strong>
                  {chat ? tr('models.onboarding.readyBody', { name: chat.name }) : tr('models.onboarding.readyBodyNoChat')}
                </span>
              </div>
            )}
            {chatReady && (
              <div className="ob__ready" role="status">
                <CircleCheck width={20} height={20} strokeWidth={1.75} aria-hidden />
                <span>
                  <strong>{tr('models.onboarding.chatReadyTitle')}</strong>
                  {tr(quickReady ? 'models.onboarding.quickReadyBody' : 'models.onboarding.chatReadyBody')}
                </span>
              </div>
            )}
            {phase === 'progress' && (
              <>
                <h2 className="ob__h" id={`${titleId}-prog`} ref={titleRef} tabIndex={-1}>
                  {tr('models.onboarding.progressTitle')}
                </h2>
                <p className="ob__progress-line">
                  <span>{progressText}</span>
                  <span>{formatPercent(progress.fraction)}</span>
                </p>
                <div
                  className="bar"
                  role="progressbar"
                  aria-label={tr('models.onboarding.progressAria')}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={Math.round(progress.fraction * 100)}
                  aria-valuetext={`${formatPercent(progress.fraction)} · ${progressText}`}
                >
                  <i style={{ transform: `scaleX(${progress.fraction})` }} />
                </div>
              </>
            )}
            <ul className="ob__items">
              {shownOrder(p, quick?.id).map((id) => {
                const m = byId.get(id)
                if (!m) return null
                const frac = jobFraction(m.job)
                const tone = m.state === 'installed' ? 'ok' : m.state === 'failed' ? 'err' : m.state === 'paused' ? 'wait' : null
                return (
                  <li key={id} className="ob__item">
                    <span className="ob__item-name">
                      {partName(m)}
                      <small>{m.state === 'failed' ? jobErrorText(m.job?.error) : m.name}</small>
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
            {phase === 'progress' && progress.stopped && !starting && <p className="ob__note ob__note--wait" role="alert">{tr('models.onboarding.failedNote')}</p>}
            {phase === 'progress' && progress.running && <p className="ob__note">{tr('models.onboarding.keepOpen')}</p>}
          </section>
        )}
        {(error ?? chatError) && <ErrorNote>{error ?? chatError}</ErrorNote>}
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
                  setStarted(preset)
                  return
                }
                void start()
              }}
            >
              {starting && <Spinner size={14} />}
              {tr('models.onboarding.start', { size: size(preset) })}
            </button>
          </>
        )}
        {phase === 'progress' && (
          <>
            <button type="button" className="btn btn--secondary ob__foot-start" onClick={onLater}>
              {tr('models.onboarding.hide')}
            </button>
            {progress?.stopped && !starting && (
              <button type="button" className={cx('btn', chatReady ? 'btn--secondary' : 'btn--primary')} onClick={() => void resumeStopped()}>
                {tr('models.onboarding.resumeAll')}
              </button>
            )}
            {chatReady && (
              <button type="button" className="btn btn--primary" onClick={onDone}>
                {tr('models.onboarding.chatNow')}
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

/** The set as a person reads it and as it loads: the chat, the images, the extras, then the engines they need. */
function shownOrder(p: { ids: string[]; chat: string | null; image: string | null; extras: string[]; engines: string[] }, quick?: string): string[] {
  const first = [quick, p.chat, p.image, ...p.extras, ...p.engines].filter((x): x is string => !!x && p.ids.includes(x))
  return [...new Set([...first, ...p.ids])]
}
