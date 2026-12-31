import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Brain, ChevronDown, Pencil, Plus, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { Note, Persona, SamplerProfile, Skill, SystemPrompt } from '../api/types'
import { useUnsaved } from '../lib/unsaved'
import { errorText } from '../state/studio'
import { formatList, t as translate, useLang, useT, type MessageKey } from '../i18n'
import { DeleteConfirm, useFocusAfterRender } from './settingsParts'
import { SkillsPanel } from './Skills'
import { MannersPanel } from './Manners'
import { NoteSelect, projektIdOf, useNotePlaces } from './Notes'
import { KnownNotes, NoteDay, NoteTag } from './NoteKnown'
import { knownNotes, sourcesApi, type NoteChoice } from '../api/sources'
import { ErrorNote, IconButton, Segmented, Spinner, cx, useToastHost } from './ui'

export type SettingsTab = 'personas' | 'notizen' | 'skills' | 'manners' | 'grundanweisung'

const PROFILE_KEYS: Record<SamplerProfile, MessageKey> = {
  praezise: 'chat.profile.praezise',
  normal: 'chat.profile.normal',
  kreativ: 'chat.profile.kreativ',
}

/** Label of an answer style (sampler profile) in the UI language; the ids stay German. */
export function profileLabel(p: SamplerProfile): string {
  return translate(PROFILE_KEYS[p])
}

const NAME_MAX = 40
const PROMPT_MAX = 4000

/**
 * "Personas and notes": what Qwen gets before every answer. Personas (own instruction,
 * thinking default, answer style), notes about the owner ("Remember", only confirmed ones)
 * skills (instructions the model fetches by itself) and the base instruction (data/system-prompt.md, in older installs daten/grundanweisung.md).
 */
