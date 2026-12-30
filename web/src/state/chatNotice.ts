/** A notification of the computer when an answer in the chat is ready and nobody sees it. */
import { useEffect, useRef } from 'react'
import { notifyChat, studioInBackground } from '../lib/notify'
import { t } from '../i18n'
import { CHAT_EVENT } from './studio'

/** A window that shows the chat reports it as seen first: only then nobody is told. */
const WAIT_MS = 900

/**
 * `shows`: is this chat on the screen of this window? The text says neither which chat it is nor what it is
 * about: a title is often the first question, and macOS keeps notifications in its history.
 */
export function useChatNotice(shows: (chat: string) => boolean, open: (chat: string) => void) {
  const now = useRef({ shows, open })
  now.current = { shows, open }
  useEffect(() => {
    const waiting = new Map<string, number>()
    const forget = (id: string) => {
      window.clearTimeout(waiting.get(id))
      waiting.delete(id)
    }
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ id?: unknown; unseen?: unknown; failed?: unknown }>).detail
      if (typeof d?.id !== 'string' || typeof d.unseen !== 'boolean') return
      const id = d.id
      forget(id)
      if (!d.unseen) return
      const failed = d.failed === true
      waiting.set(id, window.setTimeout(() => {
        waiting.delete(id)
        if (!studioInBackground() && now.current.shows(id)) return
        notifyChat(failed ? t('chatView.notify.failed') : t('chatView.notify.ready'), t('chatView.notify.body'), {
          tag: `chat-${id}`,
          onOpen: () => now.current.open(id),
        })
      }, WAIT_MS))
    }
    window.addEventListener(CHAT_EVENT, on)
    return () => {
      window.removeEventListener(CHAT_EVENT, on)
      for (const id of [...waiting.keys()]) forget(id)
    }
  }, [])
}
