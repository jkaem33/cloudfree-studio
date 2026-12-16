import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Brain, ChevronDown, Pencil, Plus, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { Note, Persona, SamplerProfile, SystemPrompt } from '../api/types'
import { PROFILE_LABELS } from '../state/chats'
import { errorText } from '../state/studio'
import { integer } from '../lib/format'
import { ErrorNote, IconButton, Segmented, Spinner, cx } from './ui'

export type SettingsTab = 'personas' | 'notizen' | 'grundanweisung'

const TABS: { value: SettingsTab; label: string }[] = [
  { value: 'personas', label: 'Personas' },
  { value: 'notizen', label: 'Notizen' },
  { value: 'grundanweisung', label: 'Grundanweisung' },
]

/**
 * "Personas und Notizen": what Qwen gets before every answer. Personas (own instruction,
 * Denken default, answer style), notes about the owner ("Merk dir das", only confirmed ones)
 * and the base instruction in daten/grundanweisung.md.
 */
export function ChatSettings({
  open,
  tab,
  onTab,
  onClose,
  onPersonasChanged,
}: {
  open: boolean
  tab: SettingsTab
  onTab: (t: SettingsTab) => void
  onClose: () => void
  /** Personas were created, changed or deleted: the composer reloads its list. */
  onPersonasChanged: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const discardId = useId()
  const [dirty, setDirty] = useState<Record<SettingsTab, boolean>>(CLEAN)
  const [askDiscard, setAskDiscard] = useState(false)
  const anyDirty = dirty.personas || dirty.notizen || dirty.grundanweisung

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
    if (!open) {
      setDirty(CLEAN)
      setAskDiscard(false)
    }
  }, [open])

  const markDirty = useCallback(
    (t: SettingsTab, value: boolean) => setDirty((d) => (d[t] === value ? d : { ...d, [t]: value })),
    [],
  )
  const onPersonasDirty = useCallback((v: boolean) => markDirty('personas', v), [markDirty])
  const onNotesDirty = useCallback((v: boolean) => markDirty('notizen', v), [markDirty])
  const onSystemDirty = useCallback((v: boolean) => markDirty('grundanweisung', v), [markDirty])

  // Schließen (X, Klick daneben, Esc): Ungespeichertes nie stillschweigend verwerfen
  const requestClose = () => {
    if (anyDirty) setAskDiscard(true)
    else onClose()
  }

  return (
    <dialog
      ref={ref}
      className="confirm bt-dialog cs-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        if (askDiscard) setAskDiscard(false)
        else requestClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) requestClose()
      }}
    >
      <div className="bt">
        <header className="bt__head">
          <h2 id={titleId} className="confirm__title">
            Personas und Notizen
          </h2>
          <IconButton label="Schließen" onClick={requestClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        {askDiscard && (
          <div className="cs-discard" role="group" aria-labelledby={discardId}>
            <p id={discardId} className="cs-discard__text">
              Du hast Änderungen, die noch nicht gespeichert sind. Verwerfen?
            </p>
            <button type="button" className="btn btn--ghost btn--sm" autoFocus onClick={() => setAskDiscard(false)}>
              Weiter bearbeiten
            </button>
            <button
              type="button"
              className="btn btn--danger btn--sm"
              onClick={() => {
                setAskDiscard(false)
                onClose()
              }}
            >
              Verwerfen
            </button>
          </div>
        )}
        <div className="cs-tabs">
          <Segmented options={TABS} value={tab} onChange={onTab} label="Bereich" name="chat-settings" size="sm" />
        </div>
        <div className="bt__body cs-body">
          {/* alle drei bleiben geladen: Wechseln der Bereiche verliert keinen Entwurf */}
          {open && (
            <>
              <div hidden={tab !== 'personas'}>
                <PersonasPanel onChanged={onPersonasChanged} onDirty={onPersonasDirty} />
              </div>
              <div hidden={tab !== 'notizen'}>
                <NotesPanel onDirty={onNotesDirty} />
              </div>
              <div hidden={tab !== 'grundanweisung'}>
                <SystemPanel onDirty={onSystemDirty} />
              </div>
            </>
          )}
        </div>
      </div>
    </dialog>
  )
}

const CLEAN: Record<SettingsTab, boolean> = { personas: false, notizen: false, grundanweisung: false }

