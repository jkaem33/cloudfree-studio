import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ChevronDown, CircleSlash, Hourglass, ImageOff, Menu, Moon, Plus, Sparkles, Trash2, X } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type {
  Nachtschicht,
  NachtschichtEntwurf,
  NachtschichtFinal,
  NachtschichtSchaetzung,
  NachtschichtSummary,
  NachtschichtZahlen,
  StudioImage,
} from '../api/types'
import { NACHTSCHICHT_EVENT, errorText, useStudio } from '../state/studio'
import { draftOf, setDraft } from '../lib/drafts'
import { fixableOnModelsPage } from '../lib/platform'
import { SIZES, approx, chatDate, hourStyle, integer, jobProgress, parseDate, progressLine, remainingLine } from '../lib/format'
import { MoreItems, openImage, shortList } from './BigIdeas'
import { useActiveProjekt } from './Projects'
import { StartExamples, StartMissing, StartSteps } from './Starts'
import { ConfirmDialog, ErrorNote, IconButton, Segmented, Spinner, cx, useNow, useToast } from './ui'
import { dateFormat, t, t as tr, useT } from '../i18n'

/** Server pushed a change (image done, rated, best ones picked, finished). */
function useNachtschichtEvents(fn: (detail: { id?: string; phase?: string } | undefined) => void) {
  const ref = useRef(fn)
  ref.current = fn
  useEffect(() => {
    const on = (e: Event) => ref.current((e as CustomEvent).detail)
    window.addEventListener(NACHTSCHICHT_EVENT, on)
    return () => window.removeEventListener(NACHTSCHICHT_EVENT, on)
  }, [])
}

const ACTIVE_PHASES = new Set(['geplant', 'entwuerfe', 'bewerten', 'finals'])

/* ---------- sidebar ---------- */

export function useNachtschichten(enabled = true) {
  const [data, setData] = useState<{
    list: NachtschichtSummary[]
    aktiv: string | null
  } | null>(null)
  const reload = useCallback(() => {
    api
      .nachtschichten()
      .then((r) => setData({ list: r.nachtschichten, aktiv: r.aktiv }))
      .catch(() => setData((d) => d ?? { list: [], aktiv: null }))
  }, [])
  useEffect(() => {
    if (enabled) reload()
  }, [enabled, reload])
  useNachtschichtEvents(() => reload())
  const { subscribeJobTransitions } = useStudio()
  useEffect(() => subscribeJobTransitions((t) => (t.job.nachtschicht_id ? reload() : undefined)), [subscribeJobTransitions, reload])
  return { data, reload }
}

/** How many images are among the best: picked ones, plus the second renders of an old run. */
const bestCount = (z: NachtschichtZahlen) => (z.auswahl ?? 0) + (z.finals_fertig ?? 0)

/** Short state for the narrow sidebar: numbers and icons, the words only for the screen reader. */
function phaseShort(s: {
  phase: string
  zahlen: NachtschichtZahlen
}) {
  const icon = {
    width: 13,
    height: 13,
    strokeWidth: 1.75,
    'aria-hidden': true,
  } as const
  const z = s.zahlen
  switch (s.phase) {
    case 'geplant':
      return (
        <>
          <Moon {...icon} />
          <span className="sr-only">{t('image.nightShift.nav.waiting')}</span>
        </>
      )
    case 'entwuerfe':
      return (
        <>
          {`${integer(z.fertig)}/${integer(z.entwuerfe)}`}
          <span className="sr-only">{t('image.nightShift.nav.images')}</span>
        </>
      )
    case 'bewerten':
      return (
        <>
          {`${integer(z.bewertet)}/${integer(z.fertig)}`}
          <span className="sr-only">{t('image.nightShift.nav.rated')}</span>
        </>
      )
    case 'finals':
      return (
        <>
          {`${integer(z.finals_fertig ?? 0)}/${integer(z.finals ?? 0)}`}
          <span className="sr-only">{t('image.nightShift.nav.best')}</span>
        </>
      )
    case 'abgebrochen':
      return (
        <>
          <CircleSlash {...icon} />
          <span className="sr-only">{t('image.nightShift.nav.cancelled')}</span>
        </>
      )
    default:
      return bestCount(z) ? (
        <>
          <Sparkles {...icon} />
          {integer(bestCount(z))}
          <span className="sr-only">{t('image.nightShift.nav.best')}</span>
        </>
      ) : (
        <>
          {integer(z.fertig)}
          <span className="sr-only">{t('image.nightShift.nav.images')}</span>
        </>
      )
  }
}

