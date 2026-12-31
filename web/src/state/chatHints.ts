/**
 * What the server says beside the open chat (chat_hints.py): next questions, where things stood after a
 * break, and "What am I missing?". None of it belongs to the messages, so it has its own small state.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { chatViewApi, type ChatHints } from '../api/chatView'
import { CHAT_EVENT } from './studio'

const NONE: ChatHints = { follow_ups: [], recap: null, checks: {} }
/** The server decides when a break was long enough; asking it more often is pointless. */
const AGAIN_MS = 60 * 60 * 1000

export interface HintsApi extends ChatHints {
  hideRecap: () => void
  /** Rejects when the server refuses it (another answer is running). */
  check: (message: string) => Promise<void>
  dropCheck: (message: string) => void
}

/** `looking`: the chat is on the screen and loaded. `busy`: an answer is being written in it. */
export function useChatHints(chat: string | null, looking: boolean, busy: boolean): HintsApi {
  const [known, setKnown] = useState<Record<string, ChatHints>>({})
  const put = useCallback((id: string, change: (now: ChatHints) => ChatHints) => {
    setKnown((all) => ({ ...all, [id]: change(all[id] ?? NONE) }))
  }, [])
  const chatRef = useRef(chat)
  chatRef.current = chat
  const lookedAt = useRef(0)

  const load = useCallback(async (id: string, ask: (id: string) => Promise<ChatHints> = chatViewApi.hints) => {
    try {
      const hints = await ask(id)
      put(id, () => ({ ...NONE, ...hints }))
    } catch {
      // nothing to say then; the chat itself works
    }
  }, [put])

  // opened, or back after a while
  const open = !!chat && looking && !busy
  useEffect(() => {
    if (!chat || !open) return
    const ask = () => {
      lookedAt.current = Date.now()
      void load(chat, chatViewApi.opened)
    }
    ask()
    const back = () => {
      if (document.visibilityState !== 'visible') lookedAt.current = Date.now()
      else if (Date.now() - lookedAt.current >= AGAIN_MS) ask()
    }
    document.addEventListener('visibilitychange', back)
    return () => document.removeEventListener('visibilitychange', back)
  }, [chat, open, load])

  // a new question makes the old ones and the recap pointless
  useEffect(() => {
    if (chat && busy) put(chat, (now) => ({ ...now, follow_ups: [], recap: null }))
  }, [chat, busy, put])

  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ id?: unknown; hints?: unknown; missed?: unknown }>).detail
      const id = chatRef.current
      if (id && (d?.missed || (d?.hints === true && d.id === id))) void load(id)
    }
    window.addEventListener(CHAT_EVENT, on)
    return () => window.removeEventListener(CHAT_EVENT, on)
  }, [load])

  const hideRecap = useCallback(() => {
    if (!chat) return
    put(chat, (now) => ({ ...now, recap: null }))
    chatViewApi.hideRecap(chat).catch(() => {})
  }, [chat, put])

  const check = useCallback(async (message: string) => {
    if (!chat) return
    const drop = (now: ChatHints) => ({ ...now, checks: Object.fromEntries(Object.entries(now.checks).filter(([id]) => id !== message)) })
    put(chat, (now) => ({ ...now, checks: { ...now.checks, [message]: { state: 'running' } } }))
    try {
      const hints = await chatViewApi.check(chat, message)
      put(chat, () => ({ ...NONE, ...hints }))
    } catch (err) {
      put(chat, drop)
      throw err
    }
  }, [chat, put])

  const dropCheck = useCallback((message: string) => {
    if (!chat) return
    put(chat, (now) => ({ ...now, checks: Object.fromEntries(Object.entries(now.checks).filter(([id]) => id !== message)) }))
    chatViewApi.dropCheck(chat, message).catch(() => {})
  }, [chat, put])

  const shown = (chat && known[chat]) || NONE
  return useMemo(() => ({ ...shown, hideRecap, check, dropCheck }), [shown, hideRecap, check, dropCheck])
}
