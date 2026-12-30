import { useEffect, useId, useRef, useState } from 'react'
import type { Skill } from '../api/types'
import { useT, type MessageKey } from '../i18n'
import { ErrorNote, Spinner, cx } from './ui'

/** Same limits as the server (skills.py). */
export const LIMITS = { name: 60, when: 300, text: 8000 } as const
export type SkillField = keyof typeof LIMITS
export type SkillFormDraft = Pick<Skill, 'name' | 'when' | 'text' | 'enabled'> & { id: string | null }

const FIELDS: { field: SkillField; label: MessageKey; placeholder: MessageKey; missing: MessageKey }[] = [
  { field: 'name', label: 'chatTools.skills.name', placeholder: 'chatTools.skills.namePlaceholder', missing: 'chatTools.skills.nameMissing' },
  { field: 'when', label: 'chatTools.skills.when', placeholder: 'chatTools.skills.whenPlaceholder', missing: 'chatTools.skills.whenMissing' },
  { field: 'text', label: 'chatTools.skills.text', placeholder: 'chatTools.skills.textPlaceholder', missing: 'chatTools.skills.textMissing' },
]

/** Name, when it applies, instruction. A text that is too long stays whole and says so: a field with a limit would cut it without a word. */
export function SkillForm({ draft, setDraft, busy, error, onSave, onCancel, saveLabel, noSwitch }: {
  draft: SkillFormDraft
  setDraft: (d: SkillFormDraft) => void
  busy: boolean
  error: string | null
  onSave: () => void
  onCancel: () => void
  /** Default: "Save". */
  saveLabel?: string
  /** Whether it is switched on is decided outside of the form. */
  noSwitch?: boolean
}) {
  const t = useT()
  const id = useId()
  const form = useRef<HTMLFormElement>(null)
  // Save stays clickable: what is missing is explained at its field instead of a grey button
  const [checked, setChecked] = useState(false)
  useEffect(() => form.current?.querySelector<HTMLElement>('input, textarea')?.focus(), [])
  const tooLong = (field: SkillField) => draft[field].length > LIMITS[field]
  return (
    <form
      ref={form}
      className="cs-form"
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        const wrong = FIELDS.find(({ field }) => !draft[field].trim() || tooLong(field))
        setChecked(!!wrong)
        if (wrong) document.getElementById(`${id}-${wrong.field}`)?.focus()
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
        const long = tooLong(field)
        const invalid = long || (checked && !draft[field].trim())
        const own = `${id}-${field}`
        const props = {
          id: own,
          value: draft[field],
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
              {invalid && <span className="cs-field__error" id={`${own}-err`}>
                {long ? t('share.skills.tooLong', { n: draft[field].length, max: LIMITS[field] }) : t(missing)}</span>}
              <span className="cs-field__count" id={`${own}-count`}>{t('chat.settings.count', { n: draft[field].length, max: LIMITS[field] })}</span>
            </p>
          </div>
        )
      })}
      {!noSwitch && (
        <label className="bt-check">
          <input type="checkbox" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} />
          {t('chatTools.skills.automatic')}
        </label>
      )}
      {error && <ErrorNote>{error}</ErrorNote>}
      <div className="cs-form__actions">
        <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>{t('common.action.cancel')}</button>
        <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>
          {busy && <Spinner size={13} />}
          {saveLabel ?? t('common.action.save')}
        </button>
      </div>
    </form>
  )
}
