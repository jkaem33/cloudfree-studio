/**
 * Messages written while an answer is running. They wait in their chat and go out one after another.
 *
 * They are stored like an unsent message (localStorage), so that nothing typed is lost; those of a temporary chat stay
 * on this page. Only the window in which a message was kept sends it: after a reload it waits until the person says so.
 * A message leaves the store before it is sent, under a lock, so two windows never send the same one.
 */
import { useEffect, useEffectEvent, useRef, useSyncExternalStore } from 'react'
import { t } from '../i18n'
import { chatDraft, setDraft, staysHere } from '../lib/drafts'
import { BusyError, type ChatsApi, type SendMode } from './chats'
import { errorText } from './studio'

type Message = Extract<SendMode, { kind: 'message' }>
export interface Queued {
  id: string
  text: string
  /** Attachments, sources and switches as they were when it was written. */
  mode: Omit<Message, 'kind' | 'created' | 'chatId'>
}
export type Held = { why: 'stopped' | 'failed' | 'reload' } | { why: 'refused'; error: string }

export const QUEUE_KEY = 'studio.queue.v1'
export const QUEUE_MAX = 10
const LOCK = 'studio-queue'

/** Chats of this page only (temporary ones, or a browser that stores nothing). */
const onPage = new Map<string, Queued[]>()
/** Messages kept in this window: only they go out by themselves. */
const mine = new Set<string>()
const held = new Map<string, Held>()
/** The message being changed in the list does not go out meanwhile. */
const editing = new Set<string>()
const listeners = new Set<() => void>()
let version = 0

function changed() {
  version++
  for (const l of listeners) l()
}

function stored(): Record<string, Queued[]> {
  try {
    const data = JSON.parse(localStorage.getItem(QUEUE_KEY) ?? '{}') as Record<string, unknown> | null
    return Object.fromEntries(Object.entries(data ?? {}).filter((e): e is [string, Queued[]] => Array.isArray(e[1])
      && e[1].every((q) => q && typeof q.id === 'string' && typeof q.text === 'string' && typeof q.mode === 'object')))
  } catch {
    return {}
  }
}

export const queued = (chat: string | null): Queued[] => (chat ? (onPage.get(chat) ?? stored()[chat] ?? []) : [])

function store(chat: string, list: Queued[]) {
  const all = stored()
  if (list.length) all[chat] = list
  else delete all[chat]
  if (Object.keys(all).length) localStorage.setItem(QUEUE_KEY, JSON.stringify(all))
  else localStorage.removeItem(QUEUE_KEY)
}

function write(chat: string, list: Queued[]) {
  // the server keeps these files as long as they are named here (`drafted_ids` in workspace_state.py)
  for (const kind of ['documents', 'images'] as const) {
    const files = list.flatMap((q) => (q.mode[kind] ?? []).map(({ id }) => ({ id })))
    setDraft(`queue.${kind}.${chatDraft(chat)}`, files.length ? JSON.stringify(files) : '')
  }
  if (staysHere(chatDraft(chat)) || onPage.has(chat)) {
    if (list.length) onPage.set(chat, list)
    else onPage.delete(chat)
  } else {
    try {
      store(chat, list)
    } catch {
      if (list.length) onPage.set(chat, list) // the browser's store is full or blocked
      try {
        store(chat, []) // what it still held would go out a second time
      } catch {
        /* blocked: it holds nothing */
      }
    }
  }
  if (!list.length) held.delete(chat)
  changed()
}

/** False: enough messages wait already. */
export function enqueue(chat: string, text: string, mode: Queued['mode'], first = false): boolean {
  const list = queued(chat)
  if (list.length >= QUEUE_MAX) return false
  const item: Queued = { id: crypto.randomUUID(), text, mode }
  mine.add(item.id)
  write(chat, first ? [item, ...list] : [...list, item])
  return true
}
export const dropQueued = (chat: string, id: string) => write(chat, queued(chat).filter((q) => q.id !== id))
export const changeQueued = (chat: string, id: string, text: string) => write(chat, queued(chat).map((q) => (q.id === id ? { ...q, text } : q)))
export function editQueued(id: string, on: boolean) {
  if (on) editing.add(id)
  else editing.delete(id)
  changed()
}

/** The messages of deleted chats go with them; `exists` answers from a list that was just loaded. */
export function forgetQueues(exists: (chat: string) => boolean) {
  for (const chat of new Set([...onPage.keys(), ...Object.keys(stored())])) if (!exists(chat)) write(chat, [])
}

/** Takes the messages of a chat that is being deleted; the answer puts them back ("Undo"). They wait for the person then. */
export function leaveQueue(chat: string): () => void {
  const list = queued(chat)
  const why = held.get(chat) ?? { why: 'stopped' }
  write(chat, [])
  return () => {
    if (list.length) write(chat, list)
    hold(chat, why)
  }
}