/** Nach dem nächsten Rendern einen Knopf in `root` fokussieren (Fokus nie auf <body> fallen lassen). */
function useFocusAfterRender() {
  const root = useRef<HTMLElement>(null)
  const pending = useRef<string | null>(null)
  useEffect(() => {
    const sel = pending.current
    if (!sel || !root.current) return
    const el = root.current.querySelector<HTMLElement>(sel)
    if (el) {
      pending.current = null
      el.focus()
    }
  })
  return { root, focusNext: (sel: string) => (pending.current = sel) }
}

/* ---------- Personas ---------- */

interface PersonaDraft {
  id: string | null
  name: string
  prompt: string
  thinking: boolean
  profile: SamplerProfile | null
}

const EMPTY_DRAFT: PersonaDraft = { id: null, name: '', prompt: '', thinking: false, profile: null }

function PersonasPanel({ onChanged, onDirty }: { onChanged: () => void; onDirty: (dirty: boolean) => void }) {
  const [list, setList] = useState<Persona[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState<PersonaDraft | null>(null)
  const [origin, setOrigin] = useState<PersonaDraft | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const { root, focusNext } = useFocusAfterRender()

  const dirty = !!draft && JSON.stringify(draft) !== JSON.stringify(origin)
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  const load = async () => {
    setError(null)
    try {
      setList(await api.personas())
    } catch (err) {
      setError(errorText(err))
    }
  }
  useEffect(() => {
    void load()
  }, [])

  const openDraft = (d: PersonaDraft) => {
    setFormError(null)
    setDraft(d)
    setOrigin(d)
  }
  const closeDraft = (focusId: string | null) => {
    setDraft(null)
    setOrigin(null)
    focusNext(focusId ? `[data-pid="${focusId}"] [data-act="edit"]` : '[data-act="add-persona"]')
  }

  const save = async () => {
    if (!draft) return
    setBusy(true)
    setFormError(null)
    const payload = { name: draft.name, prompt: draft.prompt, thinking: draft.thinking, profile: draft.profile }
    try {
      const saved = draft.id ? await api.updatePersona(draft.id, payload) : await api.createPersona(payload)
      await load()
      closeDraft(saved?.id ?? draft.id)
      onChanged()
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const remove = async (id: string) => {
    setBusy(true)
    const idx = list?.findIndex((p) => p.id === id) ?? -1
    const next = list ? (list[idx + 1] ?? list[idx - 1]) : undefined
    try {
      await api.deletePersona(id)
      setConfirmDelete(null)
      focusNext(next ? `[data-pid="${next.id}"] [data-act="edit"]` : '[data-act="add-persona"]')
      await load()
      onChanged()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="cs-sec" aria-label="Personas" ref={root}>
      <p className="cs-intro">
        Eine Persona gibt Qwen eine Rolle mit eigener Anweisung und eigener Denk-Voreinstellung. Du wählst sie unten im Chat; ohne Persona gilt „Standard“.
      </p>
      {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}
      {!list && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> Wird geladen …
        </p>
      )}
      {list && (
        <ul className="cs-list">
          {list.map((p) =>
            draft?.id === p.id ? (
              <li key={p.id} className="cs-row cs-row--edit" data-pid={p.id}>
                <PersonaForm draft={draft} setDraft={setDraft} busy={busy} error={formError} onSave={save} onCancel={() => closeDraft(p.id)} />
              </li>
            ) : (
              <li key={p.id} className="cs-row" data-pid={p.id}>
                <div className="cs-row__main">
                  <div className="cs-row__title">
                    <span className="cs-row__name">{p.name}</span>
                    {p.thinking && (
                      <span className="cs-badge">
                        <Brain width={12} height={12} aria-hidden /> Denken
                      </span>
                    )}
                    {p.profile && <span className="cs-badge">{PROFILE_LABELS[p.profile]}</span>}
                  </div>
                  <p className="cs-row__text">{p.prompt || 'Keine eigene Anweisung.'}</p>
                </div>
                {confirmDelete === p.id ? (
                  <DeleteConfirm
                    label={`„${p.name}“ löschen?`}
                    busy={busy}
                    onNo={() => {
                      setConfirmDelete(null)
                      focusNext(`[data-pid="${p.id}"] [data-act="delete"]`)
                    }}
                    onYes={() => remove(p.id)}
                  />
                ) : (
                  <div className="cs-row__actions">
                    <IconButton
                      label={`„${p.name}“ bearbeiten`}
                      size="sm"
                      data-act="edit"
                      onClick={() => openDraft({ id: p.id, name: p.name, prompt: p.prompt, thinking: p.thinking, profile: p.profile })}
                    >
                      <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                    <IconButton label={`„${p.name}“ löschen`} size="sm" data-act="delete" onClick={() => setConfirmDelete(p.id)}>
                      <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                  </div>
                )}
              </li>
            ),
          )}
          {draft && !draft.id && (
            <li className="cs-row cs-row--edit">
              <PersonaForm draft={draft} setDraft={setDraft} busy={busy} error={formError} onSave={save} onCancel={() => closeDraft(null)} />
            </li>
          )}
        </ul>
      )}
      {list && !draft && (
        <button type="button" className="btn btn--secondary btn--sm cs-add" data-act="add-persona" onClick={() => openDraft({ ...EMPTY_DRAFT })}>
          <Plus width={15} height={15} aria-hidden />
          Neue Persona
        </button>
      )}
    </section>
  )
}

/** Inline-Rückfrage vor dem Löschen; „Nein“ bekommt den Fokus. */
function DeleteConfirm({ label, busy, onNo, onYes }: { label: string; busy: boolean; onNo: () => void; onYes: () => void }) {
  return (
    <div
      className="cs-row__confirm"
      role="group"
      aria-label={label}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onNo()
        }
      }}
    >
      <span className="cs-row__ask">Löschen?</span>
      <button type="button" className="btn btn--ghost btn--xs" autoFocus onClick={onNo}>
        Nein
      </button>
      <button type="button" className="btn btn--danger btn--xs" onClick={onYes} disabled={busy}>
        Löschen
      </button>
    </div>
  )
}

