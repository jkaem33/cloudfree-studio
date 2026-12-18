import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, OfflineError } from '../api/client'
import { StreamDropError, chunkText, detailText, getStream, postStream, type SseEvent } from '../api/sse'
import type { Chat, ChatContextInfo, ChatDocument, ChatMeterInfo, ChatImage, ChatMessage, ChatSummary, KnowledgePassage, SamplerProfile } from '../api/types'
import { CHAT_EVENT, errorText } from './studio'
import { dateValue } from '../lib/format'
import { t } from '../i18n'
import { storedProjekt } from '../lib/project'
import { SeqGate, autoTitle, createTextBatcher, parseDone, sleep, waitSecondsOf, type TextDelta } from './chatStream'

export interface UiMessage extends ChatMessage {
  key: string
  pending?: boolean
  stopped?: boolean
  /** Neutral status under an answer the client no longer streams (the Mac keeps writing). */
  note?: string | null
  /** Seconds Qwen spent thinking ("Gedankengang · 12 s"): measured live, or from the saved stats. */
  thinkingSeconds?: number | null
}

/** What the server knows about a chat besides its messages. */
export interface ChatMeta {
  persona_id: string | null
  context: ChatContextInfo | null
  /** Speed and time of the answers from the server (2.1); null: computed from the messages. */
  meter: ChatMeterInfo | null
  summary: string | null
  summary_of: { id: string; title: string } | null
  continued_in: { id: string; title: string } | null
}

export interface Conversation {
  messages: UiMessage[]
  loading: boolean
  loaded: boolean
  error: string | null
  /** The server is still writing an answer that this client does not stream; polled until done. */
  remote: boolean
  meta: ChatMeta
}

/** How a request to Qwen relates to the chat: a new message, a new answer, an edit, "Continue". */
export type SendMode =
  | { kind: 'message'; documents?: ChatDocument[]; images?: ChatImage[]; /** "Knowledge": passages from your folders */ wissen?: boolean }
  | { kind: 'regenerate' }
  | { kind: 'edit'; messageId: string }
  | { kind: 'continue' }

/** Sent with images only: the same question the server would ask, in the UI language. */
export function imageQuestion(count: number): string {
  return count === 1 ? t('chat.defaultQuestion.image') : t('chat.defaultQuestion.images')
}

/** Sent with documents but no text: the same question the server would ask, in the UI language. */
export function documentQuestion(count: number): string {
  return count === 1 ? t('chat.defaultQuestion.doc') : t('chat.defaultQuestion.docs')
}

/** "Summarize and continue in a new chat" in progress (or failed). */
export interface SummaryState {
  chatId: string
  text: string
  running: boolean
  error: string | null
}

/** Notes under an answer. Functions, so they follow the current UI language. */
export const dropNote = (): string => t('chat.answer.dropped')
export const remoteNote = (): string => t('chat.answer.remote')
/** Under an answer whose live text this view follows again (after a reload or a lost stream). */
export const liveNote = (): string => t('chat.answer.live')
export const busyNote = (): string => t('chat.answer.busy')

/** Sending was refused because an answer is still being written in this chat (server 409). */
export class BusyError extends Error {
  constructor() {
    super(busyNote())
  }
}

const POLL_MS = 3000
const POLL_OFFLINE_MS = 5000
const STOP_FALLBACK_MS = 4000
/** Pauses before each attempt to resume a dropped answer stream (Mac woke up, tab came back). */
const RESUME_DELAYS_MS = [0, 500, 1500, 3000]

const isAbort = (err: unknown, signal?: AbortSignal) =>
  !!signal?.aborted || (err instanceof DOMException && err.name === 'AbortError')

/** Append a batch of streamed text to an answer. */
const withDelta = (m: UiMessage, d: TextDelta): UiMessage => ({
  ...m,
  content: m.content + d.content,
  thinking: d.thinking ? (m.thinking ?? '') + d.thinking : m.thinking,
})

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

/** StreamState.note while Qwen3.6 loads in its image mode. */
export const VISION_NOTE = 'vision'
/** Stream note while Studio searches your folders before the question goes out ("Knowledge"). */
export const KNOWLEDGE_NOTE = 'wissen'
/** Stream note while Qwen writes a call of the tool "bild_erzeugen" (the call itself stays hidden). */
export const TOOL_NOTE = 'werkzeug'

