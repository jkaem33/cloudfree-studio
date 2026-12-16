import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ArrowUp, BookOpenText, Check, ChevronDown, ChevronRight, Copy, Folder, FolderPlus, RefreshCw, Search, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { DescribeStatus, FolderListing, KnowledgeFolder, KnowledgeOverview, KnowledgePassage, KnowledgeStatus, Settings, SettingsPatch, StudioImage } from '../api/types'
import { errorText, useStudio } from '../state/studio'
import { integer } from '../lib/format'
import { passagePlace } from '../lib/wissenLinks'
import { RowState, Section, Switch } from './Einstellungen'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, copyText, cx, useToast, useToastHost } from './ui'

/* ---------- "Wissen" in the chat composer ---------- */

const KNOWLEDGE_KEY = 'studio.wissen'

/** The composer's "Wissen" chip: remembered in this browser, like Denken. */
export function useKnowledgeToggle(): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(() => {
    try {
      return localStorage.getItem(KNOWLEDGE_KEY) === '1'
    } catch {
      return false
    }
  })
  const set = useCallback((v: boolean) => {
    setOn(v)
    try {
      localStorage.setItem(KNOWLEDGE_KEY, v ? '1' : '0')
    } catch {
      /* private mode: the chip still works for this tab */
    }
  }, [])
  return [on, set]
}

/** Shown once at least one folder is shared (the chip makes no sense before). */
export function KnowledgeChip({ on, onToggle, status }: { on: boolean; onToggle: (on: boolean) => void; status: KnowledgeStatus }) {
  const empty = status.chunks === 0
  const title = empty
    ? 'Deine Ordner sind noch nicht indiziert; Cloudfree Studio macht das, wenn der Mac nichts anderes rechnet.'
    : `Sucht in deinen freigegebenen Ordnern (${integer(status.files)} ${status.files === 1 ? 'Datei' : 'Dateien'}) passende Stellen und gibt sie Qwen mit. Qwen nennt sie als [W1] …`
  return (
    <button type="button" className={cx('chip', on && 'is-on')} aria-pressed={on} onClick={() => onToggle(!on)} title={title}>
      <BookOpenText width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span className="chip-label">Wissen</span>
    </button>
  )
}

/* ---------- passages under an own message ---------- */

export function sourceName(p: KnowledgePassage): string {
  const place = passagePlace(p)
  return `${p.name}${place ? `, ${place}` : ''}`
}