export function NachtschichtNav({
  activeId,
  open,
  onOpen,
}: {
  activeId: string | null
  open: boolean
  onOpen: (id: string | null) => void
}) {
  const t = useT()
  const { data } = useNachtschichten()
  const { view } = useStudio()
  const icon = {
    width: 16,
    height: 16,
    strokeWidth: 1.75,
    'aria-hidden': true,
  } as const
  const running = data?.aktiv ?? null
  // inside a project: its night shifts (the running one stays visible in any case)
  const every = (data?.list ?? []).filter((s) => !view.projekt || s.projekt_id === view.projekt || s.id === running)
  const [all, setAll] = useState(false)
  return (
    <section className="side-group" aria-labelledby="side-nachtschicht">
      <h2 className="sidebar__label" id="side-nachtschicht">
        {t('image.nightShift.nav.title')}
      </h2>
      <ul className="side-views">
        {!running && (
          <li>
            <button
              type="button"
              className={cx('nav-item', open && activeId === null && 'is-on')}
              aria-current={open && activeId === null ? 'page' : undefined}
              onClick={() => onOpen(null)}
            >
              <Moon {...icon} />
              <span>{t('image.nightShift.nav.plan')}</span>
            </button>
          </li>
        )}
        {shortList(every, 5, activeId, all).map((s) => {
          const isNew = s.phase === 'fertig' && !s.gesehen
          return (
            <li key={s.id}>
              <button
                type="button"
                className={cx('nav-item sb-nav', open && activeId === s.id && 'is-on')}
                aria-current={open && activeId === s.id ? 'page' : undefined}
                onClick={() => onOpen(s.id)}
                title={s.titel}
              >
                {s.cover ? (
                  <img className="sb-nav__cover" src={s.cover} alt="" />
                ) : (
                  <span className="sb-nav__cover sb-nav__cover--none" aria-hidden />
                )}
                <span className="sb-nav__title">{s.titel}</span>
                {isNew && (
                  <span className="ns-nav__new">{t('image.nightShift.nav.new')}</span>
                )}
                <span className="nav-item__count">
                  {ACTIVE_PHASES.has(s.phase) && s.phase !== 'geplant' ? <Spinner size={12} label={t('image.nightShift.nav.running')} /> : null}
                  {!isNew && phaseShort(s)}
                </span>
              </button>
            </li>
          )
        })}
        <MoreItems all={all} count={every.length} limit={5} onChange={setAll} />
      </ul>
    </section>
  )
}

/* ---------- page ---------- */

export function NachtschichtPage({
  active,
  id,
  showMenuButton,
  onOpenDrawer,
  drawerOpen,
  onOpen,
}: {
  active: boolean
  id: string | null
  showMenuButton: boolean
  onOpenDrawer: (e?: React.MouseEvent) => void
  drawerOpen?: boolean
  onOpen: (id: string | null, replace?: boolean) => void
}) {
  const t = useT()
  const headingRef = useRef<HTMLHeadingElement>(null)
  const [ns, setNs] = useState<Nachtschicht | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const toast = useToast()

  const load = useCallback(
    async (signal?: AbortSignal) => {
      if (!id) return
      try {
        const next = await api.nachtschicht(id, signal)
        setNs(next)
        setLoadError(null)
        if (next.phase === 'fertig' && !next.gesehen) {
          // opened the morning summary: no more "new" in the sidebar
          api
            .seenNachtschicht(id)
            .then(setNs)
            .catch(() => undefined)
        }
      } catch (err) {
        if (signal?.aborted) return
        if (err instanceof ApiError && err.status === 404) {
          toast(tr('image.nightShift.page.gone'))
          onOpen(null, true)
          return
        }
        setLoadError(errorText(err))
      }
    },
    [id, onOpen, toast],
  )

  useEffect(() => {
    setNs((s) => (s && s.id === id ? s : null))
    setLoadError(null)
    if (!active || !id) return
    const ctrl = new AbortController()
    void load(ctrl.signal)
    return () => ctrl.abort()
  }, [active, id, load])

  useEffect(() => {
    if (active) requestAnimationFrame(() => headingRef.current?.focus({ preventScroll: true }))
  }, [active, id])

  // an image finished, or the server moved the shift on: reload
  const { subscribeJobTransitions } = useStudio()
  useEffect(() => {
    if (!active || !id) return
    return subscribeJobTransitions((t) => {
      if (t.job.nachtschicht_id === id) void load()
    })
  }, [active, id, load, subscribeJobTransitions])
  useNachtschichtEvents((d) => {
    if (active && id && (!d?.id || d.id === id)) void load()
  })

  const title = id ? (ns?.titel ?? t('image.nightShift.page.title')) : t('image.nightShift.page.plan')
  return (
    <main className="pane settings sb-page" aria-label={title} hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label={t('common.a11y.openSidebar')}
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title" ref={headingRef} tabIndex={-1}>
          {title}
        </h1>
      </header>
      <div className="settings__scroll">
        <div className={cx('sb-body', ns && ns.entwuerfe.length > 0 && 'sb-body--wide')}>
          {!id && active && <NewNachtschicht onCreated={(made) => onOpen(made.id, true)} onOpen={onOpen} />}
          {id && !ns && !loadError && (
            <p className="settings__loading">
              <Spinner size={16} /> {t('image.nightShift.page.loading')}
            </p>
          )}
          {id && loadError && <ErrorNote onRetry={() => void load()}>{loadError}</ErrorNote>}
          {id && ns && ns.id === id && <NachtschichtView ns={ns} onChange={setNs} onDeleted={() => onOpen(null, true)} />}
        </div>
      </div>
    </main>
  )
}