const THINK_KEY = 'studio.thinking.v1'
const ACTIVE_KEY = 'studio.activeChat.v1'
const PROFILE_KEY = 'studio.profile.v1'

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

const emptyMeta = (): ChatMeta => ({ persona_id: null, context: null, meter: null, summary: null, summary_of: null, continued_in: null })
const emptyConv = (): Conversation => ({ messages: [], loading: false, loaded: false, error: null, remote: false, meta: emptyMeta() })

function metaOf(chat: Chat): ChatMeta {
  return {
    persona_id: chat.persona_id ?? null,
    context: chat.context ?? null,
    meter: chat.meter ?? null,
    summary: chat.summary ?? null,
    summary_of: chat.summary_of ?? null,
    continued_in: chat.continued_in ?? null,
  }
}

/**
 * Context and meter after an answer: what the `done` event says (2.1 servers send both),
 * else the context count from the answer's stats; a meter not sent is dropped, so the view
 * computes it from the messages (which now carry the new answer's stats).
 */
function withDone(meta: ChatMeta, info: { stats: { context_tokens?: number } | null; context: ChatContextInfo | null; meter: ChatMeterInfo | null }): ChatMeta {
  if (info.context) return { ...meta, context: info.context, meter: info.meter }
  const t = info.stats?.context_tokens
  if (typeof t !== 'number' || !meta.context) return { ...meta, meter: info.meter }
  return { ...meta, context: { ...meta.context, tokens: t, estimated: false }, meter: info.meter }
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
  const convRef = useRef(conversations)
  convRef.current = conversations
  const [stream, setStream] = useState<StreamState | null>(null)
  const [thinking, setThinkingState] = useState<boolean>(() => {
    try {
      return localStorage.getItem(THINK_KEY) === '1'
    } catch {
      return false
    }
  })
  const [profile, setProfileState] = useState<SamplerProfile>(() => {
    try {
      const v = localStorage.getItem(PROFILE_KEY)
      return v === 'praezise' || v === 'kreativ' ? v : 'normal'
    } catch {
      return 'normal'
    }
  })
  /** Persona for the next new chat (null = Standard); an open chat keeps its own. */
  const [draftPersona, setDraftPersona] = useState<string | null>(null)
  const [summary, setSummary] = useState<SummaryState | null>(null)
  const summaryAbort = useRef<AbortController | null>(null)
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
  const attachRef = useRef<(id: string) => Promise<void>>(async () => {})
  /** Live attachments to answers this client did not start (or whose stream it lost). */
  const attachments = useRef(new Map<string, AbortController>())
  /** Where a dropped live stream stopped, so the remote view continues without a gap. */
  const resumeAt = useRef(new Map<string, { run: string; seq: number }>())

  const setThinking = useCallback((v: boolean) => {
    setThinkingState(v)
    try {
      localStorage.setItem(THINK_KEY, v ? '1' : '0')
    } catch {
      /* ignore */
    }
  }, [])

  const setProfile = useCallback((v: SamplerProfile) => {
    setProfileState(v)
    try {
      localStorage.setItem(PROFILE_KEY, v)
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
            ? { ...keep, error: null, note: keep.note ?? remoteNote() }
            : { key: nextKey(), role: 'assistant', content: '', thinking: '', pending: true, note: remoteNote() }
          return { messages: [...server, pending], loading: false, loaded: true, error: null, remote: true, meta: metaOf(chat) }
        })
        // follow the live text instead of polling (falls back to polling if that fails)
        attachRef.current(id)
      } else {
        const wasRemote = remoteChats.current.delete(id)
        patchConv(id, () => ({ messages: server, loading: false, loaded: true, error: null, remote: false, meta: metaOf(chat) }))
        if (wasRemote) reloadChats()
      }
    },
    [clearPoll, schedulePoll, patchConv, reloadChats],
  )
  syncRef.current = syncConversation

  /**
   * Attach to an answer the server is writing without a live stream here: after a reload, from
   * another tab, or once a dropped stream could not be resumed in place. The text streams into
   * the pending bubble (one write per frame); afterwards the saved chat is fetched.
   */
  const attachRemote = useCallback(
    async (id: string) => {
      if (attachments.current.has(id) || streamRef.current?.chatId === id) return
      const ctrl = new AbortController()
      attachments.current.set(id, ctrl)
      const gate = new SeqGate()
      const from = resumeAt.current.get(id)
      resumeAt.current.delete(id)
      if (from) {
        gate.run = from.run
        gate.last = from.seq
      }
      // without a resume point the replay starts at event 1: it replaces the bubble's text
      let replace = !from
      const patchPending = (fn: (m: UiMessage) => UiMessage) =>
        patchConv(id, (c) => {
          const last = c.messages[c.messages.length - 1]
          if (!last || last.role !== 'assistant' || !last.pending) return c
          return { ...c, messages: [...c.messages.slice(0, -1), fn(last)] }
        })
      const batcher = createTextBatcher((d) => {
        const fresh = replace
        replace = false
        patchPending((m) => ({ ...(fresh ? { ...m, content: d.content, thinking: d.thinking } : withDelta(m, d)), note: liveNote() }))
      })
      let ended = false
      let next: 'sync' | 'poll' | 'offline' | null
      try {
        await getStream(
          `/api/chats/${encodeURIComponent(id)}/stream?${gate.resumeQuery()}`,
          (ev) => {
            if (!gate.accept(ev.id)) return
            switch (ev.event) {
              case 'waiting':
                patchPending((m) => ({ ...m, note: detailText(ev.data, remoteNote()) }))
                break
              case 'loading':
                patchPending((m) => ({ ...m, note: t('chat.answer.loadingModel') }))
                break
              case 'werkzeug':
                patchPending((m) => ({ ...m, note: t('chat.answer.orderingDraft') }))
                break
              case 'thinking':
                batcher.push('thinking', chunkText(ev.data))
                break
              case 'token':
                batcher.push('content', chunkText(ev.data))
                break
              case 'done': {
                ended = true
                batcher.flush()
                const info = parseDone(ev.data)
                patchPending((m) => ({ ...m, pending: false, note: null, stats: info.stats, stopped: info.stopped, id: info.id ?? m.id, auftraege: info.auftraege ?? m.auftraege, auftraege_zu_viele: info.zuViele ?? m.auftraege_zu_viele }))
                break
              }
              case 'error':
                ended = true
                batcher.flush()
                patchPending((m) => ({ ...m, pending: false, note: null, error: detailText(ev.data, t('chat.answer.failed')) }))
                break
            }
          },
          ctrl.signal,
        )
        next = ended ? 'sync' : 'poll'
      } catch (err) {
        if (isAbort(err, ctrl.signal)) next = null
        else if (err instanceof ApiError && err.status === 404) next = 'sync' // already finished: load the saved answer
        else next = err instanceof OfflineError ? 'offline' : 'poll'
      } finally {
        batcher.flush()
        if (attachments.current.get(id) === ctrl) attachments.current.delete(id)
      }
      if (next === 'sync') syncRef.current(id)
      else if (next === 'poll') schedulePoll(id, POLL_MS)
      else if (next === 'offline') schedulePoll(id, POLL_OFFLINE_MS)
    },
    [patchConv, schedulePoll],
  )
  attachRef.current = attachRemote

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
    const attached = attachments.current
    return () => {
      for (const t of Object.values(timers)) window.clearTimeout(t)
      for (const ctrl of attached.values()) ctrl.abort()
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

  /**
   * Send a message, or (mode) answer the last own message again ("Regenerate": the server
   * drops the answers after it), edit an own message (it changes, everything after it is
   * answered anew, no branches), or continue an answer cut at the length limit ("Continue").
   */
  const send = useCallback(
    async (text: string, mode: SendMode = { kind: 'message' }) => {
      const docs = mode.kind === 'message' ? (mode.documents ?? []) : []
      const images = mode.kind === 'message' ? (mode.images ?? []) : []
      const withKnowledge = mode.kind === 'message' && !!mode.wissen
      // documents (or images) without a question: ask for a summary (the server does the same)
      const content =
        text.trim() || (docs.length ? documentQuestion(docs.length) : images.length ? imageQuestion(images.length) : '')
      const needsText = mode.kind === 'message' || mode.kind === 'edit'
      if ((needsText && !content) || streamRef.current) return false
      if (mode.kind !== 'message' && !activeId) return false
      let id = activeId
      if (id && remoteChats.current.has(id)) throw new BusyError()
      const ctrl = new AbortController()
      abortRef.current = ctrl
      const pendingStream: StreamState = { chatId: id ?? '', phase: 'sending', note: withKnowledge ? KNOWLEDGE_NOTE : null, waitSeconds: null, waitAt: Date.now(), stopping: false }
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
          // a new chat belongs to the active project (its context goes to Qwen)
          const chat = await api.createChat(draftPersona, storedProjekt())
          id = chat.id
          // the server titles the chat from the first message; mirror that right away
          setChats((list) => [
            { id: chat.id, title: autoTitle(content), updated_at: chat.updated_at ?? new Date().toISOString(), projekt_id: chat.projekt_id ?? null },
            ...list,
          ])
          setConversations((all) => ({ ...all, [chat.id]: { ...emptyConv(), loaded: true, meta: metaOf(chat) } }))
          setDraftPersona(null)
          rememberActive(chat.id)
        } catch (err) {
          endStream()
          throw new Error(errorText(err), { cause: err })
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
      const userMsg: UiMessage = {
        key: nextKey(),
        role: 'user',
        content,
        created_at: new Date().toISOString(),
        thinking_requested: thinking,
        profile,
        ...(docs.length ? { documents: docs } : {}),
        ...(images.length ? { images } : {}),
      }
      /** "Continue": the answer as it was, to put back if nothing new arrives. */
      const lastNow = convRef.current[chatId]?.messages.at(-1)
      const continued: UiMessage | null = mode.kind === 'continue' && lastNow?.role === 'assistant' ? lastNow : null
      if (mode.kind === 'continue' && !continued) {
        endStream()
        return false
      }
      const aKey = continued ? continued.key : nextKey()
      const assistant: UiMessage = { key: aKey, role: 'assistant', content: '', thinking: '', pending: true }
      if (mode.kind === 'regenerate') {
        // the answers after the last own message make way for the new one
        patchConv(chatId, (c) => {
          let last = -1
          c.messages.forEach((m, i) => {
            if (m.role === 'user') last = i
          })
          return { ...c, messages: [...c.messages.slice(0, last + 1), assistant] }
        })
      } else if (mode.kind === 'edit') {
        // the edited message changes in place; everything after it makes way for the new answer
        patchConv(chatId, (c) => {
          const at = c.messages.findIndex((m) => m.id === mode.messageId || m.key === mode.messageId)
          if (at < 0) return c
          const edited: UiMessage = {
            ...c.messages[at],
            content,
            edited_at: content !== c.messages[at].content ? new Date().toISOString() : c.messages[at].edited_at,
          }
          return { ...c, messages: [...c.messages.slice(0, at), edited, assistant] }
        })
      } else if (mode.kind === 'continue') {
        // the cut answer streams on in place
        patchConv(chatId, (c) => ({ ...c, messages: c.messages.map((m) => (m.key === aKey ? { ...m, pending: true, error: null } : m)) }))
      } else {
        patchConv(chatId, (c) => ({ ...c, messages: [...c.messages, userMsg, assistant] }))
      }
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
      // tokens reach React at most once per frame, not once per token
      const batcher = createTextBatcher((d) => patchAssistant((m) => withDelta(m, d)))
      // numbered events: a resumed stream skips what already arrived
      const gate = new SeqGate()
      let phaseNow: StreamPhase = 'sending'
      const enterPhase = (phase: 'thinking' | 'writing') => {
        if (phaseNow === phase) return
        phaseNow = phase
        setStream((s) => s && { ...s, phase, note: null })
      }
      let ended = false // a done or error event arrived
      let resync = false // ask the server what really happened once the stream is gone
      let busy = false
      const onEvent = (ev: SseEvent) => {
        if (!gate.accept(ev.id)) return
        if (stopRetry.current === ctrl) {
          // the server has the answer registered now: the first Stop came too early
          stopRetry.current = null
          api.stopChat(chatId).catch(() => {})
        }
        switch (ev.event) {
          case 'wissen': {
            // passages from your folders, found for this question (or why there are none)
            const data = (ev.data ?? {}) as { wissen?: KnowledgePassage[]; hinweis?: string | null }
            const target = mode.kind === 'edit' ? mode.messageId : userMsg.key
            patchConv(chatId, (c) => ({
              ...c,
              messages: c.messages.map((m) =>
                m.key === target || (!!m.id && m.id === target)
                  ? { ...m, wissen: Array.isArray(data.wissen) ? data.wissen : [], wissen_hinweis: data.hinweis ?? null }
                  : m,
              ),
            }))
            setStream((s) => (s && s.note === KNOWLEDGE_NOTE ? { ...s, note: null } : s))
            break
          }
          case 'waiting':
            phaseNow = 'waiting'
            setStream((s) => s && { ...s, phase: 'waiting', note: detailText(ev.data, t('chat.answer.waitImage')), waitSeconds: waitSecondsOf(ev.data), waitAt: Date.now() })
            break
          case 'loading': {
            phaseNow = 'loading'
            // vision: Qwen3.6 loads with its image encoder (the chat has images)
            const vision = !!(ev.data as { vision?: boolean } | null)?.vision
            setStream(
              (s) =>
                s && { ...s, phase: 'loading', note: vision ? VISION_NOTE : null, waitSeconds: waitSecondsOf(ev.data), waitAt: Date.now() },
            )
            break
          }
          case 'werkzeug':
            // Qwen writes a tool call (hidden): "Ordering a draft …" until the answer ends
            setStream((s) => s && { ...s, note: TOOL_NOTE })
            break
          case 'thinking':
            if (thinkStart == null) thinkStart = Date.now()
            enterPhase('thinking')
            batcher.push('thinking', chunkText(ev.data))
            break
          case 'token':
            endThinking()
            enterPhase('writing')
            batcher.push('content', chunkText(ev.data))
            break
          case 'done': {
            ended = true
            batcher.flush()
            endThinking()
            const info = parseDone(ev.data, streamRef.current?.stopping === true)
            if (mode.kind === 'continue' && !info.id && continued) {
              const before: UiMessage = continued
              patchAssistant(() => ({ ...before, pending: false }))
            } else {
              patchAssistant((m) => ({
                ...m,
                pending: false,
                note: null,
                stats: info.stats ?? m.stats,
                stopped: info.stopped,
                id: info.id ?? m.id,
                auftraege: info.auftraege ?? m.auftraege,
                auftraege_zu_viele: info.zuViele ?? m.auftraege_zu_viele,
              }))
            }
            patchConv(chatId, (c) => ({ ...c, meta: withDone(c.meta, info) }))
            break
          }
          case 'error':
            ended = true
            batcher.flush()
            patchAssistant((m) => ({ ...m, pending: false, error: detailText(ev.data, t('chat.answer.failed')) }))
            break
        }
      }
      /**
       * The stream broke off before done/error: pick it up where it stopped (GET …/stream?after=n).
       * 'gone' = the server no longer knows this answer (restarted, or finished long ago).
       */
      const resume = async (): Promise<'done' | 'gone' | 'failed'> => {
        for (const pause of RESUME_DELAYS_MS) {
          if (ended) return 'done'
          if (!gate.run) return 'failed' // not a single numbered event yet: nothing to resume from
          await sleep(pause, ctrl.signal)
          try {
            await getStream(`/api/chats/${encodeURIComponent(chatId)}/stream?${gate.resumeQuery()}`, onEvent, ctrl.signal)
          } catch (err) {
            if (isAbort(err, ctrl.signal)) throw err
            if (err instanceof ApiError && err.status === 404) return 'gone'
            // dropped again, Mac not reachable yet, server error: next attempt
          }
        }
        return ended ? 'done' : 'failed'
      }
      /** Fall back to the server's saved state (and the remote view) for this answer. */
      const handOver = () => {
        batcher.flush()
        resync = true
        remoteChats.current.add(chatId)
        patchConv(chatId, (c) => ({ ...c, remote: true }))
        // the remote view picks the live text up from here
        if (gate.run) resumeAt.current.set(chatId, { run: gate.run, seq: gate.last })
        patchAssistant((m) => ({ ...m, pending: true, error: null, note: dropNote() }))
      }
      try {
        let dropped = false
        try {
          const target =
            mode.kind === 'regenerate'
              ? ['regenerate', {}]
              : mode.kind === 'continue'
                ? ['continue', {}]
                : mode.kind === 'edit'
                  ? [`messages/${encodeURIComponent(mode.messageId)}/edit`, { content, thinking, profile }]
                  : [
                      'messages',
                      {
                        content,
                        thinking,
                        profile,
                        ...(docs.length ? { documents: docs.map((d) => d.id) } : {}),
                        ...(images.length ? { images: images.map((im) => im.id) } : {}),
                        ...(withKnowledge ? { wissen: true } : {}),
                      },
                    ]
          await postStream(`/api/chats/${encodeURIComponent(chatId)}/${target[0]}`, target[1], onEvent, ctrl.signal)
          dropped = !ended // closed without a final event: the server may still be writing
        } catch (err) {
          if (!(err instanceof StreamDropError) || !gate.run) throw err
          dropped = true
        }
        if (dropped && (await resume()) !== 'done') handOver()
      } catch (err) {
        batcher.flush()
        if (isAbort(err, ctrl.signal)) {
          // Stop fallback: the fetch is gone, the server may still finish and save
          resync = true
          patchAssistant((m) => ({ ...m, pending: false, stopped: true }))
        } else if (err instanceof ApiError && err.status === 409) {
          // an answer is already running in this chat (e.g. after a dropped connection)
          busy = true
          resync = true
          if (mode.kind === 'continue' && continued) {
            const before: UiMessage = continued
            patchAssistant(() => ({ ...before, pending: false }))
          } else patchConv(chatId, (c) => ({ ...c, messages: c.messages.filter((m) => m.key !== aKey && m.key !== userMsg.key) }))
        } else if (err instanceof ApiError || err instanceof OfflineError) {
          patchAssistant((m) => ({ ...m, pending: false, error: errorText(err) }))
        } else {
          // the connection broke before the first event. The Mac keeps writing.
          handOver()
        }
      } finally {
        batcher.flush()
        endStream()
        reloadChats()
      }
      if (resync) {
        remoteChats.current.add(chatId)
        patchConv(chatId, (c) => ({ ...c, remote: true }))
        syncRef.current(chatId)
      } else if (ended) {
        // ids of the messages sent here (edit, "Merken") and the server's context count
        api
          .chat(chatId)
          .then((chat) => {
            if (streamRef.current?.chatId === chatId) return
            const saved = chat.messages ?? []
            patchConv(chatId, (c) => ({
              ...c,
              meta: metaOf(chat),
              messages: c.messages.map((m, i) => (m.id || saved[i]?.role !== m.role || !saved[i]?.id ? m : { ...m, id: saved[i].id })),
            }))
          })
          .catch(() => {})
      }
      if (busy) throw new BusyError()
      return true
    },
    [activeId, thinking, profile, draftPersona, patchConv, rememberActive, reloadChats],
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

  /** Persona of the open chat (or of the next new chat); null = Standard. */
  const setChatPersona = useCallback(
    async (personaId: string | null) => {
      const id = activeId
      if (!id) {
        setDraftPersona(personaId)
        return
      }
      const before = convRef.current[id]?.meta.persona_id ?? null
      patchConv(id, (c) => ({ ...c, meta: { ...c.meta, persona_id: personaId } }))
      try {
        await api.setChatPersona(id, personaId)
      } catch (err) {
        patchConv(id, (c) => ({ ...c, meta: { ...c.meta, persona_id: before } }))
        throw err
      }
    },
    [activeId, patchConv],
  )

  // a new AI title (helper model) arrives over the status stream
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ id?: unknown; title?: unknown; projekt_id?: unknown }>).detail
      if (!d || typeof d.id !== 'string') return
      const id = d.id
      // moved into (or out of) a project
      if ('projekt_id' in d) {
        const projekt_id = typeof d.projekt_id === 'string' ? d.projekt_id : null
        setChats((list) => list.map((c) => (c.id === id ? { ...c, projekt_id } : c)))
      }
      if (typeof d.title !== 'string') return
      const title = d.title
      setChats((list) => list.map((c) => (c.id === id ? { ...c, title } : c)))
    }
    window.addEventListener(CHAT_EVENT, on)
    return () => window.removeEventListener(CHAT_EVENT, on)
  }, [])

  /**
   * "Summarize and continue in a new chat": Qwen summarizes the open chat, the server starts a new chat
   * that carries the summary, and the view switches to it. Resolves with the new chat's id.
   */
  const summarize = useCallback(async (): Promise<string | null> => {
    const chatId = activeId
    if (!chatId || streamRef.current || summaryAbort.current) return null
    const ctrl = new AbortController()
    summaryAbort.current = ctrl
    setSummary({ chatId, text: '', running: true, error: null })
    const batcher = createTextBatcher((d) =>
      setSummary((s) => (s && s.chatId === chatId ? { ...s, text: s.text + d.content } : s)),
    )
    let newId: string | null = null
    let newTitle = ''
    let failed: string | null = null
    try {
      await postStream(
        `/api/chats/${encodeURIComponent(chatId)}/summarize`,
        {},
        (ev) => {
          if (ev.event === 'token') batcher.push('content', chunkText(ev.data))
          else if (ev.event === 'done') {
            const chat = (ev.data as { chat?: { id?: unknown; title?: unknown } } | null)?.chat
            if (chat && typeof chat.id === 'string') {
              newId = chat.id
              newTitle = typeof chat.title === 'string' ? chat.title : ''
            }
          } else if (ev.event === 'error') failed = detailText(ev.data, t('chat.summary.failed'))
        },
        ctrl.signal,
      )
    } catch (err) {
      if (!isAbort(err, ctrl.signal)) failed = errorText(err)
    } finally {
      batcher.flush()
      if (summaryAbort.current === ctrl) summaryAbort.current = null
    }
    if (ctrl.signal.aborted) {
      setSummary(null)
      return null
    }
    if (newId) {
      const created: string = newId
      setSummary(null)
      patchConv(chatId, (c) => ({ ...c, meta: { ...c.meta, continued_in: { id: created, title: newTitle } } }))
      await reloadChats()
      rememberActive(created)
      return created
    }
    setSummary((s) => ({ chatId, text: s?.text ?? '', running: false, error: failed ?? t('chat.summary.aborted') }))
    return null
  }, [activeId, patchConv, reloadChats, rememberActive])

  const cancelSummary = useCallback(() => {
    const s = summaryAbort.current
    if (!s) {
      setSummary(null)
      return
    }
    const chatId = summary?.chatId
    s.abort()
    if (chatId) api.stopChat(chatId).catch(() => {})
  }, [summary])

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

  /** After "Move to project …" (the server already moved it): the sidebar list follows at once. */
  const setProjekt = useCallback((id: string, projektId: string | null) => {
    setChats((list) => list.map((c) => (c.id === id ? { ...c, projekt_id: projektId } : c)))
  }, [])

  /** "Pin" / "Unpin": the chat moves to or out of "Pinned" at once. */
  const setPinned = useCallback(
    async (id: string, pinned: boolean) => {
      setChats((list) => list.map((c) => (c.id === id ? { ...c, pinned } : c)))
      try {
        await api.pinChat(id, pinned)
      } catch (err) {
        reloadChats()
        throw err
      }
    },
    [reloadChats],
  )

  const remove = useCallback(
    async (id: string) => {
      await api.deleteChat(id)
      remoteChats.current.delete(id)
      attachments.current.get(id)?.abort()
      resumeAt.current.delete(id)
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
    profile,
    setProfile,
    /** Persona of the open chat, or the one picked for the next new chat. */
    persona: activeId ? (conversations[activeId]?.meta.persona_id ?? null) : draftPersona,
    setChatPersona,
    summary,
    summarize,
    cancelSummary,
    rename,
    setPinned,
    setProjekt,
    remove,
    retryConversation: loadConversation,
  }
}

export type ChatsApi = ReturnType<typeof useChats>
