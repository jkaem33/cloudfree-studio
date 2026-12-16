import { useCallback, useEffect, useId, useRef, useState, type CSSProperties } from 'react'
import { AtSign, Dices, ImageOff, ImageUp, Pencil, RotateCcw, Search, Star, Trash2, UserRound, X } from 'lucide-react'
import { api } from '../api/client'
import type { Figur, StudioImage, TrashItem } from '../api/types'
import { errorText, useStudio, type DraftVorlage } from '../state/studio'
import { PRESET_LABEL, VORLAGE, chatDate, strengthText, integer, randomSeed, shortPrompt } from '../lib/format'
import { MenuButton, type MenuEntry } from './ChatExtras'
import { ErrorNote, IconButton, Segmented, Spinner, cx, useToast } from './ui'

/* ---------- search over the whole gallery (header of the Bild pane) ---------- */

/** Searches prompts, sheet numbers and figures on the server; 250 ms after the last key. */
export function GallerySearch() {
  const { view, setView, gallery } = useStudio()
  const [text, setText] = useState(view.q)
  const inputRef = useRef<HTMLInputElement>(null)
  // screen readers hear the result once the server answered ("5 Bilder gefunden")
  const q = view.q.trim()
  const result = !q || gallery.loading || gallery.total == null
    ? null
    : gallery.total === 0
      ? `Nichts gefunden für „${q}“`
      : gallery.total === 1
        ? '1 Bild gefunden'
        : `${integer(gallery.total)} Bilder gefunden`
  const [announce, setAnnounce] = useState('')
  useEffect(() => {
    if (!q) setAnnounce('')
    else if (result) setAnnounce(result)
  }, [q, result])
  // a reset from elsewhere (e.g. "In Arbeit" jumps to Alle) clears the field too
  useEffect(() => {
    setText(view.q)
  }, [view.q])
  useEffect(() => {
    if (text === view.q) return
    const t = window.setTimeout(() => setView({ q: text.trim() ? text : '' }), 250)
    return () => window.clearTimeout(t)
  }, [text, view.q, setView])
  if (view.filter === 'papierkorb') return null
  return (
    <div className={cx('side-search gallery-search', text && 'has-value')} role="search">
      <Search width={15} height={15} strokeWidth={1.75} aria-hidden className="side-search__icon" />
      <label htmlFor="gallery-search" className="sr-only">
        Bilder durchsuchen
      </label>
      <input
        ref={inputRef}
        id="gallery-search"
        type="search"
        className="side-search__input"
        placeholder="Bilder durchsuchen"
        title="Sucht im Prompt, in der Blattnummer und in den deutschen Beschreibungen und Schlagwörtern"
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && text) {
            e.preventDefault()
            e.stopPropagation()
            setText('')
            setView({ q: '' })
          }
        }}
      />
      {text && (
        <button
          type="button"
          className="side-search__clear"
          aria-label="Suche leeren"
          onClick={() => {
            setText('')
            setView({ q: '' })
            inputRef.current?.focus()
          }}
        >
          <X width={14} height={14} aria-hidden />
        </button>
      )}
      <span className="sr-only" role="status">
        {announce}
      </span>
    </div>
  )
}

/* ---------- stars (0–5) ---------- */

