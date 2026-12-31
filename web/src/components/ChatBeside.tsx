import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { ArrowLeftRight, Check, Copy, FileText, MessagesSquare, Pencil, X } from 'lucide-react'
import type { ChatImage } from '../api/types'
import type { ChatsApi, UiMessage } from '../state/chats'
import { copyOf } from '../lib/copyAnswer'
import { chatDate } from '../lib/format'
import { useT } from '../i18n'
import { ChatAuftraege } from './BigIdeas'
import { ChatImageViewer, MessageImages } from './ChatImages'
import { Markdown } from './Markdown'
import { OwnText } from './OwnText'
import { ErrorNote, IconButton, Spinner, copyText, cx, useAnnounce, useCopyAllowed, usePresence, useToastHost } from './ui'

/** Narrower than this the second chat lies over the first one. */
const SIDE_BY_SIDE = 900
const MIN = 340
const MIN_CHAT = 460
const WIDTH_KEY = 'studio.besideWidth'
const LEAVE_MS = 200
/** Rows of the list to choose from; the field above finds the others. */
const ROWS = 60

function savedWidth(): number | null {
  try {
    return Number(localStorage.getItem(WIDTH_KEY)) || null
  } catch {
    return null
  }
}

/**
 * A second chat beside the open one, only to read: it follows live, its text can be copied, and
 * "Write here" brings it to the front. One model answers at a time, so there is one message field.
 */