export function ChatSettings({
  open,
  tab,
  onTab,
  onClose,
  onPersonasChanged,
  onSkillsChanged,
  onUseSkill,
}: {
  open: boolean
  tab: SettingsTab
  onTab: (t: SettingsTab) => void
  onClose: () => void
  /** Personas were created, changed or deleted: the composer reloads its list. */
  onPersonasChanged: () => void
  onSkillsChanged?: () => void
  /** The next message goes with this skill. */
  onUseSkill?: (skill: Skill) => void
}) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  useToastHost(ref, open)
  const titleId = useId()
  const discardId = useId()
  const [dirty, setDirty] = useState<Record<SettingsTab, boolean>>(CLEAN)
  const [askDiscard, setAskDiscard] = useState(false)
  const anyDirty = dirty.personas || dirty.notizen || dirty.skills || dirty.manners || dirty.grundanweisung
  useUnsaved(open && anyDirty)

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
  const onSkillsDirty = useCallback((v: boolean) => markDirty('skills', v), [markDirty])
  const onMannersDirty = useCallback((v: boolean) => markDirty('manners', v), [markDirty])
  const onSystemDirty = useCallback((v: boolean) => markDirty('grundanweisung', v), [markDirty])

  // closing (X, a click outside, Esc): never silently drop unsaved changes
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
            {t('chat.settings.title')}
          </h2>
          <IconButton label={t('common.action.close')} onClick={requestClose} size="sm">
            <X width={16} height={16} aria-hidden />
          </IconButton>
        </header>
        {askDiscard && (
          <div className="cs-discard" role="group" aria-labelledby={discardId}>
            <p id={discardId} className="cs-discard__text">
              {t('chat.settings.unsaved')}
            </p>
            <button type="button" className="btn btn--ghost btn--sm" autoFocus onClick={() => setAskDiscard(false)}>
              {t('chat.settings.keepEditing')}
            </button>
            <button
              type="button"
              className="btn btn--danger btn--sm"
              onClick={() => {
                setAskDiscard(false)
                onClose()
              }}
            >
              {t('chat.settings.discard')}
            </button>
          </div>
        )}
        <div className="cs-tabs">
          <Segmented
            options={[
              { value: 'personas', label: t('chat.settings.tabPersonas') },
              { value: 'notizen', label: t('chat.settings.tabNotes') },
              { value: 'skills', label: t('chatTools.skills.tab') },
              { value: 'manners', label: t('chatView.manners.tab') },
              { value: 'grundanweisung', label: t('chat.settings.tabBase') },
            ]}
            value={tab}
            onChange={onTab}
            label={t('chat.settings.tabs')}
            name="chat-settings"
            size="sm"
          />
        </div>
        <div className="bt__body cs-body">
          {/* all of them stay mounted: switching sections never loses a draft */}
          {open && (
            <>
              <div hidden={tab !== 'personas'}>
                <PersonasPanel onChanged={onPersonasChanged} onDirty={onPersonasDirty} />
              </div>
              <div hidden={tab !== 'notizen'}>
                <NotesPanel onDirty={onNotesDirty} />
              </div>
              <div hidden={tab !== 'skills'}>
                <SkillsPanel onChanged={onSkillsChanged} onDirty={onSkillsDirty} onUse={onUseSkill && ((skill) => { onUseSkill(skill); requestClose() })} />
              </div>
              <div hidden={tab !== 'manners'}>
                <MannersPanel onDirty={onMannersDirty} />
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

const CLEAN: Record<SettingsTab, boolean> = { personas: false, notizen: false, skills: false, manners: false, grundanweisung: false }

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
  const t = useT()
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
    <section className="cs-sec" aria-label={t('chat.settings.tabPersonas')} ref={root}>
      <p className="cs-intro">{t('chat.personas.intro')}</p>
      {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}
      {!list && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> {t('common.state.loading')}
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
                        <Brain width={12} height={12} aria-hidden /> {t('chat.personas.thinking')}
                      </span>
                    )}
                    {p.profile && <span className="cs-badge">{profileLabel(p.profile)}</span>}
                  </div>
                  <p className="cs-row__text">{p.prompt || t('chat.personas.noPrompt')}</p>
                </div>
                {confirmDelete === p.id ? (
                  <DeleteConfirm
                    label={t('chat.personas.deleteAsk', { name: p.name })}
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
                      label={t('chat.personas.edit', { name: p.name })}
                      size="sm"
                      data-act="edit"
                      onClick={() => openDraft({ id: p.id, name: p.name, prompt: p.prompt, thinking: p.thinking, profile: p.profile })}
                    >
                      <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                    <IconButton label={t('chat.personas.delete', { name: p.name })} size="sm" data-act="delete" onClick={() => setConfirmDelete(p.id)}>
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
          {t('chat.personas.add')}
        </button>
      )}
    </section>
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
  const t = useT()
  const id = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  // Save stays clickable: an empty name is explained at the field instead of a grey button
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
          // preventDefault stops the dialog's "cancel" (Esc would otherwise close everything)
          e.preventDefault()
          e.stopPropagation()
          onCancel()
        }
      }}
    >
      <div className="cs-field">
        <label className="field__label" htmlFor={`${id}-name`}>
          {t('chat.personas.name')}
        </label>
        <input
          id={`${id}-name`}
          ref={nameRef}
          className={cx('input', nameMissing && 'is-invalid')}
          value={draft.name}
          maxLength={NAME_MAX}
          aria-required
          aria-invalid={nameMissing || undefined}
          aria-describedby={nameMissing ? `${id}-name-err ${id}-name-count` : `${id}-name-count`}
          placeholder={t('chat.personas.namePlaceholder')}
          onChange={(e) => {
            setDraft({ ...draft, name: e.target.value })
            if (e.target.value.trim()) setNameMissing(false)
          }}
        />
        <p className="cs-field__hint">
          {nameMissing && (
            <span className="cs-field__error" id={`${id}-name-err`}>
              {t('chat.personas.nameMissing')}
            </span>
          )}
          <span className="cs-field__count" id={`${id}-name-count`}>
            {t('chat.settings.count', { n: draft.name.length, max: NAME_MAX })}
          </span>
        </p>
      </div>
      <div className="cs-field">
        <label className="field__label" htmlFor={`${id}-prompt`}>
          {t('chat.personas.prompt')}
        </label>
        <textarea
          id={`${id}-prompt`}
          className="input cs-textarea"
          value={draft.prompt}
          maxLength={PROMPT_MAX}
          rows={5}
          aria-describedby={`${id}-prompt-count`}
          placeholder={t('chat.personas.promptPlaceholder')}
          onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
        />
        <p className="cs-field__hint">
          <span className="cs-field__count" id={`${id}-prompt-count`}>
            {t('chat.settings.count', { n: draft.prompt.length, max: PROMPT_MAX })}
          </span>
        </p>
      </div>
      <div className="cs-form__row">
        <label className="bt-check">
          <input type="checkbox" checked={draft.thinking} onChange={(e) => setDraft({ ...draft, thinking: e.target.checked })} />
          {t('chat.personas.thinkingDefault')}
        </label>
        <label className="cs-inline" htmlFor={`${id}-profile`}>
          <span>{t('chat.personas.style')}</span>
          <span className="cs-select-wrap">
            <select
              id={`${id}-profile`}
              className="input cs-select"
              value={draft.profile ?? ''}
              onChange={(e) => setDraft({ ...draft, profile: (e.target.value || null) as SamplerProfile | null })}
            >
              <option value="">{t('chat.personas.styleFromChat')}</option>
              <option value="praezise">{profileLabel('praezise')}</option>
              <option value="normal">{profileLabel('normal')}</option>
              <option value="kreativ">{profileLabel('kreativ')}</option>
            </select>
            <ChevronDown className="cs-select-wrap__chev" width={16} height={16} strokeWidth={1.75} aria-hidden />
          </span>
        </label>
      </div>
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="cs-form__actions">
        <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>
          {t('common.action.cancel')}
        </button>
        <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>
          {busy && <Spinner size={13} />}
          {t('common.action.save')}
        </button>
      </div>
    </form>
  )
}

