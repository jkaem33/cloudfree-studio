import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, OfflineError } from '../api/client'
import { chunkText, detailText, postStream } from '../api/sse'
import type { Chat, ChatMessage, ChatSummary, MessageStats } from '../api/types'
import { errorText } from './studio'
import { dateValue } from '../lib/format'

export interface UiMessage extends ChatMessage {
  key: string
  pending?: boolean
  stopped?: boolean
  /** Neutral status under an answer the client no longer streams (the Mac keeps writing). */
  note?: string | null
  /** Seconds Qwen spent thinking ("Gedankengang · 12 s"): measured live, or from the saved stats. */
  thinkingSeconds?: number | null
}

export interface Conversation {
  messages: UiMessage[]
  loading: boolean
  loaded: boolean
  error: string | null
  /** The server is still writing an answer that this client does not stream; polled until done. */
  remote: boolean
}

export const DROP_NOTE = 'Verbindung unterbrochen – Qwen antwortet auf dem Mac weiter.'
export const REMOTE_NOTE = 'Qwen antwortet auf dem Mac …'
export const BUSY_NOTE = 'Qwen antwortet noch in diesem Chat. Senden geht wieder, sobald die Antwort da ist.'

/** Sending was refused because an answer is still being written in this chat (server 409). */
export class BusyError extends Error {
  constructor() {
    super(BUSY_NOTE)
  }
}

const POLL_MS = 3000
const POLL_OFFLINE_MS = 5000
const STOP_FALLBACK_MS = 4000

export type StreamPhase = 'sending' | 'waiting' | 'loading' | 'thinking' | 'writing'

export interface StreamState {
  chatId: string
  phase: StreamPhase
  note: string | null
  waitSeconds: number | null
  /** Date.now() when waitSeconds arrived (the server refreshes it every few seconds). */
  waitAt: number
  stopping: boolean
}

const THINK_KEY = 'studio.thinking.v1'
const ACTIVE_KEY = 'studio.activeChat.v1'

let keySeq = 0
const nextKey = () => `m${++keySeq}`

function toUi(m: ChatMessage): UiMessage {
  const think = m.stats?.thinking_seconds
  return {
    ...m,
    key: m.id ?? nextKey(),
    // saved answers carry the server-measured thinking time, so a reload still says "· 14 s"
    thinkingSeconds: typeof think === 'number' && think > 0 ? Math.max(1, Math.round(think)) : null,
  }
}

const emptyConv = (): Conversation => ({ messages: [], loading: false, loaded: false, error: null, remote: false })

function parseStats(data: unknown): MessageStats | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  const s = (d.stats && typeof d.stats === 'object' ? d.stats : d) as Record<string, unknown>
  const num = (k: string) => (typeof s[k] === 'number' ? (s[k] as number) : undefined)
  const stats: MessageStats = {
    tokens: num('tokens') ?? num('completion_tokens') ?? num('generated_tokens'),
    tokens_per_second: num('tokens_per_second') ?? num('tps') ?? num('tok_s'),
    seconds: num('seconds') ?? num('duration') ?? num('duration_seconds'),
    thinking_seconds: num('thinking_seconds'),
  }
  return stats.tokens == null && stats.tokens_per_second == null && stats.seconds == null ? null : stats
}

/** Same rule as the server (chats.auto_title): one line, at most 48 characters. */
function autoTitle(text: string, limit = 48): string {
  const clean = text.split(/\s+/).filter(Boolean).join(' ')
  if (!clean) return 'Neuer Chat'
  if (clean.length <= limit) return clean
  let cut = clean.slice(0, limit - 1)
  const space = cut.lastIndexOf(' ')
  if (space >= Math.floor(limit / 2)) cut = cut.slice(0, space)
  return cut.replace(/[ ,.;:\-–]+$/, '') + '…'
}

function waitSecondsOf(data: unknown): number | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  for (const k of ['expected_seconds', 'eta_seconds', 'seconds', 'wait_seconds']) {
    if (typeof d[k] === 'number') return d[k] as number
  }
  return null
}

