import { useEffect, useRef, useState } from 'react'
import { useT } from '../i18n'
import { useToast } from './ui'

const KEY = 'studio.prompts'

export function savedPrompts(): string[] {
  try {
    const items = JSON.parse(localStorage.getItem(KEY) || '[]')
    return Array.isArray(items) ? items.filter((v) => typeof v === 'string') : []
  } catch {
    return []
  }
}

/** The prompt library above the composer: save the text of the message field, insert a saved one. */
export function Prompts({ id, text, insert }: { id: string; text: string; insert: (value: string) => void }) {
  const t = useT()
  const toast = useToast()
  const [values, setValues] = useState(savedPrompts)
  const box = useRef<HTMLElement>(null)

  // another window saved or removed a prompt
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === KEY || e.key === null) setValues(savedPrompts())
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  /** Changes what is stored now, not what this window read earlier: another one may have added some. */
  function change(edit: (items: string[]) => string[]): boolean {
    const next = edit(savedPrompts())
    try {
      localStorage.setItem(KEY, JSON.stringify(next))
    } catch {
      toast(t('chatMore.prompts.full'), 'error')
      return false
    }
    setValues(next)
    return true
  }

  function remove(value: string, index: number) {
    if (!change((items) => items.filter((item) => item !== value))) return
    // the button is gone: keep the place in the list, or the library itself after the last one
    requestAnimationFrame(() => {
      const left = box.current?.querySelectorAll<HTMLElement>('[data-remove]')
      ;(left?.[Math.min(index, left.length - 1)] ?? box.current)?.focus()
    })
    toast(t('chatMore.prompts.removed'), 'neutral', {
      label: t('common.action.undo'),
      undo: true,
      onClick: () => change((items) => (items.includes(value) ? items : [...items.slice(0, index), value, ...items.slice(index)])),
    })
  }

  return (
    <section id={id} ref={box} className="prompt-list" aria-label={t('models.library.prompts')} tabIndex={-1}>
      <button
        className="btn btn--secondary btn--sm"
        type="button"
        disabled={!text.trim() || values.includes(text)}
        onClick={() => change((items) => [text, ...items.filter((item) => item !== text)])}
      >
        {t('models.library.save')}
      </button>
      {!values.length && <p>{t('chatMore.prompts.empty')}</p>}
      {values.map((value, index) => (
        <div key={value} className="library-tools">
          <button type="button" className="link-btn" onClick={() => insert(value)}>
            {value.slice(0, 100)}
          </button>
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            data-remove
            aria-label={t('chatMore.prompts.remove', { text: value.slice(0, 60) })}
            onClick={() => remove(value, index)}
          >
            {t('models.library.remove')}
          </button>
        </div>
      ))}
    </section>
  )
}
