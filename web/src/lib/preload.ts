import { useCallback, useEffect, useRef } from 'react'
import { api } from '../api/client'

const AFTER_TYPING = 300
/** Unused, the server frees the model again after 3 minutes: whoever still types after 2 keeps it. */
const AGAIN = 120_000

interface Message {
  /** Name of the unsent message (drafts.ts). */
  draft: string
  chatId: string | null
  text: string
  /** How many are attached. */
  pictures: number
  documents: number
  /** A search in the person's folders comes before the answer. */
  knowledge: boolean
  /** Nothing can be sent now, or an answer runs. */
  blocked: boolean
}

/**
 * Asks Studio to load the chat model while the person still writes the question. Returns what to call when
 * they type. Only typing and attaching ask for it, not opening a chat with an unsent message. The server
 * decides; without it the question loads the model as always, so a failure stays silent.
 */
export function usePreload({ draft, chatId, text, pictures, documents, knowledge, blocked }: Message) {
  // sent or deleted meanwhile: nothing to load for
  const empty = !text.trim() && !pictures && !documents
  const idle = blocked || empty
  const message = useRef({ draft, chatId, pictures, documents, knowledge, idle })
  const asked = useRef({ for: '', at: 0 })
  const timer = useRef<number>(undefined)

  const cancel = useCallback(() => {
    window.clearTimeout(timer.current)
    timer.current = undefined
  }, [])
  const ask = useCallback(() => {
    cancel()
    const now = message.current
    const images = now.pictures > 0
    const what = `${now.draft} ${images} ${now.knowledge}`
    if (now.idle || (asked.current.for === what && Date.now() - asked.current.at < AGAIN)) return
    asked.current = { for: what, at: Date.now() }
    api.preloadLlm(now.chatId, images, now.knowledge).catch(() => {})
  }, [cancel])

  useEffect(() => {
    const before = message.current
    message.current = { draft, chatId, pictures, documents, knowledge, idle }
    // The next message asks again: the model may be gone by then, and new chats share one name
    if (empty) asked.current = { for: '', at: 0 }
    if (before.draft === draft && (pictures > before.pictures || documents > before.documents)) ask()
  }, [draft, chatId, pictures, documents, knowledge, empty, idle, ask])
  useEffect(() => cancel, [draft, cancel])

  return useCallback(() => {
    timer.current ??= window.setTimeout(ask, AFTER_TYPING)
  }, [ask])
}