/** "3 Fundstellen aus deinen Ordnern" under the question; open lists them, a row opens the passage. */
export function MessageSources({
  passages,
  hint,
  onOpen,
}: {
  passages: KnowledgePassage[]
  hint?: string | null
  onOpen: (p: KnowledgePassage) => void
}) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  if (!passages.length) {
    return (
      <p className="msg-sources__hint">
        <BookOpenText width={13} height={13} strokeWidth={1.75} aria-hidden />
        {hint || 'In deinen Ordnern stand nichts Passendes.'}
      </p>
    )
  }
  const n = passages.length
  return (
    <div className="msg-sources">
      <button type="button" className="msg-sources__toggle" aria-expanded={open} aria-controls={listId} onClick={() => setOpen((o) => !o)}>
        <BookOpenText width={14} height={14} strokeWidth={1.75} aria-hidden />
        {n === 1 ? '1 Fundstelle' : `${integer(n)} Fundstellen`} aus deinen Ordnern
        <ChevronDown className={cx('msg-sources__chev', open && 'is-open')} width={14} height={14} strokeWidth={1.75} aria-hidden />
      </button>
      {open && (
        <ol className="msg-sources__list" id={listId}>
          {passages.map((p) => (
            <li key={p.n}>
              <button type="button" className="msg-source" onClick={() => onOpen(p)}>
                <span className="msg-source__n">W{p.n}</span>
                <span className="msg-source__text">
                  <span className="msg-source__name">{sourceName(p)}</span>
                  <span className="msg-source__snippet">{p.text}</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

/** The passage as Qwen got it, with where it lives on the Mac. */
export function PassageDialog({ passage, onClose }: { passage: KnowledgePassage | null; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const [copied, setCopied] = useState(false)
  useToastHost(ref, !!passage)
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (passage && !d.open) d.showModal()
    if (!passage && d.open) d.close()
    setCopied(false)
  }, [passage])
  return (
    <dialog
      ref={ref}
      className="confirm ps-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      {passage && (
        <div className="ps-dialog__box">
          <header className="ci-dialog__head">
            <h2 id={titleId} className="ci-dialog__title">
              <span className="ps-dialog__n">W{passage.n}</span> {sourceName(passage)}
            </h2>
            <IconButton label="Schließen" onClick={onClose} autoFocus>
              <X width={18} height={18} aria-hidden />
            </IconButton>
          </header>
          <p className="ps-dialog__path">
            <span title={passage.pfad}>{passage.rel}</span>
            <button
              type="button"
              className="link-btn"
              onClick={async () => {
                if (await copyText(passage.pfad)) setCopied(true)
              }}
            >
              {copied ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
              {copied ? 'Pfad kopiert' : 'Pfad kopieren'}
            </button>
          </p>
          <div className="ps-dialog__text">{passage.text}</div>
          <p className="ci-dialog__note">Diesen Auszug hat Qwen zur Frage bekommen. Die Datei selbst bleibt, wo sie ist.</p>
        </div>
      )}
    </dialog>
  )
}

/* ---------- settings: idle work and shared folders ---------- */

function describeLine(s: DescribeStatus | undefined): string {
  if (!s) return ''
  const count = s.total ? `${integer(s.described)} von ${integer(s.total)} Bildern beschrieben` : 'Noch keine Bilder'
  switch (s.state) {
    case 'fehlt':
      return 'Das Helfer-Modell mit Bildverständnis fehlt (modelle/Qwen3.5-4B-4bit).'
    case 'aus':
      return `Pausiert · ${count}`
    case 'arbeitet':
      return `Beschreibt ${s.current ?? 'ein Bild'} · ${count}`
    case 'wartet':
      return `${count} · wartet: ${s.reason ?? 'Leerlauf'}`
    default:
      return s.total === 1 ? 'Das Bild ist beschrieben.' : s.total ? `Alle ${integer(s.total)} Bilder beschrieben.` : count
  }
}

function knowledgeLine(s: KnowledgeStatus | undefined): string {
  if (!s) return ''
  const files = `${countText(s.files, 'Datei', 'Dateien')} · ${countText(s.chunks, 'Abschnitt', 'Abschnitte')}`
  const pending = s.pending ? ` · noch ${integer(s.pending)} ${s.pending === 1 ? 'Datei' : 'Dateien'}` : ''
  switch (s.state) {
    case 'fehlt':
      return 'Das Embedding-Modell fehlt (modelle/Qwen3-Embedding-0.6B-8bit).'
    case 'leer':
      return 'Noch kein Ordner freigegeben.'
    case 'aus':
      return `Pausiert · ${files}${pending}`
    case 'prueft':
      return `Sieht die Ordner durch … · ${files}`
    case 'arbeitet':
      return `Liest ${s.current ?? 'eine Datei'} · ${files}${pending}`
    case 'wartet':
      return `${files}${pending} · wartet: ${s.reason ?? 'Leerlauf'}`
    default:
      return `Aktuell · ${files}`
  }
}

/** "Wissen": descriptions in idle time, shared folders, a probe search. */
export function KnowledgeSection({
  settings,
  save,
  row,
}: {
  settings: Settings
  save: (key: string, patch: SettingsPatch) => Promise<boolean>
  row: (key: string) => { busy: boolean; saved: boolean; error: string | null }
}) {
  const { status, connection } = useStudio()
  const toast = useToast()
  const idle = status?.leerlauf
  const [data, setData] = useState<KnowledgeOverview | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [picker, setPicker] = useState(false)
  const [removing, setRemoving] = useState<KnowledgeFolder | null>(null)
  const [removeBusy, setRemoveBusy] = useState(false)
  const [removeError, setRemoveError] = useState<string | null>(null)
  const [errorsOpen, setErrorsOpen] = useState(false)
  const addRef = useRef<HTMLButtonElement>(null)
  const describeId = useId()
  const indexId = useId()
  const errorsId = useId()

  const load = useCallback(async () => {
    try {
      setData(await api.knowledge())
      setLoadError(null)
    } catch (err) {
      setLoadError(errorText(err))
    }
  }, [])

  // the overview follows the index (status pushes the counts; the folder list is fetched again,
  // at most every 2 s while indexing runs file after file)
  const stamp = idle ? `${idle.wissen.files}/${idle.wissen.chunks}/${idle.wissen.errors}/${idle.wissen.folders}` : ''
  const loadedOnce = useRef(false)
  useEffect(() => {
    if (connection === 'offline') return
    if (!loadedOnce.current) {
      loadedOnce.current = true
      void load()
      return
    }
    const t = window.setTimeout(() => void load(), 2000)
    return () => window.clearTimeout(t)
  }, [load, stamp, connection])

  const folders = data?.ordner ?? []
  const errors = data?.fehler ?? []
  const wissen = idle?.wissen ?? data?.status

  return (
    <Section title="Wissen">
      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${describeId}-l`}>
            Bilder beschreiben
          </span>
          <p className="set-row__hint" id={`${describeId}-h`}>
            Im Leerlauf schreibt Qwen3.5 4B zu jedem Bild eine kurze deutsche Beschreibung und Schlagwörter. Die Galerie-Suche findet
            Bilder dann auch auf Deutsch.
          </p>
          <p className={cx('set-row__status', idle?.beschreiben.state === 'arbeitet' && 'is-busy')}>{describeLine(idle?.beschreiben)}</p>
        </div>
        <div className="set-row__control">
          <RowState {...row('beschreiben')} />
          <Switch
            checked={settings.bilder_beschreiben}
            onChange={(v) => void save('beschreiben', { bilder_beschreiben: v })}
            labelledBy={`${describeId}-l`}
            describedBy={`${describeId}-h`}
            disabled={row('beschreiben').busy || idle?.beschreiben.available === false}
          />
        </div>
        {row('beschreiben').error && <RowState error={row('beschreiben').error} />}
      </div>

      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${indexId}-l`}>
            Ordner indizieren
          </span>
          <p className="set-row__hint" id={`${indexId}-h`}>
            Cloudfree Studio liest PDF, TXT und Markdown in den Ordnern unten. Mit „Wissen“ im Chat bekommt Qwen die passenden Stellen und nennt sie
            als Quelle. Gerechnet wird nur im Leerlauf und am Netzteil; nichts verlässt den Mac.
          </p>
          <p className={cx('set-row__status', wissen?.state === 'arbeitet' && 'is-busy')}>{knowledgeLine(wissen)}</p>
        </div>
        <div className="set-row__control">
          <RowState {...row('wissen')} />
          <Switch
            checked={settings.wissen_indizieren}
            onChange={(v) => void save('wissen', { wissen_indizieren: v })}
            labelledBy={`${indexId}-l`}
            describedBy={`${indexId}-h`}
            disabled={row('wissen').busy || wissen?.available === false}
          />
        </div>
        {row('wissen').error && <RowState error={row('wissen').error} />}
      </div>

      <div className="set-row set-row--stack">
        <div className="kn-head">
          <span className="set-row__label">Freigegebene Ordner</span>
          <span className="kn-head__actions">
            {folders.length > 0 && (
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={async () => {
                  try {
                    await api.reindexKnowledge()
                    toast('Cloudfree Studio sieht die Ordner im nächsten Leerlauf neu durch.')
                  } catch (err) {
                    toast(errorText(err), 'error')
                  }
                }}
              >
                <RefreshCw width={14} height={14} strokeWidth={1.75} aria-hidden />
                Neu durchsehen
              </button>
            )}
            <button ref={addRef} type="button" className="btn btn--secondary btn--sm" onClick={() => setPicker(true)} disabled={connection === 'offline'}>
              <FolderPlus width={15} height={15} strokeWidth={1.75} aria-hidden />
              Ordner hinzufügen …
            </button>
          </span>
        </div>
        {loadError && !data && <ErrorNote onRetry={() => void load()}>Ordner nicht geladen. {loadError}</ErrorNote>}
        {data && folders.length === 0 && (
          <p className="kn-empty">Noch kein Ordner. Cloudfree Studio liest nur, was du hier freigibst, und nur in deinem Benutzerordner.</p>
        )}
        {folders.length > 0 && (
          <ul className="kn-folders">
            {folders.map((f) => (
              <li key={f.id} className="kn-folder">
                <span className="kn-folder__icon" aria-hidden>
                  <Folder width={16} height={16} strokeWidth={1.75} />
                </span>
                <span className="kn-folder__text">
                  <span className="kn-folder__name">{f.name}</span>
                  <span className="kn-folder__path" title={f.pfad}>
                    {f.anzeige ?? homeShort(f.pfad)}
                  </span>
                  {f.fehlt ? (
                    <span className="kn-folder__meta is-warn">Gerade nicht da (z. B. externe Platte). Der Index bleibt.</span>
                  ) : (
                    <span className="kn-folder__meta">
                      {countText(f.dateien, 'Datei', 'Dateien')} · {countText(f.abschnitte, 'Abschnitt', 'Abschnitte')}
                      {f.fehler > 0 && <span className="is-warn"> · {integer(f.fehler)} nicht lesbar</span>}
                    </span>
                  )}
                </span>
                <IconButton
                  label={`Freigabe für ${f.name} entfernen`}
                  size="sm"
                  onClick={() => {
                    setRemoveError(null)
                    setRemoving(f)
                  }}
                >
                  <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                </IconButton>
              </li>
            ))}
          </ul>
        )}
        {errors.length > 0 && (
          <div className="kn-errors">
            <button type="button" className="link-btn link-btn--muted" aria-expanded={errorsOpen} aria-controls={errorsId} onClick={() => setErrorsOpen((o) => !o)}>
              <ChevronRight className={cx('kn-errors__chev', errorsOpen && 'is-open')} width={14} height={14} strokeWidth={1.75} aria-hidden />
              {errors.length === 1 ? '1 Datei' : `${integer(errors.length)} Dateien`} nicht lesbar
            </button>
            {errorsOpen && (
              <ul className="kn-errors__list" id={errorsId}>
                {errors.map((e) => (
                  <li key={e.rel}>
                    <span className="kn-errors__name">{e.rel}</span> · {e.grund}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      {(wissen?.chunks ?? 0) > 0 && <ProbeRow />}

      <FolderPicker
        open={picker}
        onClose={() => {
          setPicker(false)
          requestAnimationFrame(() => addRef.current?.focus())
        }}
        onAdded={(f) => {
          setPicker(false)
          void load()
          toast(`${f.name} freigegeben. Cloudfree Studio liest den Ordner, wenn der Mac nichts anderes rechnet.`)
          requestAnimationFrame(() => addRef.current?.focus())
        }}
        shortcuts={data?.schnellwahl ?? []}
      />
      <ConfirmDialog
        open={!!removing}
        title={removing ? `${removing.name} aus dem Wissen nehmen?` : ''}
        confirmLabel="Freigabe entfernen"
        danger
        busy={removeBusy}
        error={removeError}
        onCancel={() => {
          setRemoving(null)
          requestAnimationFrame(() => addRef.current?.focus())
        }}
        onConfirm={async () => {
          if (!removing) return
          setRemoveBusy(true)
          try {
            await api.removeKnowledgeFolder(removing.id)
            toast(`${removing.name} ist nicht mehr freigegeben.`)
            setRemoving(null)
            void load()
            requestAnimationFrame(() => addRef.current?.focus())
          } catch (err) {
            setRemoveError(errorText(err))
          } finally {
            setRemoveBusy(false)
          }
        }}
      >
        <p>Deine Dateien bleiben, wie sie sind. Cloudfree Studio vergisst nur seinen Index für diesen Ordner und nutzt ihn im Chat nicht mehr.</p>
      </ConfirmDialog>
    </Section>
  )
}

function countText(n: number, one: string, many: string): string {
  return `${integer(n)} ${n === 1 ? one : many}`
}

function homeShort(path: string): string {
  const m = /^\/Users\/[^/]+(\/.*)?$/.exec(path)
  return m ? `~${m[1] ?? ''}` : path
}

/** Try a question: shows what Qwen would get (and proves the index works). */
function ProbeRow() {
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [hits, setHits] = useState<KnowledgePassage[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [shown, setShown] = useState<KnowledgePassage | null>(null)
  const id = useId()
  const run = async () => {
    const frage = q.trim()
    if (!frage || busy) return
    setBusy(true)
    setError(null)
    try {
      setHits((await api.probeKnowledge(frage)).treffer)
    } catch (err) {
      setError(errorText(err))
      setHits(null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="set-row set-row--stack">
      <div className="set-row__text">
        <label className="set-row__label" htmlFor={id}>
          Frage ausprobieren
        </label>
        <p className="set-row__hint" id={`${id}-h`}>
          Zeigt, welche Stellen Qwen zu dieser Frage bekäme. Es antwortet nichts.
        </p>
      </div>
      <form
        className="kn-probe"
        onSubmit={(e) => {
          e.preventDefault()
          void run()
        }}
      >
        <input
          id={id}
          className="input kn-probe__input"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="z. B. Wie hoch ist die Kaution?"
          aria-describedby={`${id}-h`}
          maxLength={2000}
        />
        <button type="submit" className="btn btn--secondary" disabled={!q.trim() || busy}>
          {busy ? <Spinner size={14} /> : <Search width={15} height={15} strokeWidth={1.75} aria-hidden />}
          Suchen
        </button>
      </form>
      {error && <ErrorNote>{error}</ErrorNote>}
      <p className="sr-only" role="status">
        {hits == null ? '' : hits.length ? `${hits.length} Fundstellen` : 'Keine passende Stelle gefunden'}
      </p>
      {hits && hits.length === 0 && <p className="kn-empty">Keine passende Stelle gefunden.</p>}
      {hits && hits.length > 0 && (
        <ol className="msg-sources__list kn-probe__hits">
          {hits.map((p) => (
            <li key={p.n}>
              <button type="button" className="msg-source" onClick={() => setShown(p)}>
                <span className="msg-source__n">W{p.n}</span>
                <span className="msg-source__text">
                  <span className="msg-source__name">
                    {p.rel}
                    {passagePlace(p) ? `, ${passagePlace(p)}` : ''}
                  </span>
                  <span className="msg-source__snippet">{p.text}</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
      )}
      <PassageDialog passage={shown} onClose={() => setShown(null)} />
    </div>
  )
}

/** Pick a folder inside your home folder: the server lists subfolders (names only). */
function FolderPicker({
  open,
  onClose,
  onAdded,
  shortcuts,
}: {
  open: boolean
  onClose: () => void
  onAdded: (f: KnowledgeFolder) => void
  shortcuts: { name: string; pfad: string }[]
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const listRef = useRef<HTMLUListElement>(null)
  const [listing, setListing] = useState<FolderListing | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const ctrl = useRef<AbortController | null>(null)
  useToastHost(ref, open)

  const go = useCallback(async (pfad: string | null, focusList = false) => {
    ctrl.current?.abort()
    const c = new AbortController()
    ctrl.current = c
    setLoading(true)
    setError(null)
    try {
      const next = await api.browseFolders(pfad, c.signal)
      setListing(next)
      if (focusList) requestAnimationFrame(() => (listRef.current?.querySelector('button') as HTMLButtonElement | null)?.focus())
    } catch (err) {
      if (c.signal.aborted) return
      setError(errorText(err))
    } finally {
      if (!c.signal.aborted) setLoading(false)
    }
  }, [])

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) {
      d.showModal()
      void go(null)
    }
    if (!open && d.open) d.close()
  }, [open, go])

  const add = async () => {
    if (!listing || adding) return
    setAdding(true)
    setError(null)
    try {
      onAdded(await api.addKnowledgeFolder(listing.pfad))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setAdding(false)
    }
  }

  return (
    <dialog
      ref={ref}
      className="confirm fp-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="fp-dialog__box">
        <header className="ci-dialog__head">
          <h2 id={titleId} className="ci-dialog__title">
            Ordner freigeben
          </h2>
          <IconButton label="Schließen" onClick={onClose}>
            <X width={18} height={18} aria-hidden />
          </IconButton>
        </header>
        {shortcuts.length > 0 && (
          <div className="fp-shortcuts" role="group" aria-label="Schnellwahl">
            {shortcuts.map((s) => (
              <button
                key={s.pfad}
                type="button"
                className={cx('chip', listing?.pfad === s.pfad && 'is-on')}
                aria-pressed={listing?.pfad === s.pfad}
                onClick={() => void go(s.pfad, true)}>
                {s.name}
              </button>
            ))}
          </div>
        )}
        <div className="fp-where">
          <IconButton
            label="Übergeordneter Ordner"
            size="sm"
            disabled={!listing?.eltern || loading}
            onClick={() => listing?.eltern && void go(listing.eltern, true)}
          >
            <ArrowUp width={16} height={16} strokeWidth={1.75} aria-hidden />
          </IconButton>
          <span className="fp-where__path" aria-live="polite">
            {listing?.anzeige ?? '~'}
          </span>
          {loading && <Spinner size={14} label="Lädt" />}
        </div>
        <ul className="fp-list" ref={listRef} aria-label={`Ordner in ${listing?.name ?? 'deinem Benutzerordner'}`} aria-busy={loading}>
          {listing?.ordner.map((o) => (
            <li key={o.pfad}>
              <button type="button" className="fp-item" onClick={() => void go(o.pfad, true)}>
                <Folder width={16} height={16} strokeWidth={1.75} aria-hidden />
                <span className="fp-item__name">{o.name}</span>
                <ChevronRight width={15} height={15} strokeWidth={1.75} aria-hidden className="fp-item__chev" />
              </button>
            </li>
          ))}
          {listing && listing.ordner.length === 0 && <li className="fp-empty">Keine Unterordner.</li>}
          {listing && listing.mehr > 0 && <li className="fp-empty">… und {integer(listing.mehr)} weitere</li>}
        </ul>
        {error && <ErrorNote>{error}</ErrorNote>}
        <p className="ci-dialog__note">
          {listing && !listing.waehlbar
            ? listing.eltern == null
              ? 'Den ganzen Benutzerordner gibt Cloudfree Studio nicht frei. Öffne einen Ordner darin.'
              : 'Diesen Ordner gibt Cloudfree Studio nicht frei (versteckt, Systemdaten oder eigene Daten von Cloudfree Studio).'
            : 'Cloudfree Studio liest PDF, TXT und Markdown darin, auch in Unterordnern, aber keine versteckten Dateien.'}
        </p>
        <div className="confirm__actions">
          <button type="button" className="btn btn--secondary" onClick={onClose}>
            Abbrechen
          </button>
          <button type="button" className="btn btn--primary" onClick={() => void add()} disabled={!listing?.waehlbar || adding || loading}>
            {adding && <Spinner size={14} />}
            {listing && listing.waehlbar ? `„${listing.name}“ freigeben` : 'Diesen Ordner freigeben'}
          </button>
        </div>
      </div>
    </dialog>
  )
}

/* ---------- viewer: the image's German description ---------- */

export function ImageDescription({ img }: { img: StudioImage }) {
  const { status } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  /** Inline "Beschreibung verwerfen?": there is no way back once it is gone. */
  const [asking, setAsking] = useState(false)
  const blockRef = useRef<HTMLDivElement>(null)
  const describe = status?.leerlauf?.beschreiben
  // after a discard the block changes: keep keyboard focus here, on the label
  const focusLabel = () =>
    requestAnimationFrame(() => blockRef.current?.querySelector<HTMLElement>('.viewer__label')?.focus({ preventScroll: true }))
  if (!img.beschreibung) {
    if (!describe?.available) return null
    return (
      <div className="viewer__block viewer__desc" ref={blockRef}>
        <span className="viewer__label" tabIndex={-1}>
          Beschreibung
        </span>
        <p className="viewer__desc-none">
          {describe.enabled
            ? 'Noch keine. Cloudfree Studio schreibt sie, wenn der Mac nichts anderes rechnet.'
            : 'Noch keine. Bilder beschreiben ist in den Einstellungen pausiert.'}
        </p>
      </div>
    )
  }
  const forget = async () => {
    setBusy(true)
    try {
      await api.forgetDescription(img.id)
      setAsking(false)
      toast('Beschreibung verworfen. Cloudfree Studio schreibt eine neue, sobald der Mac frei ist.')
      focusLabel()
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="viewer__block viewer__desc" ref={blockRef}>
      <div className="viewer__label-row">
        <span className="viewer__label" tabIndex={-1}>
          Beschreibung
        </span>
        {/* only when Studio will actually write a new one (Bilder beschreiben is on) */}
        {describe?.enabled &&
          (asking ? (
            <div
              className="cs-row__confirm"
              role="group"
              aria-label="Beschreibung verwerfen"
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault()
                  e.stopPropagation()
                  setAsking(false)
                  focusLabel()
                }
              }}
            >
              <span className="cs-row__ask">Beschreibung verwerfen?</span>
              <button
                type="button"
                className="btn btn--ghost btn--xs"
                autoFocus
                onClick={() => {
                  setAsking(false)
                  focusLabel()
                }}
              >
                Nein
              </button>
              <button type="button" className="btn btn--danger btn--xs" disabled={busy} onClick={() => void forget()}>
                {busy && <Spinner size={12} />}
                Ja, verwerfen
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="link-btn link-btn--muted"
              title="Beschreibung verwerfen; Cloudfree Studio schreibt im nächsten Leerlauf eine neue"
              onClick={() => setAsking(true)}
            >
              <RefreshCw width={12} height={12} aria-hidden />
              Neu schreiben lassen
            </button>
          ))}
      </div>
      <p className="viewer__desc-text">{img.beschreibung}</p>
      {!!img.tags?.length && (
        <ul className="viewer__tags" aria-label="Schlagwörter">
          {img.tags.map((t) => (
            <li key={t} className="viewer__tag">
              {t}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

