import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useT } from '../i18n'
import { cx } from './ui'

export interface SlashEntry {
  key: string
  label: string
  hint?: string
  icon?: ReactNode
  disabled?: boolean
  /** Gets nothing: the field is already empty again when it runs. */
  run: () => void
}

/** "/", "/per", but not "/usr/bin" or a text that merely starts with a slash. */
export function slashQuery(text: string): string | null {
  const found = /^\/([^\s/]?[^\n/]{0,40})$/.exec(text)
  return found ? found[1].toLowerCase() : null
}

/**
 * Commands for a message field: "/" as the first character lists them, more letters filter them.
 * The focus stays in the field; the arrow keys choose, Enter or Tab runs, Escape goes on as text.
 */
export function useSlashMenu({ text, setText, entries, disabled }: {
  text: string
  setText: (text: string) => void
  entries: SlashEntry[]
  disabled?: boolean
}) {
  const t = useT()
  const id = useId()
  const [picked, pick] = useState(0)
  const [dismissed, dismiss] = useState(false)
  const list = useRef<HTMLUListElement>(null)
  const query = disabled ? null : slashQuery(text)
  const found = query == null || dismissed ? [] : entries.filter((e) => !e.disabled && query.split(' ').every((word) => e.label.toLowerCase().includes(word)))
  const open = found.length > 0
  const at = Math.min(picked, found.length - 1)

  // a new search starts at the top; without the slash the next one opens again
  const [last, setLast] = useState(query)
  if (last !== query) {
    setLast(query)
    pick(0)
    if (query == null) dismiss(false)
  }
  useEffect(() => {
    if (open) list.current?.children[at]?.scrollIntoView({ block: 'nearest' })
  }, [open, at])

  const run = (entry: SlashEntry) => {
    setText('')
    entry.run()
  }
  /** True when the key belonged to the list. */
  const onKeyDown = (e: KeyboardEvent): boolean => {
    if (!open || e.nativeEvent.isComposing) return false
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key]
    if (step) pick((at + step + found.length) % found.length)
    else if ((e.key === 'Enter' && !e.shiftKey) || (e.key === 'Tab' && !e.shiftKey)) run(found[at])
    else if (e.key === 'Escape') dismiss(true)
    else return false
    e.preventDefault()
    e.stopPropagation()
    return true
  }

  return {
    onKeyDown,
    field: open ? ({ 'aria-autocomplete': 'list', 'aria-controls': id, 'aria-activedescendant': `${id}-${at}` } as const) : {},
    menu: (
      <>
        <span className="sr-only" role="status">{open ? t('chatMore.slash.found', { count: found.length }) : ''}</span>
        {open && (
          <ul className="slash" id={id} ref={list} role="listbox" tabIndex={0} aria-label={t('chatMore.slash.title')}>
            {found.map((entry, i) => (
              <li
                key={entry.key}
                id={`${id}-${i}`}
                role="option"
                aria-selected={i === at}
                className={cx('slash__item', i === at && 'is-on')}
                onPointerMove={() => i !== at && pick(i)}
                // the field keeps the focus
                onPointerDown={(e) => e.preventDefault()}
                onClick={() => run(entry)}
              >
                <span className="slash__icon" aria-hidden>{entry.icon}</span>
                <span className="slash__label">{entry.label}</span>
                {entry.hint && <span className="slash__hint">{entry.hint}</span>}
              </li>
            ))}
          </ul>
        )}
      </>
    ),
  }
}
