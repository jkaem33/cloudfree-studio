import { createContext, useContext, useState } from 'react'
import { Check, CircleHelp } from 'lucide-react'
import type { Choice } from '../lib/choice'
import { useT } from '../i18n'
import { Spinner, cx } from './ui'
import './chat-flow.css'

/** What a question with buttons can do in the message it stands in. */
export interface ChoiceTarget {
  /** Sends the answer. Missing: this is not the last message, or nothing can be sent now. */
  onAnswer?: (answer: string) => void
  onOther?: () => void
  /** What the person wrote after it. */
  answered?: string | null
}
export const ChoiceContext = createContext<ChoiceTarget>({})

export function ChoiceWait() {
  const t = useT()
  return <p className="choice choice--wait"><Spinner size={13} /> {t('flow.choice.waiting')}</p>
}

/** The page has a button for that itself (`flow.choice.different`). */
const OTHER = /^(etwas ander(es|em)|was anderes|anderes|sonstiges|something else|other)[\s.…!]*$/i

/** The model asks for a decision: one click answers. */
export function ChoiceBlock({ choice }: { choice: Choice }) {
  const t = useT()
  const { onAnswer, onOther, answered } = useContext(ChoiceContext)
  const [picked, setPicked] = useState<string[]>([])
  const said = answered?.split('\n').map((line) => line.trim().replace(/^- /, '')) ?? []
  const chosen = (o: string) => (answered == null ? picked.includes(o) : said.includes(o))
  const named = choice.options.filter((o) => chosen(o) || !OTHER.test(o))
  const options = named.length > 1 ? named : choice.options
  return (
    <div className="choice" role="group" aria-label={t('flow.choice.label')}>
      <p className="choice__question"><CircleHelp width={16} height={16} strokeWidth={1.75} aria-hidden />{choice.question}</p>
      {choice.multiple && onAnswer && <p className="choice__hint">{t('flow.choice.pick')}</p>}
      <div className="choice__options">
        {options.map((o) => (
          <button key={o} type="button" className={cx('choice__option', chosen(o) && 'is-on')} disabled={!onAnswer}
            aria-pressed={choice.multiple || answered != null ? chosen(o) : undefined}
            onClick={() => {
              if (!choice.multiple) return onAnswer?.(o)
              setPicked((now) => (now.includes(o) ? now.filter((x) => x !== o) : [...now, o]))
            }}>
            {chosen(o) && <Check width={14} height={14} strokeWidth={2} aria-hidden />}
            {o}
          </button>
        ))}
        {onAnswer && onOther && <button type="button" className="choice__option choice__option--other" onClick={onOther}>{t('flow.choice.different')}</button>}
      </div>
      {choice.multiple && onAnswer && (
        <button type="button" className="btn btn--primary btn--sm" disabled={!picked.length}
          onClick={() => onAnswer(choice.options.filter((o) => picked.includes(o)).map((o) => (picked.length > 1 ? `- ${o}` : o)).join('\n'))}>
          {t('flow.choice.send')}
        </button>
      )}
    </div>
  )
}
