/**
 * Working in the open chat: messages that wait for the running answer, side questions, condensing, marked text,
 * and an answer by another model. ChatView only places the pieces (like useChatSurface).
 */
import { useCallback, useEffect, useEffectEvent, useMemo, useState, type ReactNode } from 'react'
import { FoldVertical, MessageCircleQuestion, RotateCw, SquarePen } from 'lucide-react'
import { TEMPORARY_DRAFT, addQuoted, chatDraft, setDraft } from '../lib/drafts'
import { pressed } from '../lib/shortcuts'
import { useSteady } from '../lib/steady'
import { useAside } from '../state/aside'
import type { ChatsApi, UiMessage } from '../state/chats'
import { useCondense } from '../state/condense'
import { useModelList } from '../state/models'
import { queued, useQueue } from '../state/queue'
import { useT } from '../i18n'
import type { MenuEntry } from './ChatExtras'
import { ChatQueue } from './ChatQueue'
import { CondenseProgress, CondensedCard } from './Condensed'
import { SelectionBar } from './SelectionBar'
import { SideQuestion } from './SideQuestion'
import { useToast } from './ui'

const NONE: UiMessage[] = []
const QUOTE_MOST = 6_000
const icon = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const

/** Text as a quote, with an empty line below it for the own words. */
export const quoted = (text: string, most = QUOTE_MOST) => {
  const short = text.trim().length > most ? `${text.trim().slice(0, most)} …` : text.trim()
  return `${short.split('\n').map((line) => (line.trim() ? `> ${line}` : '>')).join('\n')}\n\n`
}

