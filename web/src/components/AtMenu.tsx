import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import { CloudOff, FileText, MessageSquare } from 'lucide-react'
import { sourcesApi, type SourceChat, type SourceFile, type SourceHits } from '../api/sources'
import { foldWithMap } from '../lib/chatSearch'
import { chatDate } from '../lib/format'
import { useT } from '../i18n'
import { Spinner, cx } from './ui'
import { openSettingsAt } from '../state/more'
import './sources.css'

/** Waits so long after a key press before it asks the server. */
const ASK_MS = 120
/** Asks again so long as Studio still walks through the folders. */
const AGAIN_MS = 900

/** "@", "@lea" or "(@lease 2023": where the @ stands and what follows it up to the cursor. Not "me@example.org". */
export function atQuery(text: string, caret: number): { start: number; query: string } | null {
  const head = text.slice(0, Math.max(0, caret))
  const found = /(?:^|[\s([{"'„“‚‘«])@([^\s@][^\n@]{0,59})?$/.exec(head)
  if (!found) return null
  const typed = found[1] ?? ''
  return { start: head.length - typed.length - 1, query: typed.trim() }
}

const words = (query: string) => foldWithMap(query).folded.split(/\s+/).filter(Boolean)
const fits = (query: string, text: string) => {
  const folded = foldWithMap(text).folded
  return words(query).every((word) => folded.includes(word))
}

interface Asked extends SourceHits {
  start: number
  query: string
}

type Option = { key: string; file: SourceFile } | { key: string; chat: SourceChat }

/**
 * "@" in the message field lists files of the shared folders and earlier chats; more letters search them.
 * As with "/" the focus stays in the field: arrow keys choose, Enter or Tab takes, Escape goes on as text.
 */
export function useAtMenu({ text, setText, input, chatId, disabled, chosen, onFile, onChat }: {
  text: string
  setText: (text: string) => void
  input: RefObject<HTMLTextAreaElement | null>
  chatId: string | null
  disabled?: boolean
  /** Ids of the chats that are attached already. */
  chosen: string[]
  onFile: (file: SourceFile) => void
  onChat: (chat: SourceChat) => void
}) {
  const t = useT()
  const id = useId()
  const [caret, setCaret] = useState(-1)
  const [picked, pick] = useState(0)
  /** Escape: the @ that stands here is only text. */
  const [dismissed, dismiss] = useState<number | null>(null)
  const [asked, setAsked] = useState<Asked | null>(null)
  const list = useRef<HTMLDivElement>(null)

  const readCaret = () => {
    const el = input.current
    setCaret(el && el.selectionStart === el.selectionEnd ? el.selectionStart : -1)
  }
  useLayoutEffect(readCaret, [text, input])

  const at = disabled || caret < 0 ? null : atQuery(text, caret)
  const start = at?.start ?? -1
  const query = at?.query ?? ''
  // a new search starts at the top; without the @ the next one opens again
  const now = at ? `${start}:${query}` : null
  const [last, setLast] = useState(now)
  if (last !== now) {
    setLast(now)
    pick(0)
    if (!at) {
      dismiss(null)
      setAsked(null)
    }
  }

  const empty = (a: Asked) => !a.files.length && !a.chats.length && !a.reading
  // nothing had this in its name: more letters cannot change that, so the text goes on as text
  const over = !!asked && asked.start === start && !!asked.query && query !== asked.query && query.startsWith(asked.query) && empty(asked)
  const asks = !!at && dismissed !== start && !over
  useEffect(() => {
    if (!asks) return
    const ctrl = new AbortController()
    let timer = window.setTimeout(ask, query ? ASK_MS : 0)
    async function ask() {
      try {
        const found = await sourcesApi.search(query, chatId, ctrl.signal)
        if (ctrl.signal.aborted) return
        setAsked({ ...found, start, query })
        if (found.reading) timer = window.setTimeout(ask, AGAIN_MS)
      } catch {
        /* left behind by the next letter, or not reachable: the @ stays text */
      }
    }
    return () => {
      ctrl.abort()
      window.clearTimeout(timer)
    }
  }, [asks, start, query, chatId])

  const hits = asks && asked?.start === start ? asked : null
  // until the answer to the last letters is there, only what fits them stays on the list
  const late = !!hits && hits.query !== query
  const chats = (hits?.chats ?? []).filter((c) => !chosen.includes(c.id) && (!late || fits(query, c.title)))
  const allFiles = (hits?.files ?? []).filter((f) => !late || fits(query, f.rel))
  // a few of each, so that the chats are not hidden below a long list of files
  const files = allFiles.slice(0, !chats.length ? allFiles.length : query ? 6 : 4)
  const options: Option[] = [
    ...files.map((file) => ({ key: `${file.folder}/${file.path}`, file })),
    ...chats.map((chat) => ({ key: chat.id, chat })),
  ]
  // in the middle of a sentence nobody needs to hear that no file is called like that
  const alone = !/\s/.test(query)
  const share = !!hits && hits.available && !hits.folders
  const nothing = !!hits && !late && !options.length && !hits.reading
  const open = !!hits && (options.length > 0 || (alone && (nothing || share || hits.reading)))
  const on = Math.min(picked, options.length - 1)

  useEffect(() => {
    if (open) list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [open, on])

  const place = (next: string, caret: number) => {
    setText(next)
    requestAnimationFrame(() => {
      input.current?.focus()
      input.current?.setSelectionRange(caret, caret)
    })
  }
  const choose = (option: Option) => {
    if ('file' in option && option.file.cloud) return
    const before = text.slice(0, start)
    // the rest of the word the cursor stands in belongs to the search
    const after = text.slice(caret).replace(/^[^\s.,;:!?)\]}"'“”‘’»]+/, '')
    if (!(before + after).trim()) place('', 0)
    else {
      const name = 'file' in option ? option.file.name : t('sources.at.chatName', { title: option.chat.title })
      const gap = /^[\s.,;:!?)\]}"'“”‘’»]/.test(after) ? '' : ' '
      place(before + name + gap + after, before.length + name.length + gap.length)
    }
    if ('file' in option) onFile(option.file)
    else onChat(option.chat)
  }

  /** True when the key belonged to the list. */
  const onKeyDown = (e: KeyboardEvent): boolean => {
    if (!open || e.nativeEvent.isComposing) return false
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key]
    if (e.key === 'Escape') dismiss(start)
    else if (!options.length) return false
    else if (step) pick((on + step + options.length) % options.length)
    else if ((e.key === 'Enter' || e.key === 'Tab') && !e.shiftKey) choose(options[on])
    else return false
    e.preventDefault()
    e.stopPropagation()
    return true
  }

  /** The + menu and "/": puts an @ where the cursor stands. */
  const insert = (into = text) => {
    const pos = into === text ? (input.current?.selectionStart ?? into.length) : into.length
    const before = into.slice(0, pos)
    const at = (before && !/\s$/.test(before) ? before + ' ' : before) + '@'
    dismiss(null)
    place(at + into.slice(pos), at.length)
  }

  const row = (option: Option, i: number) => {
    const cloud = 'file' in option && option.file.cloud
    const label = 'file' in option ? option.file.name : option.chat.title
    const hint = 'file' in option
      ? (cloud ? t('sources.at.cloud') : option.file.rel.split('/').slice(0, -1).join(' / '))
      : chatDate(option.chat.updated_at)
    const Icon = 'chat' in option ? MessageSquare : cloud ? CloudOff : FileText
    return (
      <div
        key={option.key}
        id={`${id}-${i}`}
        role="option"
        aria-selected={i === on}
        aria-disabled={cloud || undefined}
        className={cx('slash__item at__item', i === on && 'is-on', cloud && 'is-off')}
        onPointerMove={() => i !== on && pick(i)}
        // the field keeps the focus
        onPointerDown={(e) => e.preventDefault()}
        onClick={() => choose(option)}
      >
        <span className="slash__icon" aria-hidden><Icon width={15} height={15} strokeWidth={1.75} /></span>
        <span className="at__text">
          <span className="at__name">{label}</span>
          {hint && <span className="at__hint">{hint}</span>}
        </span>
      </div>
    )
  }
  const group = (name: string, title: string, rows: Option[], from: number, more: number) =>
    rows.length > 0 && (
      <div role="group" aria-labelledby={`${id}-${name}`} className="at__group">
        <p className="at__title" id={`${id}-${name}`}>{title}</p>
        {rows.map((o, i) => row(o, from + i))}
        {more > 0 && !late && <p className="at__more" role="presentation">{t('sources.at.more', { count: more })}</p>}
      </div>
    )

  return {
    onKeyDown,
    insert,
    field: {
      onSelect: readCaret,
      ...(open && options.length
        ? ({ 'aria-autocomplete': 'list', 'aria-controls': id, 'aria-activedescendant': `${id}-${on}` } as const)
        : {}),
    },
    menu: (
      <>
        <span className="sr-only" role="status">
          {!open ? '' : options.length ? t('sources.at.found', { count: options.length }) : nothing && !share ? t('sources.at.nothing') : ''}
        </span>
        {open && (
          <div className="slash at" ref={list}>
            {options.length > 0 && (
              <div id={id} role="listbox" tabIndex={0} aria-label={t('sources.at.title')}>
                {group('files', t('sources.at.files'), options.slice(0, files.length), 0, hits.more.files + allFiles.length - files.length)}
                {group('chats', t('sources.at.chats'), options.slice(files.length), files.length, hits.more.chats)}
              </div>
            )}
            {nothing && !share && <p className="at__note">{t('sources.at.nothing')}</p>}
            {hits.reading && <p className="at__note"><Spinner size={13} /> {t('sources.at.reading')}</p>}
            {share && (
              <p className="at__note">
                {t('sources.at.share')}{' '}
                <button type="button" className="link-btn" onClick={() => openSettingsAt(t('chat.knowledge.title'))}>{t('sources.at.openSettings')}</button>
              </p>
            )}
          </div>
        )}
      </>
    ),
  }
}
