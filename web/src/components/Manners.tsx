import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { chatViewApi, type Manner } from '../api/chatView'
import { errorText, useStudio } from '../state/studio'
import type { ChatsApi } from '../state/chats'
import { useT, type MessageKey } from '../i18n'
import type { MenuEntry } from './ChatExtras'
import { DeleteConfirm, useFocusAfterRender } from './settingsParts'
import { ErrorNote, IconButton, Spinner, cx, useToast } from './ui'

/** Same limits as the server (answer_manners.py). */
const LIMITS = { name: 40, text: 1500 } as const
const MOST = 20
const CHANGED = 'studio:manners'

const BUILT_IN: { id: string; name: MessageKey; hint: MessageKey }[] = [
  { id: 'standard', name: 'chatView.manner.standard', hint: 'chatView.manner.standardHint' },
  { id: 'short', name: 'chatView.manner.short', hint: 'chatView.manner.shortHint' },
  { id: 'explain', name: 'chatView.manner.explain', hint: 'chatView.manner.explainHint' },
  { id: 'learn', name: 'chatView.manner.learn', hint: 'chatView.manner.learnHint' },
]

/** The own manners, read again when they change in the dialog. */
export function useManners(active: boolean): Manner[] {
  const [list, setList] = useState<Manner[]>([])
  useEffect(() => {
    if (!active) return
    const load = () => void chatViewApi.manners().then((all) => setList(Array.isArray(all) ? all : []), () => {})
    load()
    window.addEventListener(CHANGED, load)
    return () => window.removeEventListener(CHANGED, load)
  }, [active])
  return list
}

/** All manners with their names, for a select. */
export function useMannerOptions(active: boolean): { value: string; label: string }[] {
  const t = useT()
  const own = useManners(active)
  return [...BUILT_IN.map((m) => ({ value: m.id, label: t(m.name) })), ...own.map((m) => ({ value: m.id, label: m.name }))]
}

/** How the chat model answers in this chat: the entries of the menu and what its chip says. */
export function useMannerMenu(chats: ChatsApi, active: boolean, onEdit: () => void): { items: MenuEntry[]; name: string | null } {
  const t = useT()
  const toast = useToast()
  const { settings } = useStudio()
  const own = useManners(active)
  const wanted = chats.manner ?? settings?.answer_manner ?? 'standard'
  const entries = [...BUILT_IN.map((m) => ({ id: m.id, name: t(m.name), hint: t(m.hint) })), ...own.map((m) => ({ id: m.id, name: m.name, hint: undefined }))]
  // an own one that was deleted: the server answers in the standard manner then
  const chosen = entries.find((m) => m.id === wanted) ?? entries[0]
  return {
    name: chosen.id === 'standard' ? null : chosen.name,
    items: [
      { key: 'manner-title', label: t('chatView.manner.title'), heading: true, onSelect: () => {} },
      ...entries.map((m) => ({
        key: `manner-${m.id}`,
        label: m.name,
        hint: m.hint,
        checked: m.id === chosen.id,
        onSelect: () => void chats.setChatManner(m.id).catch((err: unknown) => toast(t('chatView.manner.failed', { error: errorText(err) }), 'error')),
      })),
      { key: 'manner-edit', label: t('chatView.manner.edit'), icon: <Pencil width={14} height={14} strokeWidth={1.75} aria-hidden />, separated: true, onSelect: onEdit },
    ],
  }
}

type Draft = { id: string | null; name: string; text: string }
const FIELDS: { field: 'name' | 'text'; label: MessageKey; placeholder: MessageKey; missing: MessageKey }[] = [
  { field: 'name', label: 'chatView.manners.name', placeholder: 'chatView.manners.namePlaceholder', missing: 'chatView.manners.nameMissing' },
  { field: 'text', label: 'chatView.manners.text', placeholder: 'chatView.manners.textPlaceholder', missing: 'chatView.manners.textMissing' },
]