export function useChatFlow({ chats, visible, offline, busy, input, scroller, text, setText, onSend, onRemoved, onNewChat, regenerate, copying, say, onCondensed }: {
  chats: ChatsApi
  visible: boolean
  offline: boolean
  /** An answer is being written in this chat, here or in another window. */
  busy: boolean
  input: React.RefObject<HTMLTextAreaElement | null>
  scroller: React.RefObject<HTMLDivElement | null>
  text: string
  setText: (text: string) => void
  /** Right before a waiting message of the open chat goes out. */
  onSend: () => void
  /** A waiting message of the open chat was taken back. */
  onRemoved: () => void
  onNewChat: () => void
  regenerate: (model?: string) => void
  /** For screen readers. */
  say: (text: string) => void
  /** The card of the condensed part stands in the chat now. */
  onCondensed: () => void
  /** Text may be taken out of answers (not in Enterprise). */
  copying: boolean
}) {
  const t = useT()
  const toast = useToast()
  const { active, activeId, stream } = chats
  const messages = active?.messages ?? NONE
  const settled = !!activeId && !!active?.loaded && !active.deleted
  const answers = messages.some((m) => m.role === 'assistant' && !m.pending && m.content)

  const aside = useAside(activeId, settled && !busy && !offline)
  const [asideSeq, setAsideSeq] = useState(0)
  const condense = useCondense(chats, () => {
    onCondensed()
    say(t('flow.condense.done'))
  })
  const queue = useQueue(chats, offline || aside.busy || condense.busy, onSend)

  const askAside = (quote: string | null = null) => {
    if (!answers) return
    aside.start(quote)
    setAsideSeq((n) => n + 1)
  }
  const focusEnd = () => requestAnimationFrame(() => {
    const field = input.current
    field?.focus()
    field?.setSelectionRange(field.value.length, field.value.length)
  })
  const quote = (words: string) => {
    setText(text.trim() ? `${text.trimEnd()}\n\n${quoted(words)}` : quoted(words))
    focusEnd()
  }
  /** A new chat with this as a quote. What a temporary chat holds stays in a temporary one. */
  const ownChat = (words: string, question = '') => {
    const { persona_id: persona, persona_style: style } = active?.meta ?? {}
    const temporary = !!activeId && chats.temporary
    onNewChat()
    if (temporary) chats.setDraftTemporary(true)
    const draft = temporary ? TEMPORARY_DRAFT : chatDraft(null)
    if (activeId) addQuoted(draft, [activeId])
    setDraft(draft, (now) => `${now.trim() ? `${now.trimEnd()}\n\n` : ''}${quoted(words)}${question}`)
    chats.setDraftPersona(persona && style ? { id: persona, style, changed: style } : null)
    toast(t('flow.topic.started'))
    focusEnd()
  }

  /* ---------- keys ---------- */
  const onKey = useEffectEvent((e: KeyboardEvent) => {
    if (e.defaultPrevented || !answers || document.querySelector('dialog[open]') || !pressed(e, 'chat.aside')) return
    e.preventDefault()
    askAside()
  })
  useEffect(() => {
    if (!visible) return
    const listen = (e: KeyboardEvent) => onKey(e)
    window.addEventListener('keydown', listen)
    return () => window.removeEventListener('keydown', listen)
  }, [visible])

  /* ---------- condensed parts ---------- */
  const parts = active?.meta.condensed
  const condensed = useMemo(() => {
    const inside = new Set<string>()
    const after = new Map<string, NonNullable<typeof parts>[number]>()
    for (const part of parts ?? []) {
      const from = messages.findIndex((m) => m.id === part.first)
      const to = messages.findIndex((m) => m.id === part.last)
      if (from < 0 || to < from) continue
      for (const m of messages.slice(from, to + 1)) inside.add(m.key)
      after.set(messages[to].key, part)
    }
    return { inside, after }
  }, [parts, messages])
  const canCondense = settled && !busy && !stream && !offline && !condense.busy && !chats.summary?.running && answers
  const { refreshMeta } = chats

  /* ---------- another model ---------- */
  const { list } = useModelList(visible && !offline && (answers || !!messages.at(-1)?.error))
  // memoised, like `more` below: every answer gets them
  const again = useMemo<MenuEntry[]>(() => {
    const others = list?.models.filter((m) => m.roles.includes('chat') && m.verified && m.supported && !m.retired && !m.active
      && m.id !== list.active.chat && m.state === 'installed' && m.requires.every((r) => r.installed)) ?? []
    return others.length ? [
      { key: 'same', label: t('flow.model.again'), icon: <RotateCw {...icon} />, onSelect: () => regenerate() },
      ...others.map((m, i) => ({ key: m.id, label: t('flow.model.with', { name: m.name }), hint: i ? undefined : t('flow.model.hint'),
        icon: <RotateCw {...icon} />, onSelect: () => regenerate(m.id) })),
    ] : []
  }, [list, t, regenerate])

  const does = useSteady({ topic: (m: UiMessage) => ownChat(m.content), condense: (range: Parameters<typeof condense.start>[0]) => void condense.start(range) })
  /** For the menu of an answer. */
  const more = useCallback((m: UiMessage, place: 'first' | 'last' | null, inside: boolean): { topic: MenuEntry; condense: MenuEntry[] } => ({
    topic: { key: 'topic', label: t('flow.topic.menu'), hint: t('flow.topic.menuHint'), icon: <SquarePen {...icon} />, onSelect: () => does.topic(m) },
    condense: m.id && !inside && place !== 'last' ? [
      { key: 'upto', label: t('flow.condense.upTo'), icon: <FoldVertical {...icon} />, disabled: !canCondense, onSelect: () => does.condense({ last: m.id }) },
      ...(place === 'first' ? [] : [{ key: 'from', label: t('flow.condense.from'), icon: <FoldVertical {...icon} />, disabled: !canCondense, onSelect: () => does.condense({ first: m.id }) }]),
    ] : [],
  }), [t, canCondense, does])

  const asideEntry = { key: 'aside', label: t('flow.aside.open'), hint: t('flow.aside.openHint'), icon: <MessageCircleQuestion {...icon} /> }
  const condenseEntry = { key: 'condense', label: t('flow.condense.menu'), hint: t('flow.condense.menuHint'), icon: <FoldVertical {...icon} /> }
  const above: ReactNode = (
    <>
      {activeId && <ChatQueue key={`q-${activeId}`} chat={activeId} busy={busy} onNow={(id) => void queue.steer(activeId, id).catch(() => {})} onRemoved={onRemoved} />}
      {condense.run && <CondenseProgress run={condense.run} onCancel={condense.cancel} onRetry={() => void condense.start(condense.run?.range)} />}
      <SideQuestion key={`a-${activeId}`} aside={aside} seq={asideSeq}
        onOwnChat={(question, answer) => ownChat(answer, `${question}\n`)}
        onToField={(answer) => { setText(text.trim() ? `${text.trimEnd()}\n\n${answer}` : answer); focusEnd() }} />
    </>
  )
  return {
    above,
    /** The message just put first does not wait: the running answer stops for it. */
    steer: () => { const first = queued(activeId)[0]; if (activeId && first) void queue.steer(activeId, first.id).catch(() => {}) },
    /** Something runs that a new message has to wait for. */
    condensing: condense.busy,
    condense: canCondense ? () => void condense.start() : null,
    /** For the menu in the header. */
    condenseMenu: { ...condenseEntry, disabled: !canCondense, onSelect: () => void condense.start() } satisfies MenuEntry,
    plus: answers ? [{ ...asideEntry, onSelect: () => askAside() }] : [],
    slash: answers ? [
      { ...asideEntry, run: () => askAside() },
      ...(canCondense ? [{ ...condenseEntry, run: () => void condense.start() }] : []),
    ] : [],
    overlay: visible && copying && settled ? <SelectionBar scroller={scroller} onQuote={quote} onAside={answers ? askAside : null} onChat={(words) => ownChat(words)} /> : null,
    again,
    more,
    isCondensed: (m: UiMessage) => condensed.inside.has(m.key),
    /** After a message: the card of the part that ends with it. */
    card: (m: UiMessage) => {
      const part = condensed.after.get(m.key)
      return part && activeId ? <CondensedCard key={part.id} chat={activeId} part={part} disabled={busy || offline} onChanged={() => void refreshMeta(activeId)} /> : null
    },
  }
}
