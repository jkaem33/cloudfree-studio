import { useId } from 'react'
import { useT } from '../i18n'

/** When a step runs, as a sentence: only if its text has this word, or only if it has not. */
export function OnlyIf({ word, not, change, hint, disabled }: {
  word: string
  /** The word must be missing. */
  not: boolean
  change: (word: string, not: boolean) => void
  /** What happens when it does not fit. */
  hint: string
  disabled?: boolean
}) {
  const t = useT()
  const id = useId()
  return <fieldset disabled={disabled} className="tool-group only-if">
    <legend>{t('work.only.title')}</legend>
    <div className="tool-row">
      <select aria-label={t('work.only.title')} value={not ? 'not' : 'has'} onChange={event => change(word, event.target.value === 'not')}>
        <option value="has">{t('work.only.has')}</option>
        <option value="not">{t('work.only.not')}</option>
      </select>
      <input type="text" maxLength={200} aria-label={t('work.only.word')} aria-describedby={id} placeholder={t('work.only.example')} value={word} onChange={event => change(event.target.value, not)} />
    </div>
    <p id={id}>{hint}</p>
  </fieldset>
}