function PersonaForm({
  draft,
  setDraft,
  busy,
  error,
  onSave,
  onCancel,
}: {
  draft: PersonaDraft
  setDraft: (d: PersonaDraft) => void
  busy: boolean
  error: string | null
  onSave: () => void
  onCancel: () => void
}) {
  const id = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  // Speichern stays clickable: an empty name is explained at the field instead of a grey button
  const [nameMissing, setNameMissing] = useState(false)
  useEffect(() => {
    nameRef.current?.focus()
  }, [])
  return (
    <form
      className="cs-form"
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        if (!draft.name.trim()) {
          setNameMissing(true)
          nameRef.current?.focus()
          return
        }
        onSave()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          // preventDefault verhindert das „cancel“ des Dialogs (sonst schlösse Esc alles)
          e.preventDefault()
          e.stopPropagation()
          onCancel()
        }
      }}
    >
      <div className="cs-field">
        <label className="field__label" htmlFor={`${id}-name`}>
          Name
        </label>
        <input
          id={`${id}-name`}
          ref={nameRef}
          className={cx('input', nameMissing && 'is-invalid')}
          value={draft.name}
          maxLength={40}
          aria-required
          aria-invalid={nameMissing || undefined}
          aria-describedby={nameMissing ? `${id}-name-err ${id}-name-count` : `${id}-name-count`}
          placeholder="z. B. Reiseplanung"
          onChange={(e) => {
            setDraft({ ...draft, name: e.target.value })
            if (e.target.value.trim()) setNameMissing(false)
          }}
        />
        <p className="cs-field__hint">
          {nameMissing && (
            <span className="cs-field__error" id={`${id}-name-err`}>
              Gib der Persona einen Namen.
            </span>
          )}
          <span className="cs-field__count" id={`${id}-name-count`}>
            {draft.name.length} / 40 Zeichen
          </span>
        </p>
      </div>
      <div className="cs-field">
        <label className="field__label" htmlFor={`${id}-prompt`}>
          Anweisung an Qwen
        </label>
        <textarea
          id={`${id}-prompt`}
          className="input cs-textarea"
          value={draft.prompt}
          maxLength={4000}
          rows={5}
          aria-describedby={`${id}-prompt-count`}
          placeholder="Was soll Qwen in dieser Rolle tun, worauf achten, wie antworten?"
          onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
        />
        <p className="cs-field__hint">
          <span className="cs-field__count" id={`${id}-prompt-count`}>
            {integer(draft.prompt.length)} / 4.000 Zeichen
          </span>
        </p>
      </div>
      <div className="cs-form__row">
        <label className="bt-check">
          <input type="checkbox" checked={draft.thinking} onChange={(e) => setDraft({ ...draft, thinking: e.target.checked })} />
          Denken standardmäßig an
        </label>
        <label className="cs-inline" htmlFor={`${id}-profile`}>
          <span>Antwortstil</span>
          <span className="cs-select-wrap">
            <select
              id={`${id}-profile`}
              className="input cs-select"
              value={draft.profile ?? ''}
              onChange={(e) => setDraft({ ...draft, profile: (e.target.value || null) as SamplerProfile | null })}
            >
              <option value="">Wie im Chat gewählt</option>
              <option value="praezise">Präzise</option>
              <option value="normal">Normal</option>
              <option value="kreativ">Kreativ</option>
            </select>
            <ChevronDown className="cs-select-wrap__chev" width={16} height={16} strokeWidth={1.75} aria-hidden />
          </span>
        </label>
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

