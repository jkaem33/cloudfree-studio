/**
 * Side questions (chat_flow.py): answered with the open chat in mind, kept nowhere. They live on this page only, per
 * chat. While an answer runs in the chat, a side question waits and goes out before the next queued message.
 */
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { chunkText, detailText, postStream } from '../api/sse'
import { t } from '../i18n'
import { createTextBatcher } from './chatStream'
import { errorText } from './studio'

export interface AsideTurn {
  question: string
  quote: string | null
  answer: string
  state: 'waiting' | 'running' | 'done' | 'failed'
  error?: string
}
export interface Aside {
  /** The passage the next question is about. */
  quote: string | null
  turns: AsideTurn[]
}

const NEW: Aside = { quote: null, turns: [] }

/** `free`: no answer is being written in this chat, and the server can be reached. */
export function useAside(chatId: string | null, free: boolean) {
  const [all, setAll] = useState<Record<string, Aside>>({})
  /** One at a time, in whichever chat; the next one starts when it ends. */
  const ctrl = useRef<{ chat: string; stop: AbortController } | null>(null)
  const [ended, setEnded] = useState(0)
  const open = chatId ? all[chatId] ?? null : null
  const last = open?.turns.at(-1)

  const change = (chat: string, fn: (a: Aside) => Aside) => setAll((now) => (now[chat] ? { ...now, [chat]: fn(now[chat]) } : now))
  const patch = (chat: string, more: (turn: AsideTurn) => Partial<AsideTurn>) =>
    change(chat, (a) => ({ ...a, turns: a.turns.map((turn, i) => (i === a.turns.length - 1 ? { ...turn, ...more(turn) } : turn)) }))

  const run = useEffectEvent(async () => {
    if (!chatId || !open || !last || last.state !== 'waiting' || !free || ctrl.current) return
    const mine = new AbortController()
    const chat = chatId
    ctrl.current = { chat, stop: mine }
    const earlier = open.turns.slice(0, -1).filter((a) => a.answer).map(({ question, answer }) => ({ question, answer }))
    patch(chat, () => ({ state: 'running' }))
    const batcher = createTextBatcher((d) => patch(chat, (turn) => ({ answer: turn.answer + d.content })))
    let error: string | null = null
    try {
      await postStream(`/api/chats/${encodeURIComponent(chat)}/aside`, { question: last.question, quote: last.quote, earlier }, (ev) => {
        if (ev.event === 'token') batcher.push('content', chunkText(ev.data))
        else if (ev.event === 'error') error = detailText(ev.data, t('flow.aside.empty'))
      }, mine.signal)
    } catch (err) {
      if (!mine.signal.aborted) error = errorText(err)
    } finally {
      batcher.flush()
      ctrl.current = null
      setEnded((n) => n + 1)
    }
    patch(chat, (turn) => {
      const nothing = !turn.answer.trim()
      const why = error ?? (nothing ? t('flow.aside.empty') : undefined)
      return why && !mine.signal.aborted ? { state: 'failed', error: why } : { state: 'done' }
    })
  })
  useEffect(() => void run(), [chatId, free, last?.state, ended])
  // leaving the page stops it; another chat does not
  useEffect(() => () => ctrl.current?.stop.abort(), [])
  const halt = () => { if (ctrl.current?.chat === chatId) ctrl.current.stop.abort() }

  return {
    open,
    /** It waits or runs: the queue of the chat stays behind it. */
    busy: last?.state === 'waiting' || last?.state === 'running',
    start: (quote: string | null = null) => chatId && setAll((now) => ({ ...now, [chatId]: { ...(now[chatId] ?? NEW), quote } })),
    ask: (question: string) => chatId && change(chatId, (a) => ({ quote: null, turns: [...a.turns, { question, quote: a.quote, answer: '', state: 'waiting' }] })),
    dropQuote: () => chatId && change(chatId, (a) => ({ ...a, quote: null })),
    stop: () => {
      halt()
      if (chatId) patch(chatId, (turn) => (turn.state === 'waiting' ? { state: 'done' } : {}))
    },
    close: () => {
      if (!chatId) return
      halt()
      setAll(({ [chatId]: _, ...rest }) => rest)
    },
  }
}
export type AsideApi = ReturnType<typeof useAside>