/**
 * @param initialActive chat to open first, from the URL: an id for /chat/:id, null for /chat
 * (a new chat stays new after a reload), undefined for "/" (the last chat from this browser).
 */
export function useChats(enabled: boolean, initialActive?: string | null) {
  const [chats, setChats] = useState<ChatSummary[]>([])
  const [chatsLoaded, setChatsLoaded] = useState(false)
  const [chatsError, setChatsError] = useState<string | null>(null)
  const keepNew = useRef(initialActive === null)
  const [activeId, setActiveId] = useState<string | null>(() => {
    if (initialActive !== undefined) return initialActive
    try {
      return localStorage.getItem(ACTIVE_KEY)
    } catch {
      return null
    }
  })
  const [conversations, setConversations] = useState<Record<string, Conversation>>({})
  const [stream, setStream] = useState<StreamState | null>(null)
  const [thinking, setThinkingState] = useState<boolean>(() => {
    try {
      return localStorage.getItem(THINK_KEY) === '1'
    } catch {
      return false
    }
  })
  const abortRef = useRef<AbortController | null>(null)
  const streamRef = useRef<StreamState | null>(null)
  streamRef.current = stream
  /** Timer of the Stop fallback (abort the fetch if the server does not end the stream). */
  const stopTimer = useRef<number | undefined>(undefined)
  /** Stop arrived before the server had registered the answer: send it again on the first event. */
  const stopRetry = useRef<AbortController | null>(null)
  /** Chats whose answer the server is still writing without a live stream here. */
  const remoteChats = useRef(new Set<string>())
  const pollTimers = useRef<Record<string, number>>({})
  const syncRef = useRef<(id: string, showLoading?: boolean) => Promise<void>>(async () => {})

  const setThinking = useCallback((v: boolean) => {
    setThinkingState(v)
    try {
      localStorage.setItem(THINK_KEY, v ? '1' : '0')
    } catch {
      /* ignore */
    }
  }, [])

  const rememberActive = useCallback((id: string | null) => {
    setActiveId(id)
    try {
      if (id) localStorage.setItem(ACTIVE_KEY, id)
      else localStorage.removeItem(ACTIVE_KEY)
    } catch {
      /* ignore */
    }
  }, [])

  const patchConv = useCallback((id: string, fn: (c: Conversation) => Conversation) => {
    setConversations((all) => {
      const cur = all[id] ?? emptyConv()
      return { ...all, [id]: fn(cur) }
    })
  }, [])

  const reloadChats = useCallback(async () => {
    try {
      const list = await api.chats()
      list.sort((a, b) => dateValue(b.updated_at) - dateValue(a.updated_at))
      setChats(list)
      setChatsError(null)
      setChatsLoaded(true)
      return list
    } catch (err) {
      setChatsError(errorText(err))
      return null
    }
  }, [])

  const clearPoll = useCallback((id: string) => {
    window.clearTimeout(pollTimers.current[id])
    delete pollTimers.current[id]
  }, [])

  const schedulePoll = useCallback(
    (id: string, ms: number) => {
      clearPoll(id)
      pollTimers.current[id] = window.setTimeout(() => syncRef.current(id), ms)
    },
    [clearPoll],
  )

  /**
   * Fetch a chat from the server and show it. While the server is still writing an answer
   * (`generating`), show a pending bubble and poll until the saved answer is there.
   */
  const syncConversation = useCallback(
    async (id: string, showLoading = false) => {
      clearPoll(id)
      if (streamRef.current?.chatId === id) return // the live stream is the truth
      if (showLoading) patchConv(id, (c) => ({ ...c, loading: true, error: null }))
      let chat: Chat
      try {
        chat = await api.chat(id)
      } catch (err) {
        const gone = err instanceof ApiError && err.status === 404
        if (remoteChats.current.has(id)) {
          if (gone) remoteChats.current.delete(id)
          else schedulePoll(id, POLL_OFFLINE_MS) // Mac not reachable (yet): keep trying
        }
        patchConv(id, (c) => ({
          ...c,
          loading: false,
          remote: gone ? false : c.remote,
          error: c.loaded ? c.error : errorText(err),
        }))
        return
      }
      if (streamRef.current?.chatId === id) {
        patchConv(id, (c) => ({ ...c, loading: false }))
        return
      }
      const server = (chat.messages ?? []).map(toUi)
      if (chat.generating) {
        remoteChats.current.add(id)
        patchConv(id, (c) => {
          const last = c.messages[c.messages.length - 1]
          // keep a partial answer that was streamed here before the connection broke
          const keep = last && last.role === 'assistant' && last.pending ? last : null
          const pending: UiMessage = keep
            ? { ...keep, error: null, note: keep.note ?? REMOTE_NOTE }
            : { key: nextKey(), role: 'assistant', content: '', thinking: '', pending: true, note: REMOTE_NOTE }
          return { messages: [...server, pending], loading: false, loaded: true, error: null, remote: true }
        })
        schedulePoll(id, POLL_MS)
      } else {
        const wasRemote = remoteChats.current.delete(id)
        patchConv(id, () => ({ messages: server, loading: false, loaded: true, error: null, remote: false }))
        if (wasRemote) reloadChats()
      }
    },
    [clearPoll, schedulePoll, patchConv, reloadChats],
  )
  syncRef.current = syncConversation

  const loadConversation = useCallback((id: string) => syncConversation(id, true), [syncConversation])

  // iPhone unlocked, Safari back in front, Wi-Fi back: check pending answers right away
  useEffect(() => {
    if (!enabled) return
    const kick = () => {
      if (document.visibilityState !== 'visible') return
      for (const id of remoteChats.current) syncRef.current(id)
    }
    document.addEventListener('visibilitychange', kick)
    window.addEventListener('online', kick)
    return () => {
      document.removeEventListener('visibilitychange', kick)
      window.removeEventListener('online', kick)
    }
  }, [enabled])

  useEffect(() => {
    const timers = pollTimers.current
    return () => {
      for (const t of Object.values(timers)) window.clearTimeout(t)
      window.clearTimeout(stopTimer.current)
    }
  }, [])

  // initial list
  useEffect(() => {
    if (!enabled) return
    reloadChats().then((list) => {
      if (!list) return
      setActiveId((cur) => {
        if (cur && list.some((c) => c.id === cur)) return cur
        if (keepNew.current) return null
        return list[0]?.id ?? null
      })
    })
  }, [enabled, reloadChats])

  // load active conversation on demand
  useEffect(() => {
    if (!enabled || !activeId) return
    const c = conversations[activeId]
    if (!c || (!c.loaded && !c.loading && !c.error)) loadConversation(activeId)
  }, [enabled, activeId, conversations, loadConversation])

  const selectChat = useCallback((id: string) => rememberActive(id), [rememberActive])
  const newChat = useCallback(() => rememberActive(null), [rememberActive])

  const send = useCallback(
    async (text: string) => {
      const content = text.trim()
      if (!content || streamRef.current) return false
      let id = activeId
      if (id && remoteChats.current.has(id)) throw new BusyError()
      const ctrl = new AbortController()
      abortRef.current = ctrl
      const pendingStream: StreamState = { chatId: id ?? '', phase: 'sending', note: null, waitSeconds: null, waitAt: Date.now(), stopping: false }
      streamRef.current = pendingStream
      setStream(pendingStream)
      const endStream = () => {
        if (abortRef.current === ctrl) abortRef.current = null
        if (stopRetry.current === ctrl) stopRetry.current = null
        window.clearTimeout(stopTimer.current)
        streamRef.current = null
        setStream(null)
      }
      if (!id) {
        try {
          const chat = await api.createChat()
          id = chat.id
          // the server titles the chat from the first message; mirror that right away
          setChats((list) => [{ id: chat.id, title: autoTitle(content), updated_at: chat.updated_at ?? new Date().toISOString() }, ...list])
          setConversations((all) => ({ ...all, [chat.id]: { ...emptyConv(), loaded: true } }))
          rememberActive(chat.id)
        } catch (err) {
          endStream()
          throw new Error(errorText(err))
        }
        if (ctrl.signal.aborted) {
          // stopped while the chat was being created: nothing was sent
          endStream()
          return false
        }
      }
      const chatId = id
      const started: StreamState = { ...pendingStream, chatId, stopping: streamRef.current?.stopping ?? false }
      streamRef.current = started
      setStream(started)
      const userMsg: UiMessage = { key: nextKey(), role: 'user', content, created_at: new Date().toISOString() }
      const aKey = nextKey()
      const assistant: UiMessage = { key: aKey, role: 'assistant', content: '', thinking: '', pending: true }
      patchConv(chatId, (c) => ({ ...c, messages: [...c.messages, userMsg, assistant] }))
      const patchAssistant = (fn: (m: UiMessage) => UiMessage) =>
        patchConv(chatId, (c) => ({ ...c, messages: c.messages.map((m) => (m.key === aKey ? fn(m) : m)) }))

      let thinkStart: number | null = null
      let thinkDone = false
      const endThinking = () => {
        if (thinkStart == null || thinkDone) return
        thinkDone = true
        const secs = Math.max(1, Math.round((Date.now() - thinkStart) / 1000))
        patchAssistant((m) => ({ ...m, thinkingSeconds: secs }))
      }
      let ended = false // a done or error event arrived
      let resync = false // ask the server what really happened once the stream is gone
      let busy = false
      try {
        await postStream(
          `/api/chats/${encodeURIComponent(chatId)}/messages`,
          { content, thinking },
          (ev) => {
            if (stopRetry.current === ctrl) {
              // the server has the answer registered now: the first Stop came too early
              stopRetry.current = null
              api.stopChat(chatId).catch(() => {})
            }
            switch (ev.event) {
              case 'waiting':
                setStream((s) => s && { ...s, phase: 'waiting', note: detailText(ev.data, 'Wartet, bis der Bildauftrag fertig ist'), waitSeconds: waitSecondsOf(ev.data), waitAt: Date.now() })
                break
              case 'loading':
                setStream((s) => s && { ...s, phase: 'loading', note: null, waitSeconds: waitSecondsOf(ev.data), waitAt: Date.now() })
                break
              case 'thinking': {
                const t = chunkText(ev.data)
                if (thinkStart == null) thinkStart = Date.now()
                setStream((s) => (s && s.phase !== 'thinking' ? { ...s, phase: 'thinking', note: null } : s))
                patchAssistant((m) => ({ ...m, thinking: (m.thinking ?? '') + t }))
                break
              }
              case 'token': {
                const t = chunkText(ev.data)
                endThinking()
                setStream((s) => (s && s.phase !== 'writing' ? { ...s, phase: 'writing', note: null } : s))
                patchAssistant((m) => ({ ...m, content: m.content + t }))
                break
              }
              case 'done': {
                ended = true
                endThinking()
                // Server: done = {stats: {..., finish_reason}, message: {id, stopped, ...} | null}
                const d = (ev.data ?? {}) as Record<string, unknown>
                const saved = (d.message && typeof d.message === 'object' ? d.message : {}) as Record<string, unknown>
                const st = (d.stats && typeof d.stats === 'object' ? d.stats : {}) as Record<string, unknown>
                const savedId = typeof saved.id === 'string' ? saved.id : typeof d.message_id === 'string' ? d.message_id : null
                patchAssistant((m) => ({
                  ...m,
                  pending: false,
                  note: null,
                  stats: parseStats(ev.data),
                  stopped:
                    d.stopped === true ||
                    saved.stopped === true ||
                    st.finish_reason === 'stopped' ||
                    streamRef.current?.stopping === true,
                  id: savedId ?? m.id,
                }))
                break
              }
              case 'error':
                ended = true
                patchAssistant((m) => ({ ...m, pending: false, error: detailText(ev.data, 'Die Antwort ist fehlgeschlagen.') }))
                break
            }
          },
          ctrl.signal,
        )
        if (!ended) {
          // stream closed without a final event: the server may still be writing
          resync = true
          patchAssistant((m) => ({ ...m, pending: true, error: null, note: DROP_NOTE }))
        }
      } catch (err) {
        const aborted = ctrl.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')
        if (aborted) {
          // Stop fallback: the fetch is gone, the server may still finish and save
          resync = true
          patchAssistant((m) => ({ ...m, pending: false, stopped: true }))
        } else if (err instanceof ApiError && err.status === 409) {
          // an answer is already running in this chat (e.g. after a dropped connection)
          busy = true
          resync = true
          patchConv(chatId, (c) => ({ ...c, messages: c.messages.filter((m) => m.key !== aKey && m.key !== userMsg.key) }))
        } else if (err instanceof ApiError || err instanceof OfflineError) {
          patchAssistant((m) => ({ ...m, pending: false, error: errorText(err) }))
        } else {
          // the connection broke mid-answer (iPhone locked, Wi-Fi gone). The Mac keeps writing.
          resync = true
          remoteChats.current.add(chatId)
          patchConv(chatId, (c) => ({ ...c, remote: true }))
          patchAssistant((m) => ({ ...m, pending: true, error: null, note: DROP_NOTE }))
        }
      } finally {
        endStream()
        reloadChats()
      }
      if (resync) {
        remoteChats.current.add(chatId)
        patchConv(chatId, (c) => ({ ...c, remote: true }))
        syncRef.current(chatId)
      }
      if (busy) throw new BusyError()
      return true
    },
    [activeId, thinking, patchConv, rememberActive, reloadChats],
  )

  const stop = useCallback(async () => {
    const s = streamRef.current
    if (!s) return
    const ctrl = abortRef.current
    setStream((cur) => cur && { ...cur, stopping: true })
    if (streamRef.current) streamRef.current = { ...streamRef.current, stopping: true }
    if (!s.chatId) {
      ctrl?.abort()
      return
    }
    try {
      const res = (await api.stopChat(s.chatId)) as { stopped?: boolean } | undefined
      if (res && res.stopped === false && abortRef.current === ctrl) stopRetry.current = ctrl
      // the server ends the stream after the next token; abort only this fetch if it lingers
      window.clearTimeout(stopTimer.current)
      stopTimer.current = window.setTimeout(() => {
        if (ctrl && abortRef.current === ctrl) ctrl.abort()
      }, STOP_FALLBACK_MS)
    } catch {
      if (ctrl && abortRef.current === ctrl) ctrl.abort()
    }
  }, [])

  const rename = useCallback(async (id: string, title: string) => {
    const t = title.trim()
    if (!t) return
    setChats((list) => list.map((c) => (c.id === id ? { ...c, title: t } : c)))
    try {
      await api.renameChat(id, t)
    } catch (err) {
      reloadChats()
      throw err
    }
  }, [reloadChats])

  const remove = useCallback(
    async (id: string) => {
      await api.deleteChat(id)
      remoteChats.current.delete(id)
      clearPoll(id)
      const rest = chats.filter((c) => c.id !== id)
      setChats(rest)
      if (activeId === id) rememberActive(rest[0]?.id ?? null)
      setConversations((all) => {
        const next = { ...all }
        delete next[id]
        return next
      })
    },
    [activeId, chats, rememberActive, clearPoll],
  )

  const active = activeId ? conversations[activeId] ?? null : null
  const activeSummary = activeId ? chats.find((c) => c.id === activeId) ?? null : null

  return {
    chats,
    chatsLoaded,
    chatsError,
    reloadChats,
    activeId,
    active,
    activeSummary,
    selectChat,
    newChat,
    send,
    stop,
    stream,
    thinking,
    setThinking,
    rename,
    remove,
    retryConversation: loadConversation,
  }
}

export type ChatsApi = ReturnType<typeof useChats>