export function ChatBeside({ chats, open, pane, focusAfter, onClose }: {
  chats: ChatsApi
  /** Without `chats.besideId` it asks which chat it should be. */
  open: boolean
  pane: React.RefObject<HTMLElement | null>
  focusAfter: React.RefObject<HTMLElement | null>
  onClose: () => void
}) {
  const t = useT()
  const { mounted, closing } = usePresence(open, LEAVE_MS)
  const box = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const [area, setArea] = useState(0)
  const [wish, setWish] = useState(savedWidth)
  const over = area < SIDE_BY_SIDE
  const most = Math.max(MIN, area - MIN_CHAT)
  const width = Math.round(Math.min(most, Math.max(MIN, wish ?? area * 0.44)))
  const ready = area > 0
  useToastHost(box, open && over)

  useLayoutEffect(() => {
    const el = pane.current
    if (!mounted || !el) return
    const measure = () => { if (el.clientWidth) setArea(el.clientWidth) }
    measure()
    const watch = new ResizeObserver(measure)
    watch.observe(el)
    return () => watch.disconnect()
  }, [mounted, pane])

  useLayoutEffect(() => {
    const el = pane.current
    if (!el || !open || over || !ready) return
    el.style.setProperty('--beside-w', `${width}px`)
    el.dataset.beside = ''
    return () => {
      el.style.removeProperty('--beside-w')
      delete el.dataset.beside
    }
  }, [pane, open, over, ready, width])

  // beside the chat the dialog does not count as open: an open one means that nothing else can be used
  useLayoutEffect(() => {
    const el = box.current
    if (!el || !ready) return
    if (open && over && !el.open) el.showModal()
    else if ((!open || !over) && el.open) el.close()
  }, [open, over, ready])
  useLayoutEffect(() => {
    if (!closing || !box.current?.contains(document.activeElement)) return
    focusAfter.current?.focus({ preventScroll: true })
  }, [closing, focusAfter])

  const [choosing, setChoosing] = useState(false)
  const id = chats.besideId
  useEffect(() => setChoosing(false), [id, open])
  const last = useRef(id)
  if (id) last.current = id
  const shown = id ?? (closing ? last.current : null)
  const row = chats.chats.find((c) => c.id === shown)

  // the list and a chat that was asked for take the focus, so that the keyboard goes on there
  useEffect(() => {
    if (!open || !ready) return
    const field = box.current?.querySelector<HTMLElement>('.cb-choose__filter')
    ;(field ?? box.current)?.focus({ preventScroll: true })
  }, [open, ready, id, choosing])

  const resize = (next: number) => {
    const value = Math.round(Math.min(most, Math.max(MIN, next)))
    setWish(value)
    try {
      localStorage.setItem(WIDTH_KEY, String(value))
    } catch {
      /* only this window remembers it then */
    }
  }

  /** The two chats change places; a new chat without a message has nothing to show beside. */
  const swap = (write: boolean) => {
    if (!id) return
    const main = chats.activeId
    chats.setBeside(main)
    chats.selectChat(id)
    if (!main) onClose()
    if (write) requestAnimationFrame(() => requestAnimationFrame(() => focusAfter.current?.focus({ preventScroll: true })))
  }

  if (!mounted || !ready) return null
  const icon = { width: 17, height: 17, strokeWidth: 1.75, 'aria-hidden': true } as const
  const picks = !shown || choosing
  return (
    <dialog
      ref={box}
      className={cx('dp cb', over && 'dp--over', closing && 'is-closing')}
      style={over ? undefined : { width }}
      aria-labelledby={titleId}
      tabIndex={-1}
      inert={closing}
      onCancel={(e) => { e.preventDefault(); onClose() }}
      onKeyDown={(e) => {
        if (e.key !== 'Escape' || e.defaultPrevented) return
        e.preventDefault()
        e.stopPropagation()
        if (choosing) setChoosing(false)
        else onClose()
      }}
    >
      {!over && <div className="dp-edge" role="separator" aria-orientation="vertical" tabIndex={0} aria-label={t('chatView.beside.width')}
        aria-valuemin={MIN} aria-valuemax={most} aria-valuenow={width} aria-valuetext={t('chatView.beside.widthValue', { n: String(width) })}
        onPointerDown={(e) => {
          if (e.button !== 0) return
          e.preventDefault()
          e.currentTarget.focus({ preventScroll: true })
          e.currentTarget.setPointerCapture(e.pointerId)
        }}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId)) resize(box.current!.getBoundingClientRect().right - e.clientX)
        }}
        onDoubleClick={() => resize(area / 2)}
        onKeyDown={(e) => {
          const next = { ArrowLeft: width + 24, ArrowRight: width - 24, Home: MIN, End: most }[e.key]
          if (next === undefined) return
          e.preventDefault()
          resize(next)
        }} />}
      <header className="dp-head">
        <div className="dp-head__title">
          <h2 id={titleId} className="dp-name" title={row?.title}>{picks ? t('chatView.beside.label') : row?.title || t('chat.view.chatTitle')}</h2>
        </div>
        {!picks && (
          <>
            <IconButton label={t('chatView.beside.swap')} onClick={() => swap(false)}><ArrowLeftRight {...icon} /></IconButton>
            <IconButton label={t('chatView.beside.another')} onClick={() => setChoosing(true)}><MessagesSquare {...icon} /></IconButton>
          </>
        )}
        <IconButton label={t('common.action.close')} onClick={onClose}><X {...icon} width={18} height={18} /></IconButton>
      </header>
      {picks ? (
        <Choose chats={chats} onChoose={(next) => {
          setChoosing(false)
          chats.setBeside(next)
        }} />
      ) : (
        <>
          <Conversation key={shown} chats={chats} id={shown!} />
          <footer className="cb-foot">
            <span className="cb-foot__hint">{over ? t('chatView.beside.writeHintOver') : t('chatView.beside.writeHint')}</span>
            <button type="button" className="btn btn--secondary btn--sm" onClick={() => swap(true)}>
              <Pencil width={14} height={14} strokeWidth={1.75} aria-hidden />
              {t('chatView.beside.write')}
            </button>
          </footer>
        </>
      )}
    </dialog>
  )
}

