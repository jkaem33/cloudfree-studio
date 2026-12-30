import { useEffect, useRef, useState } from 'react'
import { errorText } from '../state/studio'
import { useT } from '../i18n'
import { useToast } from './ui'

/** The name of the open chat in the header. A click changes it. */
export function ChatTitle({ title, onRename, quiet }: {
  title: string
  /** null: nothing to rename yet. */
  onRename: ((title: string) => Promise<unknown>) | null
  /** Only for the screen reader: a new chat on a phone says below what it is. */
  quiet?: boolean
}) {
  const t = useT()
  const toast = useToast()
  const [draft, setDraft] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const editing = draft !== null
  useEffect(() => { if (editing) input.current?.select() }, [editing])

  if (!onRename) return <h1 className="pane-head__title" title={title}>{quiet ? <span className="sr-only">{title}</span> : title}</h1>

  /** `back`: the keyboard ended it, so the focus goes back to the title. */
  const end = (save: boolean, back: boolean) => {
    const next = draft?.trim()
    setDraft(null)
    if (back) requestAnimationFrame(() => button.current?.focus())
    if (save && next && next !== title) void onRename(next).catch((err: unknown) => toast(t('shell.sidebar.renameFailed', { error: errorText(err) }), 'error'))
  }
  if (editing)
    return (
      <h1 className="pane-head__title is-editing">
        <input
          ref={input}
          className="input"
          aria-label={t('shell.sidebar.newTitle')}
          value={draft}
          maxLength={120}
          autoFocus
          onChange={(e) => setDraft(e.target.value)}
          onBlur={() => end(true, false)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || (e.key !== 'Enter' && e.key !== 'Escape')) return
            e.preventDefault()
            e.stopPropagation()
            end(e.key === 'Enter', true)
          }}
        />
      </h1>
    )
  return (
    <h1 className="pane-head__title">
      <button ref={button} type="button" className="pane-head__rename" title={t('chat.view.rename')} aria-description={t('chat.view.rename')} onClick={() => setDraft(title)}>
        {title}
      </button>
    </h1>
  )
}
