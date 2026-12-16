import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ChevronDown, CircleSlash, Hourglass, ImageOff, Menu, Moon, Plus, Sparkles, Trash2, X } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type {
  Nachtschicht,
  NachtschichtEntwurf,
  NachtschichtFinal,
  NachtschichtSchaetzung,
  NachtschichtSummary,
  StudioImage,
} from '../api/types'
import { NACHTSCHICHT_EVENT, errorText, useStudio } from '../state/studio'
import { SIZES, approx, chatDate, integer, jobProgress, progressLine, remainingLine } from '../lib/format'
import { openImage } from './Gross'
import { useActiveProjekt } from './Projekte'
import { ConfirmDialog, ErrorNote, IconButton, Segmented, Spinner, cx, useNow, useToast } from './ui'

/** Server pushed a change (draft done, rated, Finals queued, finished). */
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

/** Short state for the narrow sidebar: numbers and icons, the words only for the screen reader. */
function phaseShort(s: {
  phase: string
  zahlen: {
    fertig: number
    entwuerfe: number
    bewertet: number
    finals_fertig: number
    finals: number
  }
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
          <span className="sr-only">wartet</span>
        </>
      )
    case 'entwuerfe':
      return (
        <>
          {`${integer(z.fertig)}/${integer(z.entwuerfe)}`}
          <span className="sr-only"> Entwürfe</span>
        </>
      )
    case 'bewerten':
      return (
        <>
          {`${integer(z.bewertet)}/${integer(z.fertig)}`}
          <span className="sr-only"> bewertet</span>
        </>
      )
    case 'finals':
      return (
        <>
          {`${integer(z.finals_fertig)}/${integer(z.finals)}`}
          <span className="sr-only"> Finals</span>
        </>
      )
    case 'abgebrochen':
      return (
        <>
          <CircleSlash {...icon} />
          <span className="sr-only">abgebrochen</span>
        </>
      )
    default:
      return z.finals_fertig ? (
        <>
          <Sparkles {...icon} />
          {integer(z.finals_fertig)}
          <span className="sr-only"> {z.finals_fertig === 1 ? 'Final' : 'Finals'}</span>
        </>
      ) : (
        <>
          {integer(z.fertig)}
          <span className="sr-only"> Entwürfe</span>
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
  const list = (data?.list ?? []).filter((s) => !view.projekt || s.projekt_id === view.projekt || s.id === running).slice(0, 5)
  return (
    <section className="side-group" aria-labelledby="side-nachtschicht">
      <h2 className="sidebar__label" id="side-nachtschicht">
        Nachtschicht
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
              <span>Nachtschicht planen</span>
            </button>
          </li>
        )}
        {list.map((s) => {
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
                  <span className="ns-nav__new" aria-label="neu">
                    neu
                  </span>
                )}
                <span className="nav-item__count">
                  {ACTIVE_PHASES.has(s.phase) && s.phase !== 'geplant' ? <Spinner size={12} label="läuft" /> : null}
                  {!isNew && phaseShort(s)}
                </span>
              </button>
            </li>
          )
        })}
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
          // opened the morning summary: no more "neu" in the sidebar
          api
            .seenNachtschicht(id)
            .then(setNs)
            .catch(() => undefined)
        }
      } catch (err) {
        if (signal?.aborted) return
        if (err instanceof ApiError && err.status === 404) {
          toast('Diese Nachtschicht gibt es nicht mehr.')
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

  // a draft or Final finished, or the server moved the shift on: reload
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

  const title = id ? (ns?.titel ?? 'Nachtschicht') : 'Nachtschicht planen'
  return (
    <main className="pane settings sb-page" aria-label={title} hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label="Seitenleiste öffnen"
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
              <Spinner size={16} /> Nachtschicht wird geladen …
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
const MAX_DRAFTS = 48

function NewNachtschicht({ onCreated, onOpen }: { onCreated: (ns: Nachtschicht) => void; onOpen: (id: string | null) => void }) {
  const { settings, status, defaultSize } = useStudio()
  const { projekt } = useActiveProjekt()
  const { data } = useNachtschichten()
  const ids = { format: useId(), finals: useId(), hint: useId() }
  const defaultFormat = SIZES.find((s) => s.w === defaultSize.width && s.h === defaultSize.height)?.key ?? 'quer'
  const [rows, setRows] = useState<PromptRow[]>(() => [{ key: ++rowKey, prompt: '', anzahl: 6 }])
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
  const nightHour = settings?.wirksam?.nacht_ab ?? 22
  const cool = settings?.wirksam?.abkuehlen_minuten ?? 3

  useEffect(() => {
    if (!total) {
      setEst(null)
      return
    }
    const ctrl = new AbortController()
    const t = window.setTimeout(() => {
      api
        .nachtschichtSchaetzung(Math.min(total, MAX_DRAFTS), finals, format, ctrl.signal)
        .then(setEst)
        .catch(() => undefined)
    }, 250)
    return () => {
      window.clearTimeout(t)
      ctrl.abort()
    }
  }, [total, finals, format])

  const running = data?.aktiv
  if (running)
    return (
      <div className="sb-render">
        <div className="sb-render__text">
          <p className="sb-render__title">Es läuft schon eine Nachtschicht.</p>
          <p className="sb-render__hint">Eine zweite geht erst, wenn sie fertig ist oder du sie abbrichst.</p>
        </div>
        <button type="button" className="btn btn--secondary" onClick={() => onOpen(running)}>
          Ansehen
        </button>
      </div>
    )

  const submit = async () => {
    if (!filled.length || total > MAX_DRAFTS || busy) return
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
      <p className="sb-lead">
        Schreib auf, was der Mac heute Nacht ausprobieren soll. Jeder Prompt wird mehrmals als Entwurf gerechnet, jeder mit eigenem Seed.
        {vision
          ? ` Am Ende sieht sich Qwen jeden Entwurf an und vergibt Punkte, die besten werden morgens zu Finals verfeinert.`
          : ' Qwen kann hier keine Bilder ansehen: Es gibt keine Bewertung, und du suchst dir morgens die besten selbst aus.'}
      </p>
      <ol className="ns-prompts">
        {rows.map((r, i) => (
          <li key={r.key} className="ns-prompt">
            <div className="ns-prompt__head">
              <label className="field__label" htmlFor={`ns-p-${r.key}`}>
                Prompt {i + 1} <span className="field__opt">(englisch)</span>
              </label>
              <span className="cs-select-wrap ns-prompt__count">
                <select
                  className="input cs-select"
                  aria-label={`Entwürfe für Prompt ${i + 1}`}
                  value={r.anzahl}
                  onChange={(e) => setRows(rows.map((x) => (x.key === r.key ? { ...x, anzahl: Number(e.target.value) } : x)))}
                >
                  {COUNTS.map((n) => (
                    <option key={n} value={n}>
                      {n === 1 ? '1 Entwurf' : `${n} Entwürfe`}
                    </option>
                  ))}
                </select>
                <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
              </span>
              {rows.length > 1 && (
                <IconButton
                  label={`Prompt ${i + 1} entfernen`}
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
              lang="en"
              rows={3}
              maxLength={2000}
              value={r.prompt}
              placeholder={i === 0 ? 'A cozy bookshop at night, warm window light, rain on the street' : 'Noch ein Motiv …'}
              onChange={(e) => setRows(rows.map((x) => (x.key === r.key ? { ...x, prompt: e.target.value } : x)))}
            />
          </li>
        ))}
      </ol>
      {rows.length < 8 && (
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
          Prompt hinzufügen
        </button>
      )}
      <div className="sb-new__row ns-new__row">
        <div className="cs-field">
          <label className="field__label" htmlFor={ids.format}>
            Format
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
        <div className="cs-field">
          <label className="field__label" htmlFor={ids.finals}>
            Finals am Morgen
          </label>
          <span className="cs-select-wrap">
            <select
              id={ids.finals}
              className="input cs-select"
              value={vision ? finals : 0}
              disabled={!vision}
              onChange={(e) => setFinals(Number(e.target.value))}
            >
              <option value={0}>Keine</option>
              <option value={1}>Der beste</option>
              <option value={2}>Die besten 2</option>
              <option value={3}>Die besten 3</option>
            </select>
            <ChevronDown width={16} height={16} strokeWidth={1.75} className="cs-select-wrap__chev" aria-hidden />
          </span>
        </div>
        <div className="cs-field">
          <span className="field__label" id={`${ids.hint}-start`}>
            Start
          </span>
          <Segmented
            options={[
              { value: 'nacht', label: `Ab ${nightHour} Uhr` },
              { value: 'netzteil', label: 'Sofort' },
            ]}
            value={start}
            onChange={setStart}
            label="Start"
            name="ns-start"
          />
        </div>
      </div>
      <ul className="ns-facts" id={ids.hint}>
        <li>
          <strong>{total ? `${integer(total)} ${total === 1 ? 'Entwurf' : 'Entwürfe'}` : 'Noch kein Prompt'}</strong>
          {total > MAX_DRAFTS
            ? ` · höchstens ${MAX_DRAFTS} pro Nacht`
            : est
              ? ` · dauert etwa ${approx(est.sekunden)}${start === 'nacht' ? ` ab ${nightHour} Uhr` : ''}`
              : ''}
        </li>
        <li>
          Läuft nur am Netzteil.
          {cool > 0 ? ` Zwischen zwei Bildern kühlt der Mac ${cool === 1 ? 'eine Minute' : `${cool} Minuten`} ab.` : ''} Deine eigenen
          Aufträge gehen immer vor.
        </li>
        {projekt && (
          <li>
            Gehört zum Projekt „{projekt.name}“{projekt.stil ? ', sein Bildstil kommt an jeden Prompt.' : '.'}
          </li>
        )}
      </ul>
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="sb-new__actions">
        <button type="submit" className="btn btn--primary" disabled={busy || !filled.length || total > MAX_DRAFTS}>
          {busy ? <Spinner size={14} /> : <Moon width={16} height={16} strokeWidth={1.75} aria-hidden />}
          Nachtschicht planen
        </button>
        <span className="sb-new__note">Die Aufträge stehen gleich in der Warteschlange unter „Später“.</span>
      </div>
    </form>
  )
}

/* ---------- a running or finished night shift ---------- */

function phaseTitle(ns: Nachtschicht): string {
  const z = ns.zahlen
  switch (ns.phase) {
    case 'geplant':
      return ns.start === 'nacht' ? 'Wartet auf die Nacht' : 'Wartet auf den Start'
    case 'entwuerfe':
      return `Entwürfe: ${integer(z.fertig + z.fehler)} von ${integer(z.entwuerfe)}`
    case 'bewerten':
      return `Qwen bewertet: ${integer(z.bewertet)} von ${integer(z.fertig)}`
    case 'finals':
      return `Finals: ${integer(z.finals_fertig)} von ${integer(z.finals)}`
    case 'abgebrochen':
      return 'Abgebrochen'
    default:
      return 'Fertig'
  }
}

function progressOf(ns: Nachtschicht): number {
  const z = ns.zahlen
  const finalsPlanned = ns.phase === 'finals' ? z.finals : ns.finals
  const total = z.entwuerfe + (ns.bewertung.modus === 'qwen' && ns.finals ? z.entwuerfe + finalsPlanned : 0)
  const done = z.fertig + z.fehler + z.bewertet + z.finals_fertig
  return total ? Math.min(1, done / total) : 0
}

function timeOf(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' })
}

function NachtschichtView({ ns, onChange, onDeleted }: { ns: Nachtschicht; onChange: (ns: Nachtschicht) => void; onDeleted: () => void }) {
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
        toast('Die Entwürfe starten, sobald der Mac am Netzteil hängt.')
      } else {
        await api.deleteNachtschicht(ns.id)
        toast('Nachtschicht aus der Liste entfernt. Die Bilder bleiben in der Galerie.')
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
                {ns.hinweis ?? (ns.restdauer_sekunden ? `noch etwa ${approx(ns.restdauer_sekunden)}` : 'gleich fertig')}
              </p>
            </div>
            {ns.phase === 'geplant' && ns.start === 'nacht' && (
              <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => void act('jetzt')}>
                Jetzt starten
              </button>
            )}
            <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => setAsking('abbrechen')}>
              Nachtschicht stoppen …
            </button>
          </div>
          <div
            className="bar"
            role="progressbar"
            aria-label="Fortschritt der Nachtschicht"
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

      {ns.finals_auftraege.length > 0 && (
        <section className="ns-sec" aria-labelledby="ns-finals">
          <h2 className="ns-sec__title" id="ns-finals">
            Finals
          </h2>
          <ul className={cx('sb-sheet ns-finals', wide && 'sb-sheet--wide', tall && 'sb-sheet--tall')}>
            {ns.finals_auftraege.map((f) => (
              <li key={f.job_id ?? f.nummer}>
                <FinalTile ns={ns} f={f} />
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="ns-sec" aria-labelledby="ns-drafts">
        <div className="ns-sec__head">
          <h2 className="ns-sec__title" id="ns-drafts">
            {ns.bewertung.modus === 'qwen' && z.bewertet ? 'Alle Entwürfe nach Punkten' : 'Alle Entwürfe'}
          </h2>
          {z.bewertet > 0 && <span className="ns-sec__note">Punkte sind Qwens Einschätzung, nicht gemessen.</span>}
        </div>
        <ul className={cx('sb-sheet ns-sheet', wide && 'sb-sheet--wide', tall && 'sb-sheet--tall')}>
          {(z.bewertet ? ranked : ns.entwuerfe).map((d) => (
            <li key={d.job_id}>
              <DraftTile ns={ns} d={d} />
            </li>
          ))}
        </ul>
      </section>

      <details className="sb-story-peek">
        <summary>Prompts dieser Nacht</summary>
        <ol className="ns-prompt-list">
          {ns.prompts.map((p, i) => (
            <li key={i} lang="en">
              {p.prompt} <span className="ns-prompt-list__n">· {p.anzahl === 1 ? '1 Entwurf' : `${p.anzahl} Entwürfe`}</span>
            </li>
          ))}
        </ol>
      </details>

      {!running && (
        <div className="ns-foot">
          <button type="button" className="btn btn--ghost-danger btn--sm" onClick={() => setAsking('loeschen')}>
            <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
            Aus der Liste entfernen …
          </button>
        </div>
      )}

      <ConfirmDialog
        open={asking === 'abbrechen'}
        title="Nachtschicht stoppen?"
        confirmLabel="Nachtschicht stoppen"
        cancelLabel="Weiterlaufen lassen"
        danger
        busy={busy}
        onCancel={() => setAsking(null)}
        onConfirm={() => void act('abbrechen')}
      >
        Wartende Entwürfe und Finals werden aus der Warteschlange genommen. Was schon fertig ist, bleibt in der Galerie.
      </ConfirmDialog>
      <ConfirmDialog
        open={asking === 'loeschen'}
        title="Nachtschicht entfernen?"
        confirmLabel="Entfernen"
        danger
        busy={busy}
        onCancel={() => setAsking(null)}
        onConfirm={() => void act('loeschen')}
      >
        Die Übersicht verschwindet aus der Seitenleiste. Entwürfe und Finals bleiben in der Galerie.
      </ConfirmDialog>
    </div>
  )
}

function Summary({ ns }: { ns: Nachtschicht }) {
  const z = ns.zahlen
  const parts = [`${integer(z.fertig)} von ${integer(z.entwuerfe)} Entwürfen`]
  if (z.bewertet) parts.push(`${integer(z.bewertet)} bewertet`)
  if (z.finals) parts.push(z.finals_fertig === 1 ? '1 Final' : `${integer(z.finals_fertig)} Finals`)
  if (z.fehler) parts.push(z.fehler === 1 ? '1 Fehler' : `${integer(z.fehler)} Fehler`)
  const when = ns.finished_at
    ? `${ns.phase === 'abgebrochen' ? 'Abgebrochen' : 'Fertig'} ${chatDate(ns.finished_at).startsWith('Heute') ? `heute um ${timeOf(ns.finished_at)}` : chatDate(ns.finished_at)}`
    : phaseTitle(ns)
  return (
    <div className={cx('ns-summary', ns.phase === 'abgebrochen' && 'is-cancelled')}>
      <h2 className="ns-summary__title">{when}</h2>
      <p className="ns-summary__line">{parts.join(' · ')}</p>
      {ns.hinweis && <p className="ns-summary__note">{ns.hinweis}</p>}
    </div>
  )
}

function Score({ punkte }: { punkte: number | null }) {
  if (punkte == null) return null
  return (
    <span className={cx('ns-score', punkte >= 8 && 'is-high', punkte < 5 && 'is-low')}>
      {punkte}
      <span aria-hidden>/10</span>
      <span className="sr-only"> von 10 Punkten</span>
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
    ? (error ?? 'Fehlgeschlagen')
    : state === 'abgebrochen'
      ? 'Abgebrochen'
      : state === 'weg'
        ? 'Liegt im Papierkorb'
        : state === 'druckt' || state === 'laedt_modell'
          ? 'Rechnet …'
          : 'Wartet'

function DraftTile({ ns, d }: { ns: Nachtschicht; d: NachtschichtEntwurf }) {
  const prompt = ns.prompts[d.prompt_index]?.prompt ?? ''
  const line = useStateLine(d.image ? null : d.job_id, d.state, d.error)
  return (
    <figure className={cx('sb-tile ns-tile', d.final && 'is-final')}>
      <div className="sb-tile__frame" style={{ aspectRatio: `${ns.width} / ${ns.height}` }}>
        <Frame
          img={d.image}
          label={`${d.sheet ?? 'Entwurf'} ansehen${d.punkte != null ? `, ${d.punkte} von 10 Punkten` : ''}`}
          jobId={d.job_id}
          state={d.state}
          error={d.error}
        />
        {d.final && (
          <span className="ns-tile__final" title="Wurde zum Final verfeinert">
            <Sparkles width={12} height={12} strokeWidth={2} aria-hidden /> Final
          </span>
        )}
      </div>
      <figcaption className="sb-tile__cap">
        <span className="sb-tile__head">
          <span className="sb-tile__title">{d.sheet ?? `Entwurf ${d.nummer}`}</span>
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

function FinalTile({ ns, f }: { ns: Nachtschicht; f: NachtschichtFinal }) {
  const line = useStateLine(f.image ? null : f.job_id, f.state, f.error)
  return (
    <figure className="sb-tile ns-tile">
      <div className="sb-tile__frame" style={{ aspectRatio: `${ns.width} / ${ns.height}` }}>
        <Frame img={f.image} label={`Final ${f.sheet ?? ''} ansehen`} jobId={f.job_id} state={f.state} error={f.error} />
      </div>
      <figcaption className="sb-tile__cap">
        <span className="sb-tile__head">
          <span className="sb-tile__title">{f.sheet ? `Final ${f.sheet}` : 'Final'}</span>
          <Score punkte={f.punkte} />
        </span>
        {f.grund && <span className="sb-tile__desc">{f.grund}</span>}
        {!f.image && <span className={cx('sb-tile__meta', f.state === 'fehler' && 'is-err')}>{line}</span>}
      </figcaption>
    </figure>
  )
}