/* ---------- Notizen ---------- */

function NotesPanel({ onDirty }: { onDirty: (dirty: boolean) => void }) {
  const [list, setList] = useState<Note[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [editing, setEditing] = useState<{ id: string; text: string; origin: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const { root, focusNext } = useFocusAfterRender()

  const dirty = !!text.trim() || (!!editing && editing.text !== editing.origin)
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  const load = async () => {
    setError(null)
    try {
      setList(await api.notes())
    } catch (err) {
      setError(errorText(err))
    }
  }
  useEffect(() => {
    void load()
  }, [])

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    setFormError(null)
    try {
      await fn()
      await load()
      return true
    } catch (err) {
      setFormError(errorText(err))
      return false
    } finally {
      setBusy(false)
    }
  }

  const stopEditing = (id: string) => {
    setEditing(null)
    focusNext(`[data-nid="${id}"] [data-act="edit"]`)
  }

  const remove = async (id: string) => {
    const idx = list?.findIndex((n) => n.id === id) ?? -1
    const next = list ? (list[idx + 1] ?? list[idx - 1]) : undefined
    if (await run(() => api.deleteNote(id))) {
      setConfirmDelete(null)
      focusNext(next ? `[data-nid="${next.id}"] [data-act="edit"]` : '[data-act="add-note"]')
    }
  }

  return (
    <section className="cs-sec" aria-label="Notizen" ref={root}>
      <p className="cs-intro">
        Notizen über dich gehen mit jeder Antwort an Qwen. Cloudfree Studio speichert nur, was du hier einträgst oder unter einer Antwort mit „Merken“ bestätigst.
      </p>
      {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}
      {!list && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> Wird geladen …
        </p>
      )}
      {list && list.length === 0 && <p className="cs-empty">Noch keine Notizen.</p>}
      {list && list.length > 0 && (
        <ul className="cs-list">
          {list.map((n) => (
            <li key={n.id} className="cs-row cs-row--note" data-nid={n.id}>
              {editing?.id === n.id ? (
                <form
                  className="cs-note-edit"
                  onSubmit={async (e) => {
                    e.preventDefault()
                    if (await run(() => api.updateNote(n.id, editing.text))) stopEditing(n.id)
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      // preventDefault: sonst schließt das „cancel“ des Dialogs alles
                      e.preventDefault()
                      e.stopPropagation()
                      stopEditing(n.id)
                    }
                  }}
                >
                  <input
                    className="input"
                    aria-label="Notiz"
                    value={editing.text}
                    maxLength={500}
                    autoFocus
                    onChange={(e) => setEditing({ ...editing, text: e.target.value })}
                  />
                  <button type="button" className="btn btn--ghost btn--sm" onClick={() => stopEditing(n.id)}>
                    Abbrechen
                  </button>
                  <button type="submit" className="btn btn--primary btn--sm" disabled={busy || !editing.text.trim()}>
                    Speichern
                  </button>
                </form>
              ) : (
                <>
                  <p className="cs-row__note">{n.text}</p>
                  {confirmDelete === n.id ? (
                    <DeleteConfirm
                      label="Notiz löschen?"
                      busy={busy}
                      onNo={() => {
                        setConfirmDelete(null)
                        focusNext(`[data-nid="${n.id}"] [data-act="delete"]`)
                      }}
                      onYes={() => void remove(n.id)}
                    />
                  ) : (
                    <div className="cs-row__actions">
                      <IconButton
                        label="Notiz bearbeiten"
                        size="sm"
                        data-act="edit"
                        onClick={() => setEditing({ id: n.id, text: n.text, origin: n.text })}
                      >
                        <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                      </IconButton>
                      <IconButton label="Notiz löschen" size="sm" data-act="delete" onClick={() => setConfirmDelete(n.id)} disabled={busy}>
                        <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                      </IconButton>
                    </div>
                  )}
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {formError && <ErrorNote>{formError}</ErrorNote>}
      {list && (
        <form
          className="cs-note-add"
          onSubmit={async (e) => {
            e.preventDefault()
            if (await run(() => api.addNote(text))) setText('')
          }}
        >
          <input
            className="input"
            aria-label="Neue Notiz"
            data-act="add-note"
            placeholder="z. B. Ich wohne in Hamburg und fahre Rad"
            value={text}
            maxLength={500}
            onChange={(e) => setText(e.target.value)}
          />
          <button type="submit" className="btn btn--secondary btn--sm" disabled={busy || !text.trim()}>
            <Plus width={15} height={15} aria-hidden />
            Hinzufügen
          </button>
        </form>
      )}
    </section>
  )
}

/* ---------- Grundanweisung ---------- */

function SystemPanel({ onDirty }: { onDirty: (dirty: boolean) => void }) {
  const [data, setData] = useState<SystemPrompt | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)

  const load = async () => {
    setError(null)
    try {
      const d = await api.systemPrompt()
      setData(d)
      setText(d.text)
    } catch (err) {
      setError(errorText(err))
    }
  }
  useEffect(() => {
    void load()
  }, [])

  const save = async (value: string) => {
    setBusy(true)
    setError(null)
    setSaved(false)
    try {
      const d = await api.saveSystemPrompt(value)
      setData(d)
      setText(d.text)
      setSaved(true)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const dirty = !!data && text !== data.text
  useEffect(() => onDirty(dirty), [dirty, onDirty])
  const showsDefault = !!data && text === data.default_text
  const status = saved
    ? 'Gespeichert. Gilt ab der nächsten Antwort.'
    : dirty && showsDefault
      ? 'Standardfassung eingesetzt. Mit „Speichern“ übernehmen.'
      : data?.is_default && !dirty
        ? 'Standardfassung'
        : ''
  return (
    <section className="cs-sec" aria-label="Grundanweisung">
      <p className="cs-intro">
        Die Grundanweisung steht vor jedem Chat. {'{wochentag}'}, {'{datum}'} und {'{uhrzeit}'} füllt Cloudfree Studio mit der Zeit des Macs. Sie liegt in{' '}
        <code>{data?.file ?? 'daten/grundanweisung.md'}</code> und lässt sich auch dort ändern.
      </p>
      {error && <ErrorNote onRetry={data ? undefined : load}>{error}</ErrorNote>}
      {!data && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> Wird geladen …
        </p>
      )}
      {data && (
        <form
          className="cs-form cs-form--system"
          onSubmit={(e) => {
            e.preventDefault()
            void save(text)
          }}
        >
          <label className="cs-field">
            <span className="sr-only">Grundanweisung</span>
            <textarea
              className="input cs-textarea cs-textarea--tall"
              value={text}
              maxLength={data.max_length}
              rows={12}
              onChange={(e) => {
                setText(e.target.value)
                setSaved(false)
              }}
            />
          </label>
          <div className="cs-form__actions">
            <span className={cx('cs-status', saved && 'is-saved')} role="status">
              {status}
            </span>
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              disabled={busy || showsDefault}
              onClick={() => {
                // nur ins Feld laden; erst „Speichern“ ersetzt die eigene Fassung
                setText(data.default_text)
                setSaved(false)
              }}
              title="Setzt die Fassung von Cloudfree Studio ins Feld. Gespeichert wird erst mit „Speichern“."
            >
              Standard einsetzen
            </button>
            <button type="submit" className="btn btn--primary btn--sm" disabled={busy || !dirty}>
              {busy && <Spinner size={13} />}
              Speichern
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
