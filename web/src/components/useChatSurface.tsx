/**
 * What surrounds the messages of the open chat: search, questions, the second chat beside it, the view, the
 * manner of answering, and what Studio says beside a chat. ChatView only places the pieces.
 */
import { useCallback, useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Archive, ArchiveRestore, Columns2, ListTree, MessageSquareText, Rows3, Search } from 'lucide-react'
import { VIEW_MODES, setViewMode, useChatAction, useShownView, useViewMode, type ViewMode } from '../lib/chatView'
import { asksChoice } from '../lib/choice'
import { useInputHistory } from '../lib/inputHistory'
import { pressed } from '../lib/shortcuts'
import { useSteady } from '../lib/steady'
import { useChatHints } from '../state/chatHints'
import { useSeen } from '../state/chatShelf'
import type { ChatsApi, UiMessage } from '../state/chats'
import { useT, type MessageKey } from '../i18n'
import { AnswerButtons, CheckNote, NextQuestions, RecapNote, type AnswerMore } from './AnswerExtras'
import { ArchivedNote, useArchive } from './Archive'
import { ChatBeside } from './ChatBeside'
import { NOTHING, type MenuEntry } from './ChatExtras'
import { ChatFind } from './ChatFind'
import { ChatOutline, OutlineButton, useQuestions } from './ChatOutline'
import { useMannerMenu } from './Manners'
import { useToast } from './ui'
import './document-panel.css'
import './chat-surface.css'

const NONE: UiMessage[] = []

const VIEWS: Record<ViewMode, { name: MessageKey; hint?: MessageKey }> = {
  answers: { name: 'chatView.view.answers', hint: 'chatView.view.answersHint' },
  normal: { name: 'chatView.view.normal' },
  details: { name: 'chatView.view.details', hint: 'chatView.view.detailsHint' },
}

/**
 * What Studio says beside a chat comes a moment after the chat itself and takes room from it. Who is at the end
 * stays there, who reads further up keeps the place, and so does who still has the newest question at the top
 * (`pinnedAt`). `opened`: which chat, and whether it is loaded.
 */
function useStayAtEnd(scroller: React.RefObject<HTMLElement | null>, opened: string, busy: boolean, change: string, pinnedAt: React.RefObject<number | null>) {
  const at = useRef(true)
  // opening a chat shows its end (ChatView)
  useLayoutEffect(() => { at.current = true }, [opened])
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const on = () => {
      const pinned = pinnedAt.current != null && Math.abs(el.scrollTop - pinnedAt.current) < 2
      at.current = !pinned && el.scrollHeight - el.scrollTop - el.clientHeight < 48
    }
    el.addEventListener('scroll', on, { passive: true })
    // an answer that grows takes the end along without a scroll
    const watch = new ResizeObserver(on)
    if (el.firstElementChild) watch.observe(el.firstElementChild)
    return () => {
      el.removeEventListener('scroll', on)
      watch.disconnect()
    }
  }, [scroller, pinnedAt])
  const stay = useEffectEvent(() => {
    const el = scroller.current
    if (!el || busy || !at.current) return
    // the room for the message field follows its height a frame or two later (useDock)
    let left = 4
    let frame = 0
    const down = () => {
      // a search hit or a bookmark is being shown, or the person scrolls
      if (!at.current || el.querySelector('.is-found')) return
      el.scrollTop = el.scrollHeight
      if (--left) frame = requestAnimationFrame(down)
    }
    down()
    return () => cancelAnimationFrame(frame)
  })
  useLayoutEffect(() => stay(), [change])
}

interface Options {
  chats: ChatsApi
  /** The chat area is on the screen. */
  visible: boolean
  phone: boolean
  pane: React.RefObject<HTMLElement | null>
  scroller: React.RefObject<HTMLDivElement | null>
  input: React.RefObject<HTMLTextAreaElement | null>
  /** Name of the unsent message shown now. */
  home: string
  text: string
  setText: (text: string) => void
  /** An answer is being written in this chat. */
  busy: boolean
  /** `scrollTop` with the newest question at the top (ChatView). */
  pinnedAt: React.RefObject<number | null>
  /** A document is open at the side; there is room for one thing beside the chat. */
  panelOpen: boolean
  closePanel: () => void
  editManners: () => void
}