export function StarRating({ img }: { img: StudioImage }) {
  const { setStars } = useStudio()
  const toast = useToast()
  const [hover, setHover] = useState<number | null>(null)
  const value = img.sterne ?? 0
  const shown = hover ?? value
  const set = async (n: number) => {
    try {
      // the same star again clears the rating
      await setStars(img, n === value ? 0 : n)
    } catch (err) {
      toast(`Bewertung nicht gespeichert: ${errorText(err)}`, 'error')
    }
  }
  return (
    <div className="stars" role="radiogroup" aria-label="Bewertung" onPointerLeave={() => setHover(null)}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          type="button"
          role="radio"
          aria-checked={value === n}
          aria-label={n === 1 ? '1 Stern' : `${n} Sterne`}
          tabIndex={value === n || (value === 0 && n === 1) ? 0 : -1}
          className={cx('stars__star', n <= shown && 'is-on')}
          onPointerEnter={() => setHover(n)}
          onClick={() => set(n)}
          onKeyDown={(e) => {
            const d = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0
            if (!d) return
            e.preventDefault()
            const next = Math.min(5, Math.max(1, (value || 1) + (value ? d : 0)))
            void set(next)
            ;(e.currentTarget.parentElement?.children[next - 1] as HTMLElement | undefined)?.focus()
          }}
        >
          <Star width={16} height={16} strokeWidth={1.75} aria-hidden />
        </button>
      ))}
    </div>
  )
}

/* ---------- trash view: restore instead of confirm dialogs ---------- */