/** The own manners in the dialog "Personas, notes and skills". */
export function MannersPanel({ onDirty }: { onDirty: (dirty: boolean) => void }) {
  const t = useT()
  const [list, setList] = useState<Manner[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [origin, setOrigin] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const { root, focusNext } = useFocusAfterRender()
  const dirty = !!draft && JSON.stringify(draft) !== JSON.stringify(origin)
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  const load = useCallback(async () => {
    setError(null)
    try {
      setList(await chatViewApi.manners())
    } catch (err) {
      setError(errorText(err))
    }
  }, [])
  useEffect(() => void load(), [load])

  const openDraft = (next: Draft | null) => {
    setFormError(null)
    setDraft(next)
    setOrigin(next)
  }
  const close = (id: string | null) => {
    openDraft(null)
    focusNext(id ? `[data-mid="${id}"] [data-act="edit"]` : '[data-act="add-manner"]')
  }
  const save = async () => {
    if (!draft) return
    setBusy(true)
    setFormError(null)
    const fields = { name: draft.name, text: draft.text }
    try {
      const saved = draft.id ? await chatViewApi.updateManner(draft.id, fields) : await chatViewApi.createManner(fields)
      await load()
      window.dispatchEvent(new Event(CHANGED))
      close(saved.id)
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const remove = async (id: string) => {
    const at = list?.findIndex((m) => m.id === id) ?? -1
    const next = list?.[at + 1] ?? list?.[at - 1]
    setBusy(true)
    try {
      await chatViewApi.deleteManner(id)
      setDeleting(null)
      focusNext(next ? `[data-mid="${next.id}"] [data-act="edit"]` : '[data-act="add-manner"]')
      await load()
      window.dispatchEvent(new Event(CHANGED))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const form = draft && <MannerForm key={draft.id ?? 'new'} draft={draft} setDraft={setDraft} busy={busy} error={formError} onSave={() => void save()} onCancel={() => close(draft.id)} />
  return (
    <section className="cs-sec" aria-label={t('chatView.manners.tab')} ref={root}>
      <p className="cs-intro">{t('chatView.manners.intro', { max: MOST })}</p>
      {error && <ErrorNote onRetry={list ? undefined : load}>{error}</ErrorNote>}
      {!list && !error && <p className="cs-loading"><Spinner size={14} /> {t('common.state.loading')}</p>}
      {list && (
        <ul className="cs-list">
          {list.map((m) => draft?.id === m.id ? (
            <li key={m.id} className="cs-row cs-row--edit" data-mid={m.id}>{form}</li>
          ) : (
            <li key={m.id} className="cs-row" data-mid={m.id}>
              <div className="cs-row__main">
                <div className="cs-row__title"><span className="cs-row__name">{m.name}</span></div>
                <p className="cs-row__text">{m.text}</p>
              </div>
              {deleting === m.id ? (
                <DeleteConfirm label={t('chat.personas.deleteAsk', { name: m.name })} busy={busy} onYes={() => void remove(m.id)}
                  onNo={() => {
                    setDeleting(null)
                    focusNext(`[data-mid="${m.id}"] [data-act="delete"]`)
                  }} />
              ) : (
                <div className="cs-row__actions">
                  <IconButton label={t('chat.personas.edit', { name: m.name })} size="sm" data-act="edit" onClick={() => openDraft({ id: m.id, name: m.name, text: m.text })}>
                    <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                  </IconButton>
                  <IconButton label={t('chat.personas.delete', { name: m.name })} size="sm" data-act="delete" onClick={() => setDeleting(m.id)}>
                    <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                  </IconButton>
                </div>
              )}
            </li>
          ))}
          {draft && !draft.id && <li className="cs-row cs-row--edit">{form}</li>}
        </ul>
      )}
      {list && !draft && (list.length >= MOST ? <p className="cs-intro">{t('chatView.manners.full', { max: MOST })}</p> : (
        <button type="button" className="btn btn--secondary btn--sm cs-add" data-act="add-manner" onClick={() => openDraft({ id: null, name: '', text: '' })}>
          <Plus width={15} height={15} aria-hidden />
          {t('chatView.manners.add')}
        </button>
      ))}
    </section>
  )
}

function MannerForm({ draft, setDraft, busy, error, onSave, onCancel }: {
  draft: Draft
  setDraft: (d: Draft) => void
  busy: boolean
  error: string | null
  onSave: () => void
  onCancel: () => void
}) {
  const t = useT()
  const id = useId()
  const form = useRef<HTMLFormElement>(null)
  // Save stays clickable: what is missing is explained at its field instead of a grey button
  const [checked, setChecked] = useState(false)
  useEffect(() => form.current?.querySelector<HTMLElement>('input')?.focus(), [])
  return (
    <form ref={form} className="cs-form" noValidate
      onSubmit={(e) => {
        e.preventDefault()
        const missing = FIELDS.find(({ field }) => !draft[field].trim())
        setChecked(!!missing)
        if (missing) document.getElementById(`${id}-${missing.field}`)?.focus()
        else onSave()
      }}
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return
        // preventDefault stops the dialog's "cancel" (Esc would otherwise close everything)
        e.preventDefault()
        e.stopPropagation()
        onCancel()
      }}>
      {FIELDS.map(({ field, label, placeholder, missing }) => {
        const invalid = checked && !draft[field].trim()
        const own = `${id}-${field}`
        const props = {
          id: own,
          value: draft[field],
          maxLength: LIMITS[field],
          placeholder: t(placeholder),
          'aria-required': true,
          'aria-invalid': invalid || undefined,
          'aria-describedby': `${invalid ? `${own}-err ` : ''}${own}-count`,
          onChange: (e: { target: { value: string } }) => setDraft({ ...draft, [field]: e.target.value }),
        }
        return (
          <div className="cs-field" key={field}>
            <label className="field__label" htmlFor={own}>{t(label)}</label>
            {field === 'name'
              ? <input {...props} className={cx('input', invalid && 'is-invalid')} />
              : <textarea {...props} rows={5} className={cx('input cs-textarea', invalid && 'is-invalid')} />}
            <p className="cs-field__hint">
              {invalid && <span className="cs-field__error" id={`${own}-err`}>{t(missing)}</span>}
              <span className="cs-field__count" id={`${own}-count`}>{t('chat.settings.count', { n: draft[field].length, max: LIMITS[field] })}</span>
            </p>
          </div>
        )
      })}
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="cs-form__actions">
        <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>{t('common.action.cancel')}</button>
        <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>
          {busy && <Spinner size={13} />}
          {t('common.action.save')}
        </button>
      </div>
    </form>
  )
}
