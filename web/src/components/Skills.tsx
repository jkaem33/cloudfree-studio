import { useEffect, useId, useRef, useState } from 'react'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { api } from '../api/client'
import type { Skill } from '../api/types'
import { errorText } from '../state/studio'
import { useT, type MessageKey } from '../i18n'
import { DeleteConfirm, useFocusAfterRender } from './settingsParts'
import { ErrorNote, IconButton, Spinner, cx } from './ui'

/** Same limits as the server (skills.py). */
const LIMITS = { name: 60, when: 300, text: 8000 } as const
type Field = keyof typeof LIMITS
type Draft = Pick<Skill, 'name' | 'when' | 'text' | 'enabled'> & { id: string | null }

const EMPTY: Draft = { id: null, name: '', when: '', text: '', enabled: true }

const FIELDS: { field: Field; label: MessageKey; placeholder: MessageKey; missing: MessageKey }[] = [
  { field: 'name', label: 'chatTools.skills.name', placeholder: 'chatTools.skills.namePlaceholder', missing: 'chatTools.skills.nameMissing' },
  { field: 'when', label: 'chatTools.skills.when', placeholder: 'chatTools.skills.whenPlaceholder', missing: 'chatTools.skills.whenMissing' },
  { field: 'text', label: 'chatTools.skills.text', placeholder: 'chatTools.skills.textPlaceholder', missing: 'chatTools.skills.textMissing' },
]

const EXAMPLES: Record<Field, MessageKey>[] = [
  { name: 'chatTools.skills.example.minutesName', when: 'chatTools.skills.example.minutesWhen', text: 'chatTools.skills.example.minutesText' },
  { name: 'chatTools.skills.example.replyName', when: 'chatTools.skills.example.replyWhen', text: 'chatTools.skills.example.replyText' },
  { name: 'chatTools.skills.example.proofName', when: 'chatTools.skills.example.proofWhen', text: 'chatTools.skills.example.proofText' },
]