/* ---------- plan a new night shift ---------- */

interface PromptRow {
  key: number
  prompt: string
  anzahl: number
}
let rowKey = 0
const COUNTS = Array.from({ length: 12 }, (_, i) => i + 1)
const MAX_IMAGES = 48
const DRAFT = 'nightshift'

/** The prompts typed for a night shift that was not started yet. */
function openRows(): PromptRow[] {
  try {
    const rows = (JSON.parse(draftOf(DRAFT) || '[]') as Partial<PromptRow>[])
      .filter((r) => typeof r?.prompt === 'string' && COUNTS.includes(r.anzahl!))
      .slice(0, 8)
      .map((r) => ({ key: ++rowKey, prompt: r.prompt!.slice(0, 2000), anzahl: r.anzahl! }))
    if (rows.length) return rows
  } catch {
    /* damaged: start empty */
  }
  return [{ key: ++rowKey, prompt: '', anzahl: 6 }]
}

function NewNachtschicht({ onCreated, onOpen }: { onCreated: (ns: Nachtschicht) => void; onOpen: (id: string | null) => void }) {
  const t = useT()
  const { settings, status, defaultSize } = useStudio()
  const { projekt } = useActiveProjekt()
  const { data } = useNachtschichten()
  const ids = { format: useId(), finals: useId(), hint: useId() }
  const defaultFormat = SIZES.find((s) => s.w === defaultSize.width && s.h === defaultSize.height)?.key ?? 'quer'
  const [rows, setRows] = useState(openRows)
  useEffect(() => {
    setDraft(DRAFT, rows.some((r) => r.prompt.trim()) ? JSON.stringify(rows.map(({ prompt, anzahl }) => ({ prompt, anzahl }))) : '')
  }, [rows])
  const [format, setFormat] = useState<string>(defaultFormat)
  const [finals, setFinals] = useState(3)
  const [start, setStart] = useState<'nacht' | 'netzteil'>('nacht')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [est, setEst] = useState<NachtschichtSchaetzung | null>(null)
  const firstRef = useRef<HTMLTextAreaElement>(null)
  const filled = rows.filter((r) => r.prompt.trim())
  const total = filled.reduce((n, r) => n + r.anzahl, 0)
  const vision = !!status?.llm?.vision
  const noImages = fixableOnModelsPage(status?.features?.images)
  const nightHour = settings?.wirksam?.nacht_ab ?? 22
  const cool = settings?.wirksam?.abkuehlen_minuten ?? 3
  // "10 PM" / "22 Uhr" for the start hour
  const nightTime = dateFormat({ hour: 'numeric' }).format(new Date(2000, 0, 1, nightHour))

  useEffect(() => {
    if (!total) {
      setEst(null)
      return
    }
    const ctrl = new AbortController()
    const timer = window.setTimeout(() => {
      api
        .nachtschichtSchaetzung(Math.min(total, MAX_IMAGES), finals, format, ctrl.signal)
        .then(setEst)
        .catch(() => undefined)
    }, 250)
    return () => {
      window.clearTimeout(timer)
      ctrl.abort()
    }
  }, [total, finals, format])

  const running = data?.aktiv
  if (running)
    return (
      <div className="sb-render">
        <div className="sb-render__text">
          <p className="sb-render__title">{t('image.nightShift.create.alreadyRunning')}</p>
          <p className="sb-render__hint">{t('image.nightShift.create.alreadyRunningHint')}</p>
        </div>
        <button type="button" className="btn btn--secondary" onClick={() => onOpen(running)}>
          {t('image.nightShift.create.view')}
        </button>
      </div>
    )

  const submit = async () => {
    if (!filled.length || total > MAX_IMAGES || busy || noImages) return
    setBusy(true)
    setError(null)
    try {
      const made = await api.createNachtschicht({
        prompts: filled.map((r) => ({
          prompt: r.prompt.trim(),
          anzahl: r.anzahl,
        })),
        format,
        finals,
        start,
        projekt_id: projekt?.id ?? null,
      })
      setDraft(DRAFT, '')
      onCreated(made)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form
      className="sb-new ns-new"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <p className="sb-lead">{t('image.nightShift.create.lead')}</p>
      {data?.list?.length === 0 && (
        <StartSteps
          label={t('image.mode.start.how')}
          steps={[
            t('image.nightShift.create.step1'),
            t('image.nightShift.create.step2'),
            vision ? t('image.nightShift.create.step3Vision') : t('image.nightShift.create.step3'),
          ]}
        />
      )}
      {noImages && <StartMissing purpose="image">{t('image.nightShift.create.noModel')}</StartMissing>}
      <ol className="ns-prompts">
        {rows.map((r, i) => (
          <li key={r.key} className="ns-prompt">
            <div className="ns-prompt__head">
              <label className="field__label" htmlFor={`ns-p-${r.key}`}>
                {t('image.nightShift.create.prompt', { n: i + 1 })}
              </label>
              <span className="cs-select-wrap ns-prompt__count">
                <select
                  className="input cs-select"
                  aria-label={t('image.nightShift.create.imagesFor', { n: i + 1 })}
                  value={r.anzahl}
                  onChange={(e) => setRows(rows.map((x) => (x.key === r.key ? { ...x, anzahl: Number(e.target.value) } : x)))}
                >
                  {COUNTS.map((n) => (
                    <option key={n} value={n}>
                      {t('image.nightShift.create.images', { count: n })}
                    </option>
                  ))}
                </select>
                <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
              </span>
              {rows.length > 1 && (
                <IconButton
                  label={t('image.nightShift.create.removePrompt', { n: i + 1 })}
                  size="sm"
                  onClick={() => {
                    setRows(rows.filter((x) => x.key !== r.key))
                    requestAnimationFrame(() => firstRef.current?.focus())
                  }}
                >
                  <X width={16} height={16} aria-hidden />
                </IconButton>
              )}
            </div>
            <textarea
              id={`ns-p-${r.key}`}
              ref={i === 0 ? firstRef : undefined}
              className="input cs-textarea ns-prompt__text"
              rows={3}
              maxLength={2000}
              value={r.prompt}
              placeholder={i === 0 ? t('image.nightShift.create.placeholder') : t('image.nightShift.create.another')}
              onChange={(e) => setRows(rows.map((x) => (x.key === r.key ? { ...x, prompt: e.target.value } : x)))}
            />
          </li>
        ))}
      </ol>
      {!filled.length && (
        <StartExamples
          items={[
            { label: t('image.nightShift.create.example1'), text: t('image.nightShift.create.example1Text') },
            { label: t('image.nightShift.create.example2'), text: t('image.nightShift.create.example2Text') },
            { label: t('image.nightShift.create.example3'), text: t('image.nightShift.create.example3Text') },
          ]}
          onPick={(text) => {
            setRows(rows.map((x, i) => (i === 0 ? { ...x, prompt: text } : x)))
            firstRef.current?.focus()
          }}
        />
      )}
      {filled.length > 0 && rows.length < 8 && (
        <button
          type="button"
          className="btn btn--ghost btn--sm ns-add"
          onClick={() => {
            const key = ++rowKey
            setRows([...rows, { key, prompt: '', anzahl: 4 }])
            requestAnimationFrame(() => document.getElementById(`ns-p-${key}`)?.focus())
          }}
        >
          <Plus width={15} height={15} strokeWidth={1.75} aria-hidden />
          {t('image.nightShift.create.addPrompt')}
        </button>
      )}
      <div className="sb-new__row ns-new__row">
        <div className="cs-field">
          <label className="field__label" htmlFor={ids.format}>
            {t('image.nightShift.create.format')}
          </label>
          <span className="cs-select-wrap">
            <select id={ids.format} className="input cs-select" value={format} onChange={(e) => setFormat(e.target.value)}>
              {SIZES.map((s) => (
                <option key={s.key} value={s.key}>
                  {s.label}
                </option>
              ))}
            </select>
            <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
          </span>
        </div>
        {vision && (
          <div className="cs-field">
            <label className="field__label" htmlFor={ids.finals}>
              {t('image.nightShift.create.pick')}
            </label>
            <span className="cs-select-wrap">
              <select id={ids.finals} className="input cs-select" value={finals} onChange={(e) => setFinals(Number(e.target.value))}>
                <option value={0}>{t('image.nightShift.create.none')}</option>
                <option value={1}>{t('image.nightShift.create.best1')}</option>
                <option value={2}>{t('image.nightShift.create.best2')}</option>
                <option value={3}>{t('image.nightShift.create.best3')}</option>
              </select>
              <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
            </span>
          </div>
        )}
        <div className="cs-field">
          <span className="field__label" id={`${ids.hint}-start`}>
            {t('image.nightShift.create.start')}
          </span>
          <Segmented
            options={[
              { value: 'nacht', label: t('image.nightShift.create.fromHour', { time: nightTime }) },
              { value: 'netzteil', label: t('image.nightShift.create.now') },
            ]}
            value={start}
            onChange={setStart}
            label={t('image.nightShift.create.start')}
            name="ns-start"
          />
        </div>
      </div>
      <ul className="ns-facts" id={ids.hint}>
        {total > 0 && <li>
          <strong>{t('image.nightShift.create.images', { count: total })}</strong>
          {total > MAX_IMAGES
            ? t('image.nightShift.create.maxPerNight', { max: MAX_IMAGES })
            : est
              ? start === 'nacht'
                ? t('image.nightShift.create.takesFrom', { time: approx(est.sekunden), start: nightTime })
                : t('image.nightShift.create.takes', { time: approx(est.sekunden) })
              : ''}
        </li>}
        <li>
          {t('image.nightShift.create.onPower')}
          {cool > 0 ? t('image.nightShift.create.coolDown', { count: cool }) : ''}
          {t('image.nightShift.create.yoursFirst')}
        </li>
        {projekt && (
          <li>
            {projekt.stil
              ? t('image.nightShift.create.projectStyle', { name: projekt.name })
              : t('image.nightShift.create.project', { name: projekt.name })}
          </li>
        )}
      </ul>
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="sb-new__actions">
        <button type="submit" className="btn btn--primary" disabled={busy || noImages || !filled.length || total > MAX_IMAGES}>
          {busy ? <Spinner size={14} /> : <Moon width={16} height={16} strokeWidth={1.75} aria-hidden />}
          {t(start === 'nacht' ? 'image.nightShift.create.submit' : 'image.nightShift.create.submitNow')}
        </button>
        <span className="sb-new__note">{t('image.nightShift.create.note')}</span>
      </div>
    </form>
  )
}

/* ---------- a running or finished night shift ---------- */

function phaseTitle(ns: Nachtschicht): string {
  const z = ns.zahlen
  switch (ns.phase) {
    case 'geplant':
      return ns.start === 'nacht' ? t('image.nightShift.phase.waitNight') : t('image.nightShift.phase.waitStart')
    case 'entwuerfe':
      return t('image.nightShift.phase.images', { done: z.fertig + z.fehler, total: z.entwuerfe })
    case 'bewerten':
      return t('image.nightShift.phase.rating', { done: z.bewertet, total: z.fertig })
    case 'finals':
      return t('image.nightShift.phase.best', { done: z.finals_fertig ?? 0, total: z.finals ?? 0 })
    case 'abgebrochen':
      return t('image.nightShift.phase.cancelled')
    default:
      return t('image.nightShift.phase.done')
  }
}

function progressOf(ns: Nachtschicht): number {
  const z = ns.zahlen
  const total = z.entwuerfe + (ns.bewertung.modus === 'qwen' && ns.finals ? z.entwuerfe : 0)
  const done = z.fertig + z.fehler + z.bewertet
  return total ? Math.min(1, done / total) : 0
}

function timeOf(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : dateFormat({ hour: hourStyle(), minute: '2-digit' }).format(d)
}

function NachtschichtView({ ns, onChange, onDeleted }: { ns: Nachtschicht; onChange: (ns: Nachtschicht) => void; onDeleted: () => void }) {
  const t = useT()
  const toast = useToast()
  const [asking, setAsking] = useState<'abbrechen' | 'loeschen' | null>(null)
  const [busy, setBusy] = useState(false)
  const running = ACTIVE_PHASES.has(ns.phase)
  const z = ns.zahlen

  const act = async (what: 'abbrechen' | 'jetzt' | 'loeschen') => {
    setBusy(true)
    try {
      if (what === 'abbrechen') onChange(await api.cancelNachtschicht(ns.id))
      else if (what === 'jetzt') {
        onChange(await api.nachtschichtJetzt(ns.id))
        toast(t('image.nightShift.view.startsOnPower'))
      } else {
        await api.deleteNachtschicht(ns.id)
        toast(t('image.nightShift.view.removed'))
        onDeleted()
      }
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setBusy(false)
      setAsking(null)
    }
  }

  const ranked = [...ns.entwuerfe].sort((a, b) => {
    const pa = a.punkte ?? -1
    const pb = b.punkte ?? -1
    return pb - pa || a.nummer - b.nummer
  })
  const best = ranked.filter((d) => d.auswahl)
  // runs from before the best images were picked: those rendered each of them once more
  const oldBest = ns.finals_auftraege ?? ns.final_auftraege ?? []
  const wide = ns.width / ns.height > 1.5
  const tall = ns.height / ns.width > 1.2

  return (
    <div className="sb-view ns-view">
      {running ? (
        <div className="ns-status">
          <span className="sr-only" role="status">
            {phaseTitle(ns)}
          </span>
          <div className="ns-status__row">
            {ns.phase === 'geplant' ? (
              <Moon width={18} height={18} strokeWidth={1.75} aria-hidden className="ns-status__icon" />
            ) : (
              <Spinner size={18} />
            )}
            <div className="ns-status__text">
              <p className="sb-planning__title">{phaseTitle(ns)}</p>
              <p className="sb-planning__line">
                {ns.hinweis ??
                  (ns.restdauer_sekunden
                    ? t('image.nightShift.view.remaining', { time: approx(ns.restdauer_sekunden) })
                    : t('image.nightShift.view.almost'))}
              </p>
            </div>
            {ns.phase === 'geplant' && ns.start === 'nacht' && (
              <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => void act('jetzt')}>
                {t('image.nightShift.view.startNow')}
              </button>
            )}
            <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => setAsking('abbrechen')}>
              {t('image.nightShift.view.stop')}
            </button>
          </div>
          <div
            className="bar"
            role="progressbar"
            aria-label={t('image.nightShift.view.progress')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(progressOf(ns) * 100)}
          >
            <i style={{ transform: `scaleX(${progressOf(ns)})` }} />
          </div>
        </div>
      ) : (
        <Summary ns={ns} />
      )}

      {best.length + oldBest.length > 0 && (
        <section className="ns-sec" aria-labelledby="ns-best">
          <h2 className="ns-sec__title" id="ns-best">
            {t('image.nightShift.view.best')}
          </h2>
          <ul className={cx('sb-sheet ns-best', wide && 'sb-sheet--wide', tall && 'sb-sheet--tall')}>
            {best.map((d) => (
              <li key={d.job_id}>
                <ImageTile ns={ns} d={d} inBest />
              </li>
            ))}
            {oldBest.map((f) => (
              <li key={f.job_id ?? `old-${f.nummer}`}>
                <OldBestTile ns={ns} f={f} />
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="ns-sec" aria-labelledby="ns-all">
        <div className="ns-sec__head">
          <h2 className="ns-sec__title" id="ns-all">
            {ns.bewertung.modus === 'qwen' && z.bewertet ? t('image.nightShift.view.allByPoints') : t('image.nightShift.view.all')}
          </h2>
          {z.bewertet > 0 && <span className="ns-sec__note">{t('image.nightShift.view.pointsNote')}</span>}
        </div>
        <ul className={cx('sb-sheet ns-sheet', wide && 'sb-sheet--wide', tall && 'sb-sheet--tall')}>
          {(z.bewertet ? ranked : ns.entwuerfe).map((d) => (
            <li key={d.job_id}>
              <ImageTile ns={ns} d={d} />
            </li>
          ))}
        </ul>
      </section>

      <details className="sb-story-peek">
        <summary>{t('image.nightShift.view.prompts')}</summary>
        <ol className="ns-prompt-list">
          {ns.prompts.map((p, i) => (
            <li key={i}>
              {p.prompt}{' '}
              <span className="ns-prompt-list__n">
                · {t('image.nightShift.create.images', { count: p.anzahl })}
              </span>
            </li>
          ))}
        </ol>
      </details>

      {!running && (
        <div className="ns-foot">
          <button type="button" className="btn btn--ghost-danger btn--sm" onClick={() => setAsking('loeschen')}>
            <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
            {t('image.nightShift.view.removeFromList')}
          </button>
        </div>
      )}

      <ConfirmDialog
        open={asking === 'abbrechen'}
        title={t('image.nightShift.view.stopTitle')}
        confirmLabel={t('image.nightShift.view.stopConfirm')}
        cancelLabel={t('image.nightShift.view.keepRunning')}
        danger
        busy={busy}
        onCancel={() => setAsking(null)}
        onConfirm={() => void act('abbrechen')}
      >
        {t('image.nightShift.view.stopText')}
      </ConfirmDialog>
      <ConfirmDialog
        open={asking === 'loeschen'}
        title={t('image.nightShift.view.removeTitle')}
        confirmLabel={t('image.nightShift.view.removeConfirm')}
        danger
        busy={busy}
        onCancel={() => setAsking(null)}
        onConfirm={() => void act('loeschen')}
      >
        {t('image.nightShift.view.removeText')}
      </ConfirmDialog>
    </div>
  )
}

/** "Done today at 7:12 AM" · "Cancelled yesterday" · "Done on Dec 12". */
function finishedLine(ns: Nachtschicht, finishedAt: string): string {
  const d = parseDate(finishedAt)
  const cancelled = ns.phase === 'abgebrochen'
  const now = new Date()
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const same = (a: Date, b: Date) => a.toDateString() === b.toDateString()
  if (d && same(d, now))
    return t(cancelled ? 'image.nightShift.summary.cancelledToday' : 'image.nightShift.summary.doneToday', { time: timeOf(finishedAt) })
  if (d && same(d, yesterday)) return t(cancelled ? 'image.nightShift.summary.cancelledYesterday' : 'image.nightShift.summary.doneYesterday')
  return t(cancelled ? 'image.nightShift.summary.cancelledOn' : 'image.nightShift.summary.doneOn', { date: chatDate(finishedAt) })
}

function Summary({ ns }: { ns: Nachtschicht }) {
  const t = useT()
  const z = ns.zahlen
  const parts = [t('image.nightShift.summary.imagesOf', { done: z.fertig, total: z.entwuerfe })]
  if (z.bewertet) parts.push(t('image.nightShift.summary.rated', { count: z.bewertet }))
  if (bestCount(z)) parts.push(t('image.nightShift.summary.picked', { count: bestCount(z) }))
  if (z.fehler) parts.push(t('image.nightShift.summary.errors', { count: z.fehler }))
  const when = ns.finished_at ? finishedLine(ns, ns.finished_at) : phaseTitle(ns)
  return (
    <div className={cx('ns-summary', ns.phase === 'abgebrochen' && 'is-cancelled')}>
      <h2 className="ns-summary__title">{when}</h2>
      <p className="ns-summary__line">{parts.join(' · ')}</p>
      {ns.hinweis && <p className="ns-summary__note">{ns.hinweis}</p>}
    </div>
  )
}

function Score({ punkte }: { punkte: number | null }) {
  const t = useT()
  if (punkte == null) return null
  return (
    <span className={cx('ns-score', punkte >= 8 && 'is-high', punkte < 5 && 'is-low')}>
      {punkte}
      <span aria-hidden>/10</span>
      <span className="sr-only">{t('image.nightShift.score.of')}</span>
    </span>
  )
}

/** The tile picture: the image, or the live state of its job (progress while it renders). */
function Frame({
  img,
  label,
  jobId,
  state,
  error,
}: {
  img: StudioImage | null
  label: string
  jobId: string | null
  state: string | null
  error?: string | null
}) {
  const { jobs } = useStudio()
  const live = jobId ? jobs.find((t) => t.job.id === jobId) : undefined
  const running = !img && !!live && (live.job.state === 'druckt' || live.job.state === 'laedt_modell')
  const now = useNow(running, 1000)
  if (img)
    return (
      <button type="button" className="sb-tile__open" onClick={() => openImage(img.id)} aria-label={label}>
        <img src={img.thumb_url ?? img.url} alt="" loading="lazy" draggable={false} />
      </button>
    )
  if (state === 'fehler' || state === 'abgebrochen' || state === 'weg')
    return (
      <span className="sb-tile__empty is-err" title={error ?? undefined}>
        <ImageOff width={20} height={20} strokeWidth={1.5} aria-hidden />
      </span>
    )
  if (running && live) {
    const p = jobProgress(live.job, live.at, now)
    return (
      <span className="sb-tile__empty is-run" title={[progressLine(p), remainingLine(p)].filter(Boolean).join(' · ')}>
        <span className="auftrag__bar" aria-hidden>
          <span style={{ transform: `scaleX(${Math.max(0.02, p.progress)})` }} />
        </span>
      </span>
    )
  }
  return (
    <span className="sb-tile__empty" aria-hidden>
      <Hourglass width={18} height={18} strokeWidth={1.5} />
    </span>
  )
}

/** Caption line for a tile without image: live progress, or why it has none. */
function useStateLine(jobId: string | null, state: string | null, error?: string | null): string {
  const { jobs } = useStudio()
  const live = jobId ? jobs.find((t) => t.job.id === jobId) : undefined
  const running = !!live && (live.job.state === 'druckt' || live.job.state === 'laedt_modell')
  const now = useNow(running, 1000)
  if (running && live) {
    const p = jobProgress(live.job, live.at, now)
    return [progressLine(p), remainingLine(p)].filter(Boolean).join(' · ')
  }
  return stateText(live?.job.state ?? state, error)
}

const stateText = (state: string | null, error?: string | null) =>
  state === 'fehler'
    ? (error ?? t('image.nightShift.tile.failed'))
    : state === 'abgebrochen'
      ? t('image.nightShift.tile.cancelled')
      : state === 'weg'
        ? t('image.nightShift.tile.inTrash')
        : state === 'druckt' || state === 'laedt_modell'
          ? t('image.nightShift.tile.rendering')
          : t('image.nightShift.tile.waiting')

function ImageTile({ ns, d, inBest }: { ns: Nachtschicht; d: NachtschichtEntwurf; /** Shown under "Best images": no badge needed. */ inBest?: boolean }) {
  const t = useT()
  const prompt = ns.prompts[d.prompt_index]?.prompt ?? ''
  const line = useStateLine(d.image ? null : d.job_id, d.state, d.error)
  return (
    <figure className="sb-tile ns-tile">
      <div className="sb-tile__frame" style={{ aspectRatio: `${ns.width} / ${ns.height}` }}>
        <Frame
          img={d.image}
          label={
            d.punkte != null
              ? t('image.nightShift.tile.viewScore', { sheet: d.sheet ?? t('image.nightShift.tile.image'), points: d.punkte })
              : t('image.nightShift.tile.view', { sheet: d.sheet ?? t('image.nightShift.tile.image') })
          }
          jobId={d.job_id}
          state={d.state}
          error={d.error}
        />
        {d.auswahl && !inBest && (
          <span className="ns-tile__pick">
            <Sparkles width={12} height={12} strokeWidth={2} aria-hidden /> {t('image.nightShift.tile.picked')}
          </span>
        )}
      </div>
      <figcaption className="sb-tile__cap">
        <span className="sb-tile__head">
          <span className="sb-tile__title">{d.sheet ?? t('image.nightShift.tile.imageN', { n: d.nummer })}</span>
          <Score punkte={d.punkte} />
        </span>
        {d.grund ? (
          <span className="sb-tile__desc">{d.grund}</span>
        ) : d.bewertung_fehler ? (
          <span className="sb-tile__meta">{d.bewertung_fehler}</span>
        ) : !d.image ? (
          <span className={cx('sb-tile__meta', d.state === 'fehler' && 'is-err')}>{line}</span>
        ) : null}
        {ns.prompts.length > 1 && (
          <span className="sb-tile__meta ns-tile__prompt" lang="en" title={prompt}>
            {prompt}
          </span>
        )}
      </figcaption>
    </figure>
  )
}

/** Old runs only: a picked image that was rendered once more. */
function OldBestTile({ ns, f }: { ns: Nachtschicht; f: NachtschichtFinal }) {
  const t = useT()
  const line = useStateLine(f.image ? null : f.job_id, f.state, f.error)
  return (
    <figure className="sb-tile ns-tile">
      <div className="sb-tile__frame" style={{ aspectRatio: `${ns.width} / ${ns.height}` }}>
        <Frame img={f.image} label={t('image.nightShift.tile.view', { sheet: f.sheet ?? t('image.nightShift.tile.image') })} jobId={f.job_id} state={f.state} error={f.error} />
      </div>
      <figcaption className="sb-tile__cap">
        <span className="sb-tile__head">
          <span className="sb-tile__title">
            {f.sheet ?? t('image.nightShift.tile.image')}
          </span>
          <Score punkte={f.punkte} />
        </span>
        {f.grund && <span className="sb-tile__desc">{f.grund}</span>}
        {!f.image && <span className={cx('sb-tile__meta', f.state === 'fehler' && 'is-err')}>{line}</span>}
      </figcaption>
    </figure>
  )
}
