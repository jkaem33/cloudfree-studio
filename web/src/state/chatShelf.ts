/** Archive, unseen answers and bookmarks as the page knows them; the server tells every window (SSE "chat"). */
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { chatViewApi } from '../api/chatView'
import type { ChatMessage, ChatSummary } from '../api/types'
import { CHAT_EVENT } from './studio'

interface ShelfNews {
  id?: unknown
  unseen?: unknown
  archived?: unknown
  /** So many chats at once: the list says which. */
  archived_many?: unknown
  /** Chats taken over from another app (chat_import_api.py). */
  imported?: unknown
  bookmark?: { message_id?: unknown; at?: unknown } | null
}

const tell = (detail: object) => window.dispatchEvent(new CustomEvent(CHAT_EVENT, { detail }))

/** Follows `unseen` and `archived` in the chat list. */
export function useShelfNews(change: (fn: (list: ChatSummary[]) => ChatSummary[]) => void, reload: () => unknown) {
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<ShelfNews>).detail
      if (typeof d?.archived_many === 'number' || typeof d?.imported === 'number') return void reload()
      if (typeof d?.id !== 'string') return
      const news = {
        ...(typeof d.unseen === 'boolean' ? { unseen: d.unseen } : {}),
        ...(typeof d.archived === 'boolean' ? { archived: d.archived } : {}),
      }
      if (Object.keys(news).length) change((list) => list.map((c) => (c.id === d.id ? { ...c, ...news } : c)))
    }
    window.addEventListener(CHAT_EVENT, on)
    return () => window.removeEventListener(CHAT_EVENT, on)
  }, [change, reload])
}

/** The list follows at once; the server's own news says the same again. */
export async function setArchived(id: string, archived: boolean) {
  tell({ id, archived })
  try {
    await chatViewApi.archive(id, archived)
  } catch (err) {
    tell({ id, archived: !archived })
    throw err
  }
}

/** Reports the chats somebody looks at: `ids` whose row says `unseen`, once this window is in front. */
export function useSeen(ids: string[]) {
  const wanted = ids.join(' ')
  useEffect(() => {
    if (!wanted) return
    const look = () => {
      if (document.visibilityState !== 'visible' || !document.hasFocus()) return
      for (const id of wanted.split(' ')) {
        tell({ id, unseen: false })
        // not heard: the dot is back with the next list
        chatViewApi.seen(id).catch(() => {})
      }
    }
    look()
    window.addEventListener('focus', look)
    document.addEventListener('visibilitychange', look)
    return () => {
      window.removeEventListener('focus', look)
      document.removeEventListener('visibilitychange', look)
    }
  }, [wanted])
}

/* ---------- bookmarks ---------- */

/** What changed since a chat was loaded: message id -> time of the bookmark, null without one. */
const changed = new Map<string, string | null>()
const listeners = new Set<() => void>()
let version = 0
const put = (message: string, at: string | null) => {
  changed.set(message, at)
  version++
  for (const listener of listeners) listener()
}
const onNews = (e: Event) => {
  const mark = (e as CustomEvent<ShelfNews>).detail?.bookmark
  if (typeof mark?.message_id === 'string') put(mark.message_id, typeof mark.at === 'string' ? mark.at : null)
}
function subscribe(listener: () => void) {
  if (!listeners.size) window.addEventListener(CHAT_EVENT, onNews)
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
    if (!listeners.size) window.removeEventListener(CHAT_EVENT, onNews)
  }
}

/** Goes up with every bookmark set or taken away, in any window. */
export const useBookmarkVersion = () => useSyncExternalStore(subscribe, () => version)

export async function setBookmark(chat: string, message: string, on: boolean) {
  const before = changed.get(message)
  put(message, on ? new Date().toISOString() : null)
  try {
    put(message, (await chatViewApi.bookmark(chat, message, on)).bookmarked_at)
  } catch (err) {
    put(message, before ?? (on ? null : new Date().toISOString()))
    throw err
  }
}

/** Is this answer bookmarked, and the switch for it. */
export function useBookmark(chat: string | null | undefined, m: Pick<ChatMessage, 'id' | 'bookmarked_at'>): [boolean, () => Promise<boolean>] {
  useBookmarkVersion()
  const id = m.id
  const on = !!(id && changed.has(id) ? changed.get(id) : m.bookmarked_at)
  const toggle = useCallback(async () => {
    if (chat && id) await setBookmark(chat, id, !on)
    return !on
  }, [chat, id, on])
  return [on, toggle]
}
