import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { Pencil, Trash2, X } from 'lucide-react'
import { useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import { foldSearch } from '../lib/format'
import { IconButton, useToast } from './ui'

const KEY = 'studio.prompts'
/** `[{ name, text }]` beside the texts: an older Studio reads those as plain strings. */
const NAMES = 'studio.promptNames'
const NAME_MAX = 60
/** Below this many a look finds the text. */
const SEARCH_FROM = 8

export interface SavedText {
  text: string
  /** Empty: the text stands for itself. */
  name: string
}

function list(key: string): unknown[] {
  try {
    const items: unknown = JSON.parse(localStorage.getItem(key) || '[]')
    return Array.isArray(items) ? items : []
  } catch {
    return []
  }
}

export function savedTexts(): SavedText[] {
  const names = new Map<string, string>()
  for (const item of list(NAMES) as (Partial<SavedText> | null)[]) {
    if (typeof item?.text === 'string' && typeof item.name === 'string' && !names.has(item.text)) names.set(item.text, item.name)
  }
  return list(KEY).filter((v): v is string => typeof v === 'string').map((text) => ({ text, name: names.get(text) ?? '' }))
}

const start = (text: string, length: number) => {
  const line = text.trim().replace(/\s+/g, ' ')
  return line.length > length ? line.slice(0, length).trimEnd() + ' …' : line
}
/** What a saved text is called where only one line fits. */
export const savedLabel = (item: SavedText) => item.name || start(item.text, 80)

/** The saved texts above the message field: save the one in the field, find, insert, change or remove one. */
export function Prompts({ id, text, insert, onClose }: { id: string; text: string; insert: (value: string) => void; onClose: () => void }) {
  const t = useT()
  const toast = useToast()
  const own = useId()
  const [items, setItems] = useState(savedTexts)
  const [query, setQuery] = useState('')
  const [name, setName] = useDraft('savedText.name')
  /** The text that is being changed, `{ was, name, text }`; it waits here if the list is closed. */
  const [draft, setDraft] = useDraft('savedText.edit')
  const editing = draft ? (JSON.parse(draft) as SavedText & { was: string }) : null
  const box = useRef<HTMLElement>(null)

  // it was asked for: the keyboard goes on here, in the open form if something was changed there
  useEffect(() => {
    if (editing && editing.text === editing.was && savedTexts().some((item) => item.text === editing.was && item.name === editing.name.trim())) setDraft('')
    if (!box.current?.contains(document.activeElement)) box.current?.focus()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // another window saved or removed one
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === KEY || e.key === NAMES || e.key === null) setItems(savedTexts())
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  /** Changes what is stored now, not what this window read earlier: another one may have added some. */
  function change(edit: (items: SavedText[]) => SavedText[]): boolean {
    const next = edit(savedTexts())
    const before = localStorage.getItem(KEY)
    try {
      localStorage.setItem(KEY, JSON.stringify(next.map((item) => item.text)))
      localStorage.setItem(NAMES, JSON.stringify(next.filter((item) => item.name).map((item) => ({ name: item.name, text: item.text }))))
    } catch {
      if (before !== null) localStorage.setItem(KEY, before) // both or neither
      toast(t('chatMore.prompts.full'), 'error')
      return false
    }
    setItems(next)
    return true
  }
  const focus = (find: () => HTMLElement | null | undefined) => requestAnimationFrame(() => (find() ?? box.current)?.focus())
  const nth = (act: string, index: number) => () => {
    const all = box.current?.querySelectorAll<HTMLElement>(`[data-act="${act}"]`)
    return all?.[Math.min(index, all.length - 1)]
  }
  const words = foldSearch(query).split(/\s+/).filter(Boolean)
  const found = (all: SavedText[]) => all.filter((item) => words.every((word) => foldSearch(`${item.name} ${item.text}`).includes(word)))

  function save() {
    if (!change((all) => [{ text, name: name.trim() }, ...all.filter((item) => item.text !== text)])) return
    setName('')
    setQuery('')
    toast(t('chatMore.prompts.saved'))
    focus(() => box.current?.querySelector<HTMLElement>('.saved-text'))
  }
  function remove(gone: SavedText, index: number) {
    const place = savedTexts().findIndex((item) => item.text === gone.text)
    if (!change((all) => all.filter((item) => item.text !== gone.text))) return
    // the button is gone: keep the place in the list, or the list itself after the last one
    focus(nth('remove', index))
    toast(t('chatMore.prompts.removed'), 'neutral', {
      label: t('common.action.undo'),
      undo: true,
      onClick: () => change((all) => (all.some((item) => item.text === gone.text) ? all : [...all.slice(0, place), gone, ...all.slice(place)])),
    })
  }
  function finish(keep: boolean) {
    if (!editing) return
    const next = { text: editing.text, name: editing.name.trim() }
    if (keep && !change((all) => all.some((item) => item.text === editing.was)
      ? all.filter((item) => item.text !== next.text || item.text === editing.was).map((item) => (item.text === editing.was ? next : item))
      : [next, ...all.filter((item) => item.text !== next.text)])) return // removed elsewhere meanwhile: what was typed stays
    setDraft('')
    const at = found(savedTexts()).findIndex((item) => item.text === (keep ? next.text : editing.was))
    focus(() => (at < 0 ? null : nth('edit', at)()))
  }
  /** Enter belongs to the field here; the form around it would send the message. */
  const onEnter = (run: () => void) => (e: KeyboardEvent) => {
    if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
    e.preventDefault()
    run()
  }

  const shown = found(items)
  const known = items.some((item) => item.text === text)

  return (
    <section id={id} ref={box} className="saved-texts" aria-label={t('models.library.prompts')} tabIndex={-1} onKeyDown={(e) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      e.stopPropagation()
      onClose()
    }}>
      <div className="saved-texts__head">
        <h3>{t('models.library.prompts')}</h3>
        <IconButton label={t('chatMore.prompts.close')} size="sm" onClick={onClose}>
          <X width={14} height={14} aria-hidden />
        </IconButton>
      </div>
      {editing ? (
        <div className="saved-texts__edit">
          <label htmlFor={`${own}-n`}>{t('chatMore.prompts.name')}</label>
          <input id={`${own}-n`} className="input" autoFocus value={editing.name} maxLength={NAME_MAX}
            onChange={(e) => setDraft(JSON.stringify({ ...editing, name: e.target.value }))}
            onKeyDown={onEnter(() => editing.text.trim() && finish(true))} />
          <label htmlFor={`${own}-t`}>{t('chatMore.prompts.text')}</label>
          <textarea id={`${own}-t`} className="input" rows={7} value={editing.text}
            onChange={(e) => setDraft(JSON.stringify({ ...editing, text: e.target.value }))} />
          <span className="saved-texts__go">
            <button type="button" className="btn btn--ghost btn--sm" onClick={() => finish(false)}>{t('common.action.cancel')}</button>
            <button type="button" className="btn btn--primary btn--sm" disabled={!editing.text.trim()} onClick={() => finish(true)}>{t('common.action.save')}</button>
          </span>
        </div>
      ) : <>
        {text.trim() && !known ? (
          <div className="saved-texts__new">
            <input className="input" value={name} maxLength={NAME_MAX} onChange={(e) => setName(e.target.value)} onKeyDown={onEnter(save)}
              aria-label={t('chatMore.prompts.name')} placeholder={t('chatMore.prompts.name')} />
            <button className="btn btn--secondary btn--sm" type="button" onClick={save}>{t('models.library.save')}</button>
          </div>
        ) : (
          <p className="saved-texts__note">{t(known ? 'chatMore.prompts.known' : items.length ? 'chatMore.prompts.how' : 'chatMore.prompts.empty')}</p>
        )}
        {items.length >= SEARCH_FROM && (
          <input className="input" type="search" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={onEnter(() => {})}
            aria-label={t('chatMore.prompts.search')} placeholder={t('chatMore.prompts.search')} />
        )}
        {words.length > 0 && <p className={shown.length ? 'sr-only' : 'saved-texts__note'} role="status">{t('chatMore.prompts.found', { count: shown.length })}</p>}
        <ul className="saved-texts__list" hidden={!shown.length}>
          {shown.map((item, index) => (
            <li key={item.text}>
              <button type="button" className="saved-text" title={t('chatMore.prompts.insert')} onClick={() => insert(item.text)}>
                {item.name && <span className="saved-text__name">{item.name}</span>}
                <span className="saved-text__start">{start(item.text, 240)}</span>
              </button>
              <IconButton label={t('chatMore.prompts.edit', { text: savedLabel(item) })} size="sm" data-act="edit"
                onClick={() => setDraft(JSON.stringify({ was: item.text, ...item }))}>
                <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
              </IconButton>
              <IconButton label={t('chatMore.prompts.remove', { text: savedLabel(item) })} size="sm" data-act="remove" onClick={() => remove(item, index)}>
                <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
              </IconButton>
            </li>
          ))}
        </ul>
      </>}
    </section>
  )
}