/** Skills: instructions the chat model fetches by itself when a question calls for one. */
export function SkillsPanel({ onChanged, onDirty }: { onChanged?: () => void; onDirty: (dirty: boolean) => void }) {
  const t = useT()
  const [list, setList] = useState<Skill[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [origin, setOrigin] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const { root, focusNext } = useFocusAfterRender()

  const dirty = !!draft && JSON.stringify(draft) !== JSON.stringify(origin)
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  const load = async () => {
    setError(null)
    try {
      setList(await api.skills())
    } catch (err) {
      setError(errorText(err))
    }
  }
  useEffect(() => {
    void load()
  }, [])

  const openDraft = (next: Draft) => {
    setFormError(null)
    setDraft(next)
    setOrigin(next)
  }
  const closeDraft = (focusId: string | null) => {
    setDraft(null)
    setOrigin(null)
    focusNext(focusId ? `[data-sid="${focusId}"] [data-act="edit"]` : '[data-act="add-skill"]')
  }

  const save = async () => {
    if (!draft) return
    setBusy(true)
    setFormError(null)
    const { id, ...fields } = draft
    try {
      const saved = id ? await api.updateSkill(id, fields) : await api.createSkill(fields)
      await load()
      closeDraft(saved.id)
      onChanged?.()
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const change = async (work: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await work()
      await load()
      onChanged?.()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const remove = (id: string) => {
    const at = list?.findIndex((s) => s.id === id) ?? -1
    const next = list?.[at + 1] ?? list?.[at - 1]
    return change(async () => {
      await api.deleteSkill(id)
      setConfirmDelete(null)
      focusNext(next ? `[data-sid="${next.id}"] [data-act="edit"]` : '[data-act="add-skill"]')
    })
  }

  const form = draft && (
    <SkillForm key={draft.id ?? 'new'} draft={draft} setDraft={setDraft} busy={busy} error={formError} onSave={() => void save()} onCancel={() => closeDraft(draft.id)} />
  )
  return (
    <section className="cs-sec" aria-label={t('chatTools.skills.tab')} ref={root}>
      <p className="cs-intro">{t('chatTools.skills.intro')}</p>
      {error && <ErrorNote onRetry={list ? undefined : load}>{error}</ErrorNote>}
      {!list && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> {t('common.state.loading')}
        </p>
      )}
      {list && (
        <ul className="cs-list">
          {list.map((s) =>
            draft?.id === s.id ? (
              <li key={s.id} className="cs-row cs-row--edit" data-sid={s.id}>{form}</li>
            ) : (
              <li key={s.id} className="cs-row" data-sid={s.id}>
                <div className="cs-row__main">
                  <div className="cs-row__title">
                    <span className="cs-row__name">{s.name}</span>
                    {!s.enabled && <span className="cs-badge">{t('chatTools.skills.off')}</span>}
                  </div>
                  <p className="cs-row__text">{s.when}</p>
                  <label className="bt-check">
                    <input type="checkbox" checked={s.enabled} disabled={busy} onChange={(e) => void change(() => api.updateSkill(s.id, { enabled: e.target.checked }))} />
                    {t('chatTools.skills.automatic')}
                  </label>
                </div>
                {confirmDelete === s.id ? (
                  <DeleteConfirm
                    label={t('chat.personas.deleteAsk', { name: s.name })}
                    busy={busy}
                    onNo={() => {
                      setConfirmDelete(null)
                      focusNext(`[data-sid="${s.id}"] [data-act="delete"]`)
                    }}
                    onYes={() => void remove(s.id)}
                  />
                ) : (
                  <div className="cs-row__actions">
                    <IconButton label={t('chat.personas.edit', { name: s.name })} size="sm" data-act="edit" onClick={() => openDraft({ id: s.id, name: s.name, when: s.when, text: s.text, enabled: s.enabled })}>
                      <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                    <IconButton label={t('chat.personas.delete', { name: s.name })} size="sm" data-act="delete" onClick={() => setConfirmDelete(s.id)}>
                      <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                  </div>
                )}
              </li>
            ),
          )}
          {draft && !draft.id && <li className="cs-row cs-row--edit">{form}</li>}
        </ul>
      )}
      {list && !draft && (
        <>
          <button type="button" className="btn btn--secondary btn--sm cs-add" data-act="add-skill" onClick={() => openDraft(EMPTY)}>
            <Plus width={15} height={15} aria-hidden />
            {t('chatTools.skills.add')}
          </button>
          {list.length === 0 && (
            <div className="skill-examples" role="group" aria-label={t('chatTools.skills.examples')}>
              <span>{t('chatTools.skills.examples')}</span>
              {EXAMPLES.map((e) => (
                <button key={e.name} type="button" className="chip" onClick={() => openDraft({ id: null, enabled: true, name: t(e.name), when: t(e.when), text: t(e.text) })}>
                  {t(e.name)}
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  )
}

function SkillForm({ draft, setDraft, busy, error, onSave, onCancel }: {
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
  useEffect(() => form.current?.querySelector<HTMLElement>('input, textarea')?.focus(), [])
  return (
    <form
      ref={form}
      className="cs-form"
      noValidate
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
      }}
    >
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
              : <textarea {...props} rows={field === 'when' ? 2 : 8} className={cx('input cs-textarea', field === 'when' && 'skill-when', invalid && 'is-invalid')} />}
            <p className="cs-field__hint">
              {invalid && <span className="cs-field__error" id={`${own}-err`}>{t(missing)}</span>}
              <span className="cs-field__count" id={`${own}-count`}>{t('chat.settings.count', { n: draft[field].length, max: LIMITS[field] })}</span>
            </p>
          </div>
        )
      })}
      <label className="bt-check">
        <input type="checkbox" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} />
        {t('chatTools.skills.automatic')}
      </label>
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