/** Why nothing goes out in this chat right now, although messages wait. */
export function heldIn(chat: string | null): Held | null {
  if (!chat) return null
  const why = held.get(chat)
  if (why) return why
  const next = queued(chat)[0]
  return next && !mine.has(next.id) ? { why: 'reload' } : null
}
const hold = (chat: string, why: Held) => {
  if (!queued(chat).length) return
  held.set(chat, why)
  changed()
}
/** "Go on sending", also for messages of an earlier page. `first`: this one goes out first. */
export function release(chat: string, first?: string) {
  held.delete(chat)
  const list = queued(chat)
  for (const q of list) mine.add(q.id)
  const at = list.findIndex((q) => q.id === first)
  if (at > 0) write(chat, [list[at], ...list.filter((q) => q.id !== first)])
  else changed()
}

/** Takes the next message out of the store; null if another window was faster. */
async function take(chat: string): Promise<Queued | null> {
  const now = () => {
    const next = queued(chat)[0]
    if (!next || !mine.has(next.id) || editing.has(next.id)) return null
    write(chat, queued(chat).slice(1))
    return next
  }
  return navigator.locks ? navigator.locks.request(LOCK, now) : now()
}

function subscribe(l: () => void) {
  listeners.add(l)
  const other = (e: StorageEvent) => (e.key === QUEUE_KEY || e.key === null) && changed()
  window.addEventListener('storage', other)
  return () => {
    listeners.delete(l)
    window.removeEventListener('storage', other)
  }
}
export const useQueueVersion = () => useSyncExternalStore(subscribe, () => version)

/** For tests: forget what this page knows. */
export function resetQueue() {
  onPage.clear()
  mine.clear()
  held.clear()
  editing.clear()
  changed()
}

/**
 * Sends what waits: the open chat first, then the others. `blocked`: not now (offline, a side question comes first,
 * the chat is being condensed). `onSend` runs right before a message of the open chat goes out.
 */
export function useQueue(chats: ChatsApi, blocked: boolean, onSend: () => void) {
  const now = useQueueVersion()
  const sending = useRef(false)
  /** The answer was stopped for a waiting message ("Send now"), not to pause. */
  const steering = useRef<string | null>(null)
  const running = useRef<string | null>(null)
  const { stream, outcome, activeId } = chats
  const streamChat = stream?.chatId ?? null

  const pump = useEffectEvent(async () => {
    // an answer that ended badly, or by the person's hand, holds what waits behind it
    const ended = running.current
    running.current = streamChat
    if (ended && !streamChat) {
      if (steering.current === ended) steering.current = null
      // a refused message says why itself
      else if (outcome === 'stopped' || (outcome === 'failed' && held.get(ended)?.why !== 'refused')) hold(ended, { why: outcome })
    }
    if (blocked || stream || sending.current) return
    const waiting = [...new Set([activeId, ...onPage.keys(), ...Object.keys(stored())])]
      .find((id): id is string => !!id && !!queued(id).length && !heldIn(id) && !editing.has(queued(id)[0].id) && !chats.remoteIn(id)
        && chats.chats.some((c) => c.id === id))
    if (!waiting) return
    sending.current = true
    try {
      const next = await take(waiting)
      if (!next) return
      const back = (why: Held) => {
        if (enqueueBack(waiting, next)) hold(waiting, why)
      }
      try {
        if (waiting === activeId) onSend()
        if (!(await chats.send(next.text, { ...next.mode, kind: 'message', chatId: waiting }))) back({ why: 'stopped' })
      } catch (err) {
        back(err instanceof BusyError ? { why: 'refused', error: err.message } : { why: 'refused', error: errorText(err) })
      }
    } finally {
      sending.current = false
      changed()
    }
  })
  const remote = chats.active?.remote
  useEffect(() => void pump(), [now, streamChat, blocked, activeId, remote, chats.chatsLoaded])

  return {
    /** "Send now": the running answer stops, and this message goes out at once. */
    steer: async (chat: string, id: string) => {
      release(chat, id)
      if (streamChat !== chat && !chats.remoteIn(chat)) return
      // an answer this page only follows does not end here: a later Stop would count as this one
      if (streamChat === chat) steering.current = chat
      await chats.stop()
    },
  }
}

const enqueueBack = (chat: string, item: Queued): boolean => {
  mine.add(item.id)
  write(chat, [item, ...queued(chat)])
  return true
}

/** "and 2 attachments", or null. */
export function attachmentsOf(q: Queued): string | null {
  const n = (q.mode.documents?.length ?? 0) + (q.mode.images?.length ?? 0) + (q.mode.sources?.length ?? 0)
  return n ? t('flow.queue.more', { count: n }) : null
}