function Choose({ chats, onChoose }: { chats: ChatsApi; onChoose: (id: string) => void }) {
  const t = useT()
  const [filter, setFilter] = useState('')
  const list = useRef<HTMLUListElement>(null)
  const wanted = filter.trim().toLowerCase()
  const others = chats.chats.filter((c) => c.id !== chats.activeId)
  const found = others.filter((c) => !wanted || c.title.toLowerCase().includes(wanted))
  // archived ones last
  const rows = [...found.filter((c) => !c.archived), ...found.filter((c) => c.archived)].slice(0, ROWS)
  const move = (by: number) => {
    const items = [...(list.current?.querySelectorAll<HTMLElement>('button') ?? [])]
    items[Math.max(0, Math.min(items.length - 1, items.indexOf(document.activeElement as HTMLElement) + by))]?.focus()
  }
  if (!others.length) return <p className="cb-note">{t('chatView.beside.empty')}</p>
  return (
    <div className="cb-choose" onKeyDown={(e) => {
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
      e.preventDefault()
      move(e.key === 'ArrowDown' ? 1 : -1)
    }}>
      <p className="cb-choose__ask">{t('chatView.beside.choose')}</p>
      <input className="input cb-choose__filter" type="search" value={filter} onChange={(e) => setFilter(e.target.value)}
        aria-label={t('chatView.beside.filter')} placeholder={t('chatView.beside.filter')} autoComplete="off" spellCheck={false} />
      {rows.length ? (
        <ul className="cb-choose__list" ref={list}>
          {rows.map((c) => (
            <li key={c.id}>
              <button type="button" className="cb-choose__row" onClick={() => onChoose(c.id)}>
                <span className="cb-choose__title">{c.title || t('shell.word.newChat')}</span>
                <span className="cb-choose__date">{chatDate(c.updated_at)}{c.archived ? ` · ${t('chatView.archive.badge')}` : ''}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : <p className="cb-note" role="status">{t('chatView.beside.nothing')}</p>}
    </div>
  )
}

function Conversation({ chats, id }: { chats: ChatsApi; id: string }) {
  const t = useT()
  const conv = chats.beside
  const scroller = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  /** At the end: new text keeps the end in view. */
  const stick = useRef(true)
  const [large, setLarge] = useState<ChatImage | null>(null)
  const loaded = !!conv?.loaded
  useLayoutEffect(() => {
    const [el, content] = [scroller.current, inner.current]
    if (!el || !content) return
    const follow = () => { if (stick.current) el.scrollTop = el.scrollHeight }
    follow()
    const watch = new ResizeObserver(follow)
    watch.observe(content)
    return () => watch.disconnect()
  }, [loaded])
  const messages = conv?.messages ?? []
  return (
    <div className="cb-scroll" ref={scroller} tabIndex={0} role="group" aria-label={t('chat.view.conversation')}
      onScroll={(e) => {
        const el = e.currentTarget
        stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60
      }}>
      <div className="conv cb-conv" ref={inner}>
        {!loaded && !conv?.error && <p className="cb-note"><Spinner size={14} /> {t('common.state.loading')}</p>}
        {conv?.error && !loaded && <ErrorNote onRetry={() => void chats.retryConversation(id)}>{t('chat.view.loadFailed', { error: conv.error })}</ErrorNote>}
        {conv?.deleted && <ErrorNote>{t('chatView.beside.gone')}</ErrorNote>}
        {loaded && !messages.length && <p className="cb-note">{t('chatView.beside.noMessages')}</p>}
        {messages.map((m) => <Message key={m.key} m={m} chatId={id} onOpenImage={setLarge} />)}
      </div>
      <ChatImageViewer image={large} onClose={() => setLarge(null)} />
    </div>
  )
}

function Message({ m, chatId, onOpenImage }: { m: UiMessage; chatId: string; onOpenImage: (image: ChatImage) => void }) {
  const t = useT()
  const mayCopy = useCopyAllowed()
  const announce = useAnnounce()
  const [copied, setCopied] = useState(false)
  if (m.role === 'user') return (
    <div className="msg-turn">
      <h3 className="sr-only">{t('chat.view.you')}</h3>
      {!!m.documents?.length && (
        <p className="cb-files">
          <FileText width={13} height={13} strokeWidth={1.75} aria-hidden />
          {m.documents.map((d) => d.name).join(', ')}
        </p>
      )}
      {!!m.images?.length && <MessageImages images={m.images} onOpen={onOpenImage} />}
      <div className="msg msg--user"><OwnText text={m.content} /></div>
    </div>
  )
  return (
    <div className="msg msg--ai is-last">
      <div className="msg__body">
        <h3 className="sr-only">{t('chat.answer.heading')}</h3>
        {m.content && <Markdown answer text={m.content} streaming={!!m.pending} />}
        {!!m.auftraege?.length && <ChatAuftraege auftraege={m.auftraege} chatId={chatId} messageId={m.id} zuViele={m.auftraege_zu_viele} />}
        {m.pending && <p className="msg-status"><Spinner size={15} /> <span>{t('chatView.beside.answering')}</span></p>}
        {m.error && <ErrorNote>{m.error}</ErrorNote>}
        {m.content && !m.pending && mayCopy && (
          <div className="msg__foot">
            <button type="button" className="msg__copy" aria-label={t('chatView.beside.copy')} title={t('chatView.beside.copy')}
              onClick={async () => {
                const { text, html } = copyOf(m.content)
                if (!(await copyText(text, html))) return
                announce(t('chat.answer.copied'))
                setCopied(true)
                window.setTimeout(() => setCopied(false), 1600)
              }}>
              {copied ? <Check width={15} height={15} aria-hidden /> : <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />}
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