export interface ChatSurface {
  /** For `data-view` of the chat area. */
  view: ViewMode
  /** For the menu in the header. */
  menu: { find: MenuEntry; view: MenuEntry; archive: MenuEntry[] }
  headerButton: ReactNode
  manner: { items: MenuEntry[]; name: string | null }
  /** For the commands after "/". */
  commands: { key: string; label: string; hint?: string; icon: ReactNode; run: () => void }[]
  /** Between the last message and the message field. */
  above: ReactNode
  /** Floating parts and the second chat. */
  overlay: ReactNode
  /** Something stands beside the chat: the header has less room. */
  narrow: boolean
  onInputKey: (e: React.KeyboardEvent<HTMLTextAreaElement>) => boolean
  /** For one answer: buttons in its foot, and what stands below it. */
  answer: (m: UiMessage, last: boolean, more: AnswerMore) => { buttons: ReactNode; below: ReactNode } | null
}

export function useChatSurface({ chats, visible, phone, pane, scroller, input, home, text, setText, busy, pinnedAt, panelOpen, closePanel, editManners }: Options): ChatSurface {
  const t = useT()
  const toast = useToast()
  const { active, activeId, activeSummary, besideId } = chats
  const messages = active?.messages ?? NONE
  const archive = useArchive()

  /* ---------- view ---------- */
  const mode = useViewMode()
  const view = useShownView()
  const nextView = () => {
    const next = VIEW_MODES[(VIEW_MODES.indexOf(mode) + 1) % VIEW_MODES.length]
    setViewMode(next)
    toast(t('chatView.view.now', { view: t(VIEWS[next].name) }))
  }

  /* ---------- search and questions ---------- */
  const questions = useQuestions(scroller, messages)
  const [find, setFind] = useState(0)
  const [outline, setOutline] = useState(false)
  const opener = useRef<HTMLElement | null>(null)
  const remember = () => {
    const at = document.activeElement
    if (at instanceof HTMLElement && at !== document.body && !at.closest('.chat-find, .chat-outline')) opener.current = at
  }
  const back = () => requestAnimationFrame(() => (opener.current?.isConnected ? opener.current : input.current)?.focus({ preventScroll: true }))
  const openFind = () => {
    remember()
    setOutline(false)
    setFind((n) => n + 1)
  }
  const toggleOutline = () => {
    if (outline) return setOutline(false)
    remember()
    setFind(0)
    setOutline(true)
  }
  useEffect(() => {
    setFind(0)
    setOutline(false)
  }, [activeId])

  /* ---------- the second chat ---------- */
  const [choosing, setChoosing] = useState(false)
  const besideOpen = (choosing || !!besideId) && !phone
  const { setBeside } = chats
  const closeBeside = useCallback(() => {
    setChoosing(false)
    setBeside?.(null)
  }, [setBeside])
  const chooseBeside = () => {
    if (phone) return
    setBeside(null)
    setChoosing(true)
  }
  useEffect(() => {
    if (besideId) setChoosing(false)
  }, [besideId])
  // the list on the left opened the chat that stands on the right: they change places
  const before = useRef(activeId)
  useEffect(() => {
    if (activeId && activeId === besideId) setBeside(before.current === activeId ? null : before.current)
    before.current = activeId
  }, [activeId, besideId, setBeside])
  const besideNow = useEffectEvent(() => { if (besideId || choosing) closeBeside() })
  useEffect(() => { if (panelOpen || phone) besideNow() }, [panelOpen, phone])
  const panelNow = useEffectEvent(closePanel)
  useEffect(() => { if (besideOpen) panelNow() }, [besideOpen])

  useChatAction((action) => {
    if (!visible && action.do !== 'beside') return
    if (action.do === 'find' && messages.length) openFind()
    else if (action.do === 'outline' && questions.questions.length && !outline) toggleOutline()
    else if (action.do === 'choose-beside') chooseBeside()
    else if (action.do === 'beside' && !phone) {
      // the open chat itself was meant: it stays, and the list asks for the other one
      if (action.id === activeId) chooseBeside()
      else setBeside(action.id)
    }
  })

  /* ---------- keys ---------- */
  const onKey = useEffectEvent((e: KeyboardEvent) => {
    if (e.defaultPrevented || document.querySelector('dialog[open]')) return
    const act = !messages.length ? (pressed(e, 'chat.view') ? nextView : null)
      : pressed(e, 'chat.find') ? openFind
      : pressed(e, 'chat.previousQuestion') ? () => questions.step(-1)
      : pressed(e, 'chat.nextQuestion') ? () => questions.step(1)
      : pressed(e, 'chat.outline') ? toggleOutline
      : pressed(e, 'chat.view') ? nextView
      : null
    if (!act) return
    e.preventDefault()
    act()
  })
  useEffect(() => {
    if (!visible) return
    const listen = (e: KeyboardEvent) => onKey(e)
    window.addEventListener('keydown', listen)
    return () => window.removeEventListener('keydown', listen)
  }, [visible])

  /* ---------- the message field ---------- */
  const onInputKey = useInputHistory({ home, chat: activeId, temporary: chats.temporary, questions: questions.texts, text, setText })
  const manner = useMannerMenu(chats, visible, editManners)

  /* ---------- beside the chat ---------- */
  const hints = useChatHints(activeId, visible && !!active?.loaded, busy)
  useStayAtEnd(scroller, `${activeId} ${!!active?.loaded}`, busy, JSON.stringify([hints.follow_ups, hints.recap, hints.checks]), pinnedAt)
  const besideRow = chats.chats?.find((c) => c.id === besideId)
  useSeen(visible ? [activeSummary, besideRow].filter((c) => c?.unseen).map((c) => c!.id) : [])
  const take = (question: string) => {
    setText(text.trim() ? `${text.trimEnd()}\n${question}` : question)
    requestAnimationFrame(() => {
      const field = input.current
      field?.focus()
      field?.setSelectionRange(field.value.length, field.value.length)
    })
  }

  const { onTake } = useSteady({ onTake: take })
  const gone = !!active?.deleted
  // the same function as long as nothing around the answers changes: they are memoised
  const answer = useCallback<ChatSurface['answer']>((m, last, more) => {
    if (!activeId || !m.id || m.pending || !m.content || gone) return null
    return {
      buttons: <AnswerButtons chat={activeId} m={m} hints={hints} more={more} last={last} />,
      below: (
        <>
          <CheckNote id={m.id} check={hints.checks[m.id]} hints={hints} />
          {last && !busy && !asksChoice(m.content) && <NextQuestions questions={hints.follow_ups} onTake={onTake} />}
        </>
      ),
    }
  }, [activeId, gone, hints, busy, onTake])

  const icon = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const
  const temporary = !!activeId && chats.temporary
  const archived = !!activeSummary?.archived
  const menu: ChatSurface['menu'] = {
    find: { key: 'find', label: t('chatView.menu.find'), icon: <Search {...icon} />, disabled: !messages.length, onSelect: openFind },
    view: { key: 'view', label: t('chatView.view.title'), hint: mode === 'normal' ? undefined : t(VIEWS[mode].name), icon: <Rows3 {...icon} />, onSelect: NOTHING, items: [
      ...VIEW_MODES.map((m) => ({
        key: `view-${m}`,
        label: t(VIEWS[m].name),
        hint: VIEWS[m].hint && t(VIEWS[m].hint),
        checked: m === mode,
        onSelect: () => setViewMode(m),
      })),
      ...(questions.questions.length ? [{ key: 'outline', separated: true, label: t('chatView.menu.outline'), icon: <ListTree {...icon} />, onSelect: toggleOutline }] : []),
      ...(phone ? [] : [{ key: 'beside', separated: !questions.questions.length, label: t('chatView.menu.beside'), icon: <Columns2 {...icon} />, onSelect: chooseBeside }]),
    ] },
    archive: activeId && !temporary ? [{
      key: 'archive',
      label: t(archived ? 'chatView.menu.unarchive' : 'chatView.menu.archive'),
      name: t(archived ? 'find.unarchiveChat' : 'find.archiveChat'),
      icon: archived ? <ArchiveRestore {...icon} /> : <Archive {...icon} />,
      disabled: !!active?.deleted,
      onSelect: () => void archive(activeId, !archived),
    }] : [],
  }

  return {
    view,
    menu,
    manner,
    commands: manner.items.filter((m) => m.checked === false).map((m) => ({
      key: m.key, label: t('chatView.manner.slash', { name: String(m.label) }), hint: typeof m.hint === 'string' ? m.hint : undefined, icon: <MessageSquareText {...icon} />, run: m.onSelect,
    })),
    onInputKey,
    narrow: besideOpen,
    headerButton: !phone && questions.questions.length > 1 ? <OutlineButton open={outline} onToggle={toggleOutline} /> : null,
    above: (
      <>
        {archived && activeId && !active?.deleted && <ArchivedNote chat={activeId} />}
        {hints.recap?.text && !busy && <RecapNote text={hints.recap.text} onClose={hints.hideRecap} />}
      </>
    ),
    overlay: (
      <>
        {find > 0 && !!messages.length && <ChatFind scroller={scroller} messages={messages} seq={find} onClose={() => { setFind(0); back() }} />}
        {outline && <ChatOutline questions={questions} onClose={(picked) => { setOutline(false); if (!picked) back() }} />}
        <ChatBeside chats={chats} open={besideOpen} pane={pane} focusAfter={input} onClose={closeBeside} />
      </>
    ),
    answer,
  }
}