/* ---------- Notes ---------- */

function NotesPanel({ onDirty }: { onDirty: (dirty: boolean) => void }) {
  const t = useT()
  const [list, setList] = useState<Note[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [editing, setEditing] = useState<{ id: string; text: string; origin: string; place: string; from: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [known, setKnown] = useState<Note[] | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const { root, focusNext } = useFocusAfterRender()
  const { projekte, filter, setFilter, nameOf, placeOf, shown } = useNotePlaces(list)
  /** Where a new note counts; null: as the filter says. */
  const [chosenPlace, setChosenPlace] = useState<string | null>(null)
  const place = chosenPlace ?? (filter || 'general')

  const dirty = !!text.trim() || (!!editing && (editing.text !== editing.origin || editing.place !== editing.from))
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

  const add = async (choice: NoteChoice) => {
    let asks: Note[] | null = null
    const saved = await run(async () => {
      try {
        await sourcesApi.addNote(text, projektIdOf(place), choice)
      } catch (err) {
        asks = knownNotes(err)
        if (!asks) throw err
      }
    })
    setKnown(asks)
    if (!saved || asks) return
    setText('')
    setChosenPlace(null)
    if (filter && filter !== place) setFilter('') // the new note must not be hidden
    focusNext('[data-act="add-note"]')
  }

  const stopEditing = (id: string) => {
    setEditing(null)
    focusNext(`[data-nid="${id}"] [data-act="edit"]`)
  }

  const remove = async (id: string) => {
    const idx = shown?.findIndex((n) => n.id === id) ?? -1
    const next = shown ? (shown[idx + 1] ?? shown[idx - 1]) : undefined
    if (await run(() => api.deleteNote(id))) {
      setConfirmDelete(null)
      focusNext(next ? `[data-nid="${next.id}"] [data-act="edit"]` : '[data-act="add-note"]')
    }
  }

  return (
    <section className="cs-sec" aria-label={t('chat.settings.tabNotes')} ref={root}>
      <p className="cs-intro">{t('chat.notes.intro')}</p>
      {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}
      {!list && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> {t('common.state.loading')}
        </p>
      )}
      {list && list.length === 0 && <p className="cs-empty">{t('chat.notes.empty')}</p>}
      {!!list?.length && projekte.length > 0 && (
        <p className="note-filter">
          <NoteSelect value={filter} onChange={setFilter} projekte={projekte} label={t('sources.notes.filter')} all />
        </p>
      )}
      {!!list?.length && shown?.length === 0 && <p className="cs-empty">{t('sources.notes.none')}</p>}
      {shown && shown.length > 0 && (
        <ul className="cs-list">
          {shown.map((n) => (
            <li key={n.id} className="cs-row cs-row--note" data-nid={n.id}>
              {editing?.id === n.id ? (
                <form
                  className="cs-note-edit"
                  onSubmit={async (e) => {
                    e.preventDefault()
                    if (await run(() => sourcesApi.updateNote(n.id, editing.text, projektIdOf(editing.place)))) stopEditing(n.id)
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      // preventDefault: otherwise the dialog's "cancel" closes everything
                      e.preventDefault()
                      e.stopPropagation()
                      stopEditing(n.id)
                    }
                  }}
                >
                  <input
                    className="input"
                    aria-label={t('chat.notes.field')}
                    value={editing.text}
                    maxLength={500}
                    autoFocus
                    onChange={(e) => setEditing({ ...editing, text: e.target.value })}
                  />
                  {projekte.length > 0 && (
                    <NoteSelect value={editing.place} onChange={(place) => setEditing({ ...editing, place })} projekte={projekte} label={t('sources.notes.place')} />
                  )}
                  <span className="cs-note-edit__go">
                    <button type="button" className="btn btn--ghost btn--sm" onClick={() => stopEditing(n.id)}>
                      {t('common.action.cancel')}
                    </button>
                    <button type="submit" className="btn btn--primary btn--sm" disabled={busy || !editing.text.trim()}>
                      {t('common.action.save')}
                    </button>
                  </span>
                </form>
              ) : (
                <>
                  <div className="cs-row__note">
                    <p>{n.text}{nameOf(n) && <NoteTag name={nameOf(n)!} />}</p>
                    <p className="note-meta">
                      <NoteDay note={n} />
                      {!!n.before?.length && (
                        <>
                          <span>{t('sources.notes.before', { texts: formatList(n.before.map((b) => t('sources.notes.quoted', { text: b.text }))) })}</span>
                          <button
                            type="button"
                            className="link-btn"
                            data-act="restore"
                            disabled={busy}
                            onClick={() => void run(() => sourcesApi.restoreNote(n.id)).then((ok) => { if (ok) focusNext(`[data-nid="${n.id}"] [data-act="restore"]`) })}
                          >
                            {t('sources.notes.bringBack')}
                          </button>
                        </>
                      )}
                    </p>
                  </div>
                  {confirmDelete === n.id ? (
                    <DeleteConfirm
                      label={t('chat.notes.deleteAsk')}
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
                        label={t('chat.notes.edit')}
                        size="sm"
                        data-act="edit"
                        onClick={() => setEditing({ id: n.id, text: n.text, origin: n.text, place: placeOf(n), from: placeOf(n) })}
                      >
                        <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                      </IconButton>
                      <IconButton label={t('chat.notes.delete')} size="sm" data-act="delete" onClick={() => setConfirmDelete(n.id)} disabled={busy}>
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
          onSubmit={(e) => {
            e.preventDefault()
            void add({ ask: true })
          }}
        >
          <input
            className="input"
            aria-label={t('chat.notes.new')}
            data-act="add-note"
            placeholder={t('chat.notes.placeholder')}
            value={text}
            maxLength={500}
            onChange={(e) => {
              setText(e.target.value)
              setKnown(null)
            }}
          />
          {projekte.length > 0 && <NoteSelect value={place} onChange={(to) => { setChosenPlace(to); setKnown(null) }} projekte={projekte} label={t('sources.notes.place')} />}
          <button type="submit" className="btn btn--secondary btn--sm" disabled={busy || !!known || !text.trim()}>
            <Plus width={15} height={15} aria-hidden />
            {t('common.action.add')}
          </button>
        </form>
      )}
      {known && (
        <KnownNotes notes={known} wide={!!projektIdOf(place)} busy={busy} onReplace={() => void add({ replaces: known.map((n) => n.id) })} onKeep={() => void add({})} />
      )}
    </section>
  )
}

/* ---------- Base instruction ---------- */

/** Stands in for the file path while the intro is translated; split out again for the <code>. */
const FILE_MARK = '\u0000'

function SystemPanel({ onDirty }: { onDirty: (dirty: boolean) => void }) {
  const t = useT()
  const lang = useLang()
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
    ? t('chat.base.saved')
    : dirty && showsDefault
      ? t('chat.base.defaultInserted')
      : data?.is_default && !dirty
        ? t('chat.base.isDefault')
        : ''
  // the server fills either spelling of the time placeholders, in both languages
  const [introBefore, introAfter = ''] = t('chat.base.intro', {
    weekday: lang === 'de' ? '{wochentag}' : '{weekday}',
    date: lang === 'de' ? '{datum}' : '{date}',
    time: lang === 'de' ? '{uhrzeit}' : '{time}',
    file: FILE_MARK,
  }).split(FILE_MARK)
  return (
    <section className="cs-sec" aria-label={t('chat.base.field')}>
      <p className="cs-intro">
        {introBefore}
        <code>{data?.file ?? '…'}</code>
        {introAfter}
      </p>
      {error && <ErrorNote onRetry={data ? undefined : load}>{error}</ErrorNote>}
      {!data && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> {t('common.state.loading')}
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
            <span className="sr-only">{t('chat.base.field')}</span>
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
                // only into the field; "Save" is what replaces the own version
                setText(data.default_text)
                setSaved(false)
              }}
              title={t('chat.base.insertDefaultTitle')}
            >
              {t('chat.base.insertDefault')}
            </button>
            <button type="submit" className="btn btn--primary btn--sm" disabled={busy || !dirty}>
              {busy && <Spinner size={13} />}
              {t('common.action.save')}
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
