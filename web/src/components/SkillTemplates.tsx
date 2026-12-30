import { useState } from 'react'
import { Check, Plus } from 'lucide-react'
import { api } from '../api/client'
import type { Skill } from '../api/types'
import { useT } from '../i18n'
import { sameName } from '../lib/skillFiles'
import { errorText } from '../state/studio'
import { ErrorNote, useAnnounce } from './ui'
import './skill-share.css'

const TEMPLATES = ['reply', 'letter', 'minutes', 'proof', 'simple', 'offers', 'slides', 'study', 'trip', 'meals'] as const

/** Finished skills. They speak the language of the page until one is added; from then on it belongs to the person. */
export function SkillTemplates({ list, open, onAdded }: { list: Skill[]; open: boolean; onAdded: (id: string) => Promise<unknown> }) {
  const t = useT()
  const announce = useAnnounce()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // only at first: it must not close when the first template is added
  const [atFirst] = useState(open)
  const add = async (id: (typeof TEMPLATES)[number]) => {
    setBusy(true)
    setError(null)
    const name = t(`share.templates.${id}.name`)
    try {
      const made = await api.createSkill({ name, when: t(`share.templates.${id}.when`), text: t(`share.templates.${id}.text`), enabled: true })
      await onAdded(made.id)
      announce(t('share.templates.done', { name }))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <details className="st" open={atFirst}>
      <summary>{t('share.templates.title', { count: TEMPLATES.length })}</summary>
      <p className="si-hint">{t('share.templates.hint')}</p>
      {error && <ErrorNote>{error}</ErrorNote>}
      <ul className="cs-list">
        {TEMPLATES.map((id) => {
          const name = t(`share.templates.${id}.name`)
          const there = !!sameName(name, list)
          return (
            <li key={id} className="cs-row">
              <div className="cs-row__main">
                <span className="cs-row__name">{name}</span>
                <p className="si-when">{t(`share.templates.${id}.when`)}</p>
                <details className="si-text">
                  <summary>{t('share.skills.show')}</summary>
                  <pre tabIndex={0}>{t(`share.templates.${id}.text`)}</pre>
                </details>
              </div>
              {/* stays focusable: `disabled` would throw the focus away after the click */}
              <button type="button" className="btn btn--secondary btn--xs st-add" aria-disabled={there || busy || undefined}
                aria-label={there ? `${t('share.templates.added')}: ${name}` : t('share.templates.addNamed', { name })} onClick={there || busy ? undefined : () => void add(id)}>
                {there ? <Check width={14} height={14} aria-hidden /> : <Plus width={14} height={14} aria-hidden />}
                {t(there ? 'share.templates.added' : 'share.templates.add')}
              </button>
            </li>
          )
        })}
      </ul>
    </details>
  )
}