export function TrashView() {
  const { trash, reloadTrash, restoreImage, connection } = useStudio()
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  const emptyHeading = useRef<HTMLHeadingElement>(null)
  const loading = !trash.loaded && !trash.error && connection !== 'offline'
  const restore = async (item: TrashItem) => {
    setBusy(item.id)
    // the restored tile leaves with its button: focus moves to the next one (or the empty state)
    const at = trash.items.findIndex((x) => x.id === item.id)
    const neighbour = trash.items[at + 1] ?? trash.items[at - 1]
    try {
      const img = await restoreImage(item.id)
      toast(`${img.sheet ?? 'Bild'} ist wieder in der Galerie`)
      requestAnimationFrame(() =>
        requestAnimationFrame(() => {
          const next = neighbour
            ? document.querySelector<HTMLButtonElement>(`[data-restore="${CSS.escape(neighbour.id)}"]`)
            : emptyHeading.current
          next?.focus()
        }),
      )
    } catch (err) {
      toast(`Wiederherstellen ging nicht: ${errorText(err)}`, 'error')
      void reloadTrash()
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="feed-scroll">
      <div className="feed trash">
        {loading && (
          <div className="feed__state">
            <Spinner size={18} label="Papierkorb wird geladen" />
          </div>
        )}
        {trash.error && (
          <div className="feed__state">
            <ErrorNote onRetry={reloadTrash}>Papierkorb nicht geladen. {trash.error}</ErrorNote>
          </div>
        )}
        {trash.loaded && trash.items.length === 0 && (
          <div className="feed-empty feed-empty--small">
            <h2 className="feed-empty__title" ref={emptyHeading} tabIndex={-1}>
              Der Papierkorb ist leer
            </h2>
            <p className="feed-empty__text">Bilder, die du in den Papierkorb legst, landen hier und lassen sich zurückholen.</p>
          </div>
        )}
        {trash.items.length > 0 && (
          <>
            <p className="trash__note">
              Bilder hier liegen in medien/papierkorb. Cloudfree Studio löscht nichts endgültig; das geht nur im Finder.
            </p>
            <ul className="feed__grid trash__grid">
              {trash.items.map((item) => (
                <li
                  key={item.id}
                  className="feed__item feed__item--image"
                  style={{ '--ar': item.width > 0 && item.height > 0 ? item.width / item.height : 1216 / 896 } as CSSProperties}
                >
                  <TrashTile item={item} busy={busy === item.id} onRestore={() => restore(item)} />
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  )
}

function TrashTile({ item, busy, onRestore }: { item: TrashItem; busy: boolean; onRestore: () => void }) {
  const [missing, setMissing] = useState(false)
  return (
    <div className="tile tile--image tile--trash is-loaded" role="group" aria-label={`${item.sheet ?? 'Bild'} im Papierkorb`}>
      {missing ? (
        <span className="tile__missing" aria-hidden>
          <ImageOff width={18} height={18} strokeWidth={1.75} />
          Datei fehlt
        </span>
      ) : (
        <img src={item.thumb_url} alt="" loading="lazy" decoding="async" width={item.width} height={item.height} onError={() => setMissing(true)} />
      )}
      <span className="trash__foot">
        <span className="trash__meta">
          <span className="trash__sheet">{item.sheet ?? 'Bild'}</span>
          <span className="trash__when" title={item.trashed_at ? `In den Papierkorb gelegt: ${chatDate(item.trashed_at)}` : undefined}>
            {item.trashed_at ? chatDate(item.trashed_at) : PRESET_LABEL[item.preset]}
          </span>
        </span>
        <button type="button" className="btn btn--secondary btn--xs" onClick={onRestore} disabled={busy} data-restore={item.id}>
          {busy ? <Spinner size={13} /> : <RotateCcw width={13} height={13} aria-hidden />}
          Wiederherstellen
        </button>
      </span>
      <span className="sr-only">{shortPrompt(item.prompt, 80)}</span>
    </div>
  )
}

/* ---------- own photo in the composer ---------- */

export const PHOTO_ACCEPT = 'image/png,image/jpeg,image/webp,image/heic,image/heif,.heic,.heif'

/** Upload a photo (cleaned on the server: no EXIF, no GPS) and put it into the draft. */
export function usePhotoUpload() {
  const { setDraft, draft } = useStudio()
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const upload = useCallback(
    async (file: File) => {
      abort.current?.abort()
      const ctrl = new AbortController()
      abort.current = ctrl
      setBusy(file.name)
      setError(null)
      try {
        const v = await api.uploadVorlage(file, file.name, 'foto', ctrl.signal)
        setDraft({
          vorlage: {
            id: v.id,
            name: v.name,
            url: v.url,
            width: v.width,
            height: v.height,
            rolle: draft.vorlage?.rolle ?? 'ausgang',
            staerke: draft.vorlage?.staerke ?? VORLAGE.strength,
          },
        })
      } catch (err) {
        if (!(err instanceof DOMException && err.name === 'AbortError')) setError(errorText(err))
      } finally {
        if (abort.current === ctrl) {
          abort.current = null
          setBusy(null)
        }
      }
    },
    [setDraft, draft.vorlage],
  )
  const cancel = () => {
    abort.current?.abort()
    abort.current = null
    setBusy(null)
  }
  return { upload, busy, error, clearError: () => setError(null), fail: (msg: string) => setError(msg), cancel }
}

/** The attached photo above the prompt: picture, name, role and (as starting picture) the strength. */
export function VorlageCard({
  vorlage,
  busyName,
  error,
  onCancel,
  onDismissError,
}: {
  vorlage: DraftVorlage | null
  busyName: string | null
  error: string | null
  onCancel: () => void
  onDismissError: () => void
}) {
  const { setDraft } = useStudio()
  const sliderId = useId()
  if (busyName)
    return (
      <div className="vorlage vorlage--busy" role="status">
        <Spinner size={15} />
        <span className="vorlage__text">
          <span className="vorlage__name">{busyName}</span>
          <span className="vorlage__meta">Foto wird gelesen, ohne Ortsdaten gespeichert …</span>
        </span>
        <IconButton label="Hochladen abbrechen" size="sm" onClick={onCancel}>
          <X width={14} height={14} aria-hidden />
        </IconButton>
      </div>
    )
  if (error)
    return (
      <div className="vorlage vorlage--error" role="alert">
        <ImageOff width={16} height={16} strokeWidth={1.75} aria-hidden className="vorlage__icon" />
        <span className="vorlage__text">
          <span className="vorlage__name">Foto nicht übernommen</span>
          <span className="vorlage__meta">{error}</span>
        </span>
        <IconButton label="Meldung schließen" size="sm" onClick={onDismissError}>
          <X width={14} height={14} aria-hidden />
        </IconButton>
      </div>
    )
  if (!vorlage) return null
  const set = (patch: Partial<DraftVorlage>) => setDraft({ vorlage: { ...vorlage, ...patch } })
  return (
    <div className="vorlage" role="group" aria-label="Eigenes Foto">
      <img className="vorlage__thumb" src={vorlage.url} alt="" width={vorlage.width} height={vorlage.height} />
      <div className="vorlage__body">
        <div className="vorlage__row">
          <span className="vorlage__name" title={vorlage.name}>
            {vorlage.name}
          </span>
          <Segmented
            name="vorlage-rolle"
            label="Foto verwenden als"
            size="sm"
            value={vorlage.rolle}
            onChange={(v) => set({ rolle: v })}
            options={[
              { value: 'ausgang', label: 'Ausgangsbild' },
              { value: 'referenz', label: 'Referenz' },
            ]}
          />
          <IconButton label="Foto entfernen" size="sm" onClick={() => setDraft({ vorlage: null })} className="vorlage__remove">
            <X width={14} height={14} aria-hidden />
          </IconButton>
        </div>
        {vorlage.rolle === 'ausgang' ? (
          <div className="vorlage__strength">
            <label htmlFor={sliderId} className="vorlage__label">
              Stärke <span className="vorlage__value">{strengthText(vorlage.staerke)}</span>
            </label>
            <span className="range-ends" aria-hidden>
              Nah am Foto
            </span>
            <input
              id={sliderId}
              type="range"
              className="range"
              min={VORLAGE.min}
              max={VORLAGE.max}
              step={0.05}
              value={vorlage.staerke}
              aria-valuetext={`${strengthText(vorlage.staerke)}, ${vorlage.staerke < 0.6 ? 'nah am Foto' : vorlage.staerke > 0.9 ? 'frei nach dem Prompt' : 'dazwischen'}`}
              onChange={(e) => set({ staerke: Number(e.target.value) })}
            />
            <span className="range-ends" aria-hidden>
              Frei
            </span>
          </div>
        ) : (
          <p className="vorlage__hint">Das Foto wirkt als Vorbild für Personen, Kleidung und Stimmung, nicht als Bildaufbau.</p>
        )}
      </div>
    </div>
  )
}

/** The photo chip in the composer bar: opens the file picker. */
export function PhotoChip({ onFile, disabled, on }: { onFile: (f: File) => void; disabled?: boolean; on?: boolean }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <button
        type="button"
        className={cx('chip chip--icon', on && 'is-on')}
        aria-label={on ? 'Anderes Foto wählen' : 'Eigenes Foto als Vorlage'}
        title="Eigenes Foto als Ausgangsbild oder Referenz (PNG, JPEG, HEIC)"
        disabled={disabled}
        onClick={() => input.current?.click()}
      >
        <ImageUp width={15} height={15} strokeWidth={1.75} aria-hidden />
        <span className="chip-label">Foto</span>
      </button>
      <input
        ref={input}
        type="file"
        accept={PHOTO_ACCEPT}
        hidden
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) onFile(f)
        }}
      />
    </>
  )
}

/* ---------- figures ("@Mia") ---------- */

export function useFiguren(open: boolean) {
  const [list, setList] = useState<Figur[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const reload = useCallback(async () => {
    try {
      setList(await api.figuren())
      setError(null)
    } catch (err) {
      setError(errorText(err))
    }
  }, [])
  useEffect(() => {
    if (open) void reload()
  }, [open, reload])
  return { list, error, reload }
}

/** "@" chip: insert a figure into the prompt, or open the figure dialog. */
export function FigurenChip({ onInsert, onEdit }: { onInsert: (name: string) => void; onEdit: () => void }) {
  const { list } = useFiguren(true)
  const items: MenuEntry[] = [
    ...(list ?? []).map((f) => ({
      key: f.id,
      label: `@${f.name}`,
      icon: <UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />,
      hint: f.vorlage_id ? 'mit Foto' : undefined,
      onSelect: () => onInsert(f.name),
    })),
    {
      key: 'edit',
      label: list && list.length ? 'Figuren bearbeiten …' : 'Figur anlegen …',
      icon: <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />,
      separated: !!list?.length,
      onSelect: onEdit,
    },
  ]
  return (
    <MenuButton label="Figur einsetzen" title="Figur einsetzen (@Name): Beschreibung, Foto und fester Seed gehen mit" className="chip chip--icon" items={items} placement="up">
      <AtSign width={15} height={15} strokeWidth={1.75} aria-hidden />
    </MenuButton>
  )
}

type FigurDraft = {
  id: string | null
  name: string
  beschreibung: string
  vorlage_id: string | null
  bild_url: string | null
  /** Fixed seed as typed (digits); empty = Studio rolls one. */
  seed: string
  fester_seed: boolean
}

export function FigurenDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const { list, error, reload } = useFiguren(open)
  const [edit, setEdit] = useState<FigurDraft | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [askDelete, setAskDelete] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const toast = useToast()
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
    if (!open) {
      setEdit(null)
      setFormError(null)
      setAskDelete(null)
    }
  }, [open])

  const save = async () => {
    if (!edit) return
    setBusy(true)
    setFormError(null)
    try {
      const seed = edit.seed.trim() === '' ? undefined : Number(edit.seed)
      if (seed !== undefined && (!Number.isInteger(seed) || seed < 0 || seed > 4294967295)) {
        setFormError('Der Seed ist eine ganze Zahl von 0 bis 4294967295.')
        return
      }
      const data = {
        name: edit.name.trim().replace(/^@/, ''),
        beschreibung: edit.beschreibung.trim(),
        vorlage_id: edit.vorlage_id,
        fester_seed: edit.fester_seed,
        ...(seed !== undefined ? { seed } : {}),
      }
      if (edit.id) await api.updateFigur(edit.id, data)
      else await api.createFigur(data)
      toast(`@${data.name} gespeichert`)
      setEdit(null)
      await reload()
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const photo = async (f: File) => {
    if (!edit) return
    setBusy(true)
    setFormError(null)
    try {
      const v = await api.uploadVorlage(f, f.name, 'foto')
      setEdit((e) => (e ? { ...e, vorlage_id: v.id, bild_url: v.url } : e))
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const remove = async (id: string) => {
    try {
      await api.deleteFigur(id)
      setAskDelete(null)
      await reload()
    } catch (err) {
      toast(errorText(err), 'error')
    }
  }

  return (
    <dialog
      ref={ref}
      className="confirm bt-dialog cs-dialog fig-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        if (edit) setEdit(null)
        else onClose()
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
            Figuren
          </h2>
          <IconButton label="Schließen" onClick={onClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        <div className="bt__body cs-body">
          <div className="cs-sec">
            <p className="cs-intro">
              Schreib <code>@Name</code> in den Prompt: Cloudfree Studio setzt die Beschreibung ein, gibt das Foto als Referenz mit und
              rechnet mit dem festen Seed der Figur, solange du keinen eigenen Seed angibst. Das hält eine Figur ähnlich, aber
              nicht identisch. Ohne Foto bleiben nur Beschreibung und Seed. Höchstens zwei Figuren pro Bild.
            </p>
            {error && <ErrorNote onRetry={reload}>{error}</ErrorNote>}
            {list === null && !error && (
              <p className="cs-loading">
                <Spinner size={14} /> Figuren werden geladen …
              </p>
            )}
            {list && (
              <ul className="cs-list">
                {list.map((f) =>
                  edit?.id === f.id ? (
                    <li key={f.id} className="cs-row cs-row--edit">
                      <FigurForm
                        value={edit}
                        busy={busy}
                        error={formError}
                        onChange={setEdit}
                        onPhoto={() => fileRef.current?.click()}
                        onSave={save}
                        onCancel={() => setEdit(null)}
                      />
                    </li>
                  ) : (
                    <li key={f.id} className="cs-row fig-row">
                      {f.bild_url ? (
                        <img className="fig-row__photo" src={f.bild_url} alt="" />
                      ) : (
                        <span className="fig-row__photo fig-row__photo--none" aria-hidden>
                          <UserRound width={18} height={18} strokeWidth={1.75} />
                        </span>
                      )}
                      <div className="cs-row__main">
                        <div className="cs-row__title">
                          <span className="cs-row__name">@{f.name}</span>
                          {!f.bild_url && <span className="cs-badge">ohne Foto</span>}
                          {f.fester_seed && <span className="cs-badge cs-badge--num">Seed {f.seed}</span>}
                        </div>
                        <p className="cs-row__text">{f.beschreibung || 'Keine Beschreibung.'}</p>
                      </div>
                      {askDelete === f.id ? (
                        <div className="cs-row__confirm" role="group" aria-label={`@${f.name} löschen?`}>
                          <span className="cs-row__ask">Löschen?</span>
                          <button type="button" className="btn btn--ghost btn--xs" autoFocus onClick={() => setAskDelete(null)}>
                            Nein
                          </button>
                          <button type="button" className="btn btn--danger btn--xs" onClick={() => remove(f.id)}>
                            Löschen
                          </button>
                        </div>
                      ) : (
                        <div className="cs-row__actions">
                          <IconButton
                            label={`@${f.name} bearbeiten`}
                            size="sm"
                            onClick={() =>
                              setEdit({
                                id: f.id,
                                name: f.name,
                                beschreibung: f.beschreibung,
                                vorlage_id: f.vorlage_id,
                                bild_url: f.bild_url,
                                seed: f.seed != null ? String(f.seed) : '',
                                fester_seed: f.fester_seed !== false,
                              })
                            }
                          >
                            <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                          </IconButton>
                          <IconButton label={`@${f.name} löschen`} size="sm" onClick={() => setAskDelete(f.id)}>
                            <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                          </IconButton>
                        </div>
                      )}
                    </li>
                  ),
                )}
                {edit && !edit.id ? (
                  <li className="cs-row cs-row--edit">
                    <FigurForm
                      value={edit}
                      busy={busy}
                      error={formError}
                      onChange={setEdit}
                      onPhoto={() => fileRef.current?.click()}
                      onSave={save}
                      onCancel={() => setEdit(null)}
                    />
                  </li>
                ) : null}
              </ul>
            )}
            {list && !edit && (
              <div>
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  onClick={() => setEdit({ id: null, name: '', beschreibung: '', vorlage_id: null, bild_url: null, seed: '', fester_seed: true })}
                >
                  <UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />
                  Neue Figur
                </button>
              </div>
            )}
            <input
              ref={fileRef}
              type="file"
              accept={PHOTO_ACCEPT}
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) void photo(f)
              }}
            />
          </div>
        </div>
      </div>
    </dialog>
  )
}

function FigurForm({
  value,
  busy,
  error,
  onChange,
  onPhoto,
  onSave,
  onCancel,
}: {
  value: FigurDraft
  busy: boolean
  error: string | null
  onChange: (v: FigurDraft) => void
  onPhoto: () => void
  onSave: () => void
  onCancel: () => void
}) {
  const name = value.name.trim()
  const nameOk = /^@?[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9_-]{0,31}$/.test(name)
  const seedId = useId()
  const nameId = useId()
  const nameErrId = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  /** Speichern was pressed: an empty name now says so too. */
  const [tried, setTried] = useState(false)
  // say why, not only a red border: Speichern stays pressable and leads back here
  const nameWhy = nameOk
    ? null
    : !name
      ? tried
        ? 'Gib der Figur einen Namen.'
        : null
      : /\s/.test(name)
        ? 'Ohne Leerzeichen schreiben, z. B. LenaMüller oder Lena_Müller.'
        : !/^@?[A-Za-zÄÖÜäöüß]/.test(name)
          ? 'Der Name muss mit einem Buchstaben beginnen.'
          : 'Erlaubt sind Buchstaben (auch ä, ö, ü, ß), Ziffern, - und _. Akzente wie é gehen nicht.'
  return (
    <form
      className="cs-form"
      onSubmit={(e) => {
        e.preventDefault()
        if (nameOk) onSave()
        else {
          setTried(true)
          nameRef.current?.focus()
        }
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onCancel()
        }
      }}
    >
      <div className="fig-form">
        <button type="button" className="fig-form__photo" onClick={onPhoto} disabled={busy} aria-label={value.bild_url ? 'Anderes Foto wählen' : 'Foto wählen'}>
          {value.bild_url ? <img src={value.bild_url} alt="" /> : <ImageUp width={20} height={20} strokeWidth={1.75} aria-hidden />}
          <span className="fig-form__photo-label">{value.bild_url ? 'Foto ändern' : 'Foto'}</span>
        </button>
        <div className="fig-form__fields">
          <div className="cs-field">
            <label className="field__label" htmlFor={nameId}>
              Name (ein Wort: Buchstaben, Ziffern, - oder _)
            </label>
            <input
              id={nameId}
              ref={nameRef}
              className={cx('input', nameWhy && 'is-invalid')}
              value={value.name}
              maxLength={33}
              autoFocus
              spellCheck={false}
              autoComplete="off"
              placeholder="Mia"
              aria-required
              aria-invalid={!!nameWhy || undefined}
              aria-describedby={nameWhy ? nameErrId : undefined}
              onChange={(e) => onChange({ ...value, name: e.target.value })}
            />
            {nameWhy && (
              <p className="cs-field__hint">
                <span className="cs-field__error" id={nameErrId}>
                  {nameWhy}
                </span>
              </p>
            )}
          </div>
          <label className="cs-field">
            <span className="field__label">Beschreibung (englisch, kommt in den Prompt)</span>
            <textarea
              className="input cs-textarea fig-form__desc"
              lang="en"
              spellCheck={false}
              autoCorrect="off"
              autoCapitalize="off"
              value={value.beschreibung}
              maxLength={600}
              rows={3}
              placeholder="a woman in her thirties with red curly hair, green eyes, freckles"
              onChange={(e) => onChange({ ...value, beschreibung: e.target.value })}
            />
          </label>
          <div className="fig-seed">
            <label className="fig-seed__check">
              <input
                type="checkbox"
                checked={value.fester_seed}
                onChange={(e) => onChange({ ...value, fester_seed: e.target.checked })}
              />
              <span>Gleicher Seed für jedes Bild</span>
            </label>
            <span className="fig-seed__field">
              <label className="sr-only" htmlFor={seedId}>
                Seed der Figur
              </label>
              <input
                id={seedId}
                className="input fig-seed__input"
                inputMode="numeric"
                value={value.seed}
                placeholder="wird gewürfelt"
                disabled={!value.fester_seed}
                onChange={(e) => onChange({ ...value, seed: e.target.value.replace(/[^\d]/g, '').slice(0, 10) })}
              />
              <IconButton
                label="Neuen Seed würfeln"
                size="sm"
                disabled={!value.fester_seed}
                onClick={() => onChange({ ...value, seed: String(randomSeed()) })}
              >
                <Dices width={15} height={15} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </span>
          </div>
        </div>
      </div>
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="cs-form__actions">
        <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>
          Abbrechen
        </button>
        <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>
          {busy && <Spinner size={13} />}
          Speichern
        </button>
      </div>
    </form>
  )
}

/** "2/4" for an image of a variant group. */
export function variantLabel(img: Pick<StudioImage, 'group_index' | 'group_size'>): string | null {
  return img.group_index && img.group_size ? `${integer(img.group_index)}/${integer(img.group_size)}` : null
}
