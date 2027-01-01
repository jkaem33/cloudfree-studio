import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, OfflineError } from '../api/client'
import { StreamDropError, chunkText, detailText, getStream, postStream, type SseEvent } from '../api/sse'
import type { Chat, ChatContextInfo, ChatDocument, DocumentPart, ChatMeterInfo, ChatImage, ChatMessage, ChatSummary, InterruptedEdit, KnowledgePassage, Persona, PersonaStyle, SamplerProfile, ThinkingLevel } from '../api/types'
import { CHAT_EVENT, errorText } from './studio'
import { dateValue } from '../lib/format'
import { t } from '../i18n'
import { chatDraft, forgetChatDrafts, hasDraft, keepOnPage, leaveDraft, quotedIn, setDraft, TEMPORARY_DRAFT } from '../lib/drafts'
import { forgetQuestions } from '../lib/inputHistory'
import { storedProjekt } from '../lib/project'
import { forgetQueues, leaveQueue, queued } from './queue'
import { SeqGate, autoTitle, createTextBatcher, parseDone, sleep, waitSecondsOf, type TextDelta } from './chatStream'
import { chatViewApi } from '../api/chatView'
import { useShelfNews } from './chatShelf'
import { handOverConnections, setDraftConnections, withCall } from '../lib/connections'
import type { CondensedPart } from '../api/flow'
import type { ChatSource } from '../api/sources'
import { RESEARCH_NOTE, parseResearch, researchStart, withResearch } from './research'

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
  persona_style?: PersonaStyle | null
  context: ChatContextInfo | null
  /** Speed and time of the answers from the server (2.1); null: computed from the messages. */
  meter: ChatMeterInfo | null
  summary: string | null
  summary_of: { id: string; title: string } | null
  continued_in: { id: string; title: string } | null
  interrupted_edit: InterruptedEdit | null
  temporary: boolean
  /** Manner of answering (Manners.tsx); null: the standard. */
  manner?: string | null
  imported?: Chat['imported']
  /** Parts the model reads as a short version. */
  condensed?: CondensedPart[]
  /** A full disk did not take the last answer yet. */
  unsaved?: boolean
}

export interface Conversation {
  messages: UiMessage[]
  loading: boolean
  loaded: boolean
  error: string | null
  /** The server is still writing an answer that this client does not stream; polled until done. */
  remote: boolean
  /** Another window deleted this chat while it was open here. */
  deleted?: boolean
  meta: ChatMeta
}

/** How a request to Qwen relates to the chat: a new message, a new answer, an edit, "Continue". */
export type SendMode =
  | { kind: 'message'; documents?: ChatDocument[]; images?: ChatImage[]; /** "Knowledge": passages from your folders */ wissen?: boolean; folders?: string[]; /** Look into earlier chats, whatever the question says */ chats?: boolean; /** Earlier chats chosen with @ */ sources?: ChatSource[]; /** Search the folders several times before the answer (research.ts) */ research?: boolean; /** Chosen by hand for this message */ skill?: { id: string; name: string } | null; /** Said in a spoken conversation: a short answer to listen to, without thinking first (lib/talk.ts) */ spoken?: boolean; /** The new chat for this message exists now. */ created?: (id: string) => void; /** Another chat than the open one (state/queue.ts) */ chatId?: string }
  | { kind: 'regenerate'; /** Another installed chat model, for this answer only */ model?: string }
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
/** What a message asks; without words it is the summary of what is attached (the server does the same). */
export const asked = (text: string, docs: number, images: number) => text.trim() || (docs ? documentQuestion(docs) : images ? imageQuestion(images) : '')

/** The persona picked for the next new chat, and what was changed under it since. */
export interface DraftPersona {
  id: string
  style: PersonaStyle
  changed?: Partial<PersonaStyle>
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
/** Model name in a `loading` event; "The chat model" when the server sends none. */
const modelOf = (data: unknown): string => (data as { model?: string } | null)?.model || t('format.loading.noName')

/** Sending was refused because an answer is still being written in this chat (server 409). */
export class BusyError extends Error {
  constructor() {
    super(busyNote())
  }
}

const POLL_MS = 3000
const POLL_OFFLINE_MS = 5000
/** Held by the one window that follows a foreign answer live, see `attachRemote`. */
const FOLLOW_LOCK = 'studio-follow'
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

/** How much of a long text the model has read. The server says it only for long ones. */
function readShare(data: unknown): number | null {
  const { done, total } = (data ?? {}) as { done?: unknown; total?: unknown }
  return typeof done === 'number' && typeof total === 'number' && total > 0 ? Math.min(1, done / total) : null
}

const withSkill = (m: UiMessage, data: unknown): UiMessage => {
  const name = (data as { name?: unknown } | null)?.name
  return typeof name !== 'string' || m.skills?.some((s) => s.name === name) ? m : { ...m, skills: [...(m.skills ?? []), { id: '', name }] }
}

export type StreamPhase = 'sending' | 'waiting' | 'loading' | 'reading' | 'thinking' | 'writing'

export interface StreamState {
  chatId: string
  phase: StreamPhase
  note: string | null
  waitSeconds: number | null
  /** Date.now() when waitSeconds arrived (the server refreshes it every few seconds), or when reading began. */
  waitAt: number
  /** While the model reads a long text: how much of it (0 to 1), and Date.now() of the last news about it. */
  read?: { share: number | null; at: number }
  stopping: boolean
}

/** StreamState.note while Qwen3.6 loads in its image mode. */
export const VISION_NOTE = 'vision'
/** Stream note while Studio searches your folders before the question goes out ("Knowledge"). */
export const KNOWLEDGE_NOTE = 'wissen'
/** The same while only earlier chats are searched. */
export const CHATS_NOTE = 'chats'
/** Stream note while the older part of a full chat is condensed before the answer. */
export const CONDENSE_NOTE = 'condense'
/** Stream note while Qwen writes a call of the tool "bild_erzeugen" (the call itself stays hidden). */
export const TOOL_NOTE = 'werkzeug'

/** On or off, all that older versions know, and beside it how long: "short" or "full". */
const THINK_KEY = 'studio.thinking.v1'
const THINK_LEVEL_KEY = 'studio.thinking.level.v1'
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

/** Messages as the server has them. The ones shown here keep their key: an open edit box, the selection and the place stay. */
function fromServer(saved: ChatMessage[] | undefined, shown: UiMessage[], running = false): UiMessage[] {
  const keys = new Map(shown.map((m) => [m.id, m.key]))
  const messages = (saved ?? []).map(toUi).map((m) => ({ ...m, key: (m.id && keys.get(m.id)) || m.key }))
  // An answer that failed without a word has no message of its own; its question holds the reason
  const last = messages.at(-1)
  if (last?.role === 'user' && last.answer_error && !running)
    messages.push({ ...toUi({ role: 'assistant', content: '', error: last.answer_error }), key: `${last.key}:failed` })
  return messages
}

/** Did the model not get to the end of this answer? Then "Continue" goes on with it (like `can_continue` in assistant.py). */
export function canContinue(m: UiMessage): boolean {
  if (!m.id || m.pending || !(m.content || m.thinking)) return false
  return m.stats?.finish_reason === 'length' || (!!(m.stopped || m.interrupted || m.error) && !m.calls?.length)
}

/** The last message with an id: up to there this page knows the chat. */
const lastKnown = (messages: ChatMessage[] | undefined) => messages?.findLast((m) => m.id)
const lastId = (messages: ChatMessage[] | undefined) => lastKnown(messages)?.id

/** Does this page show the chat as the server has it? "Continue" makes an answer longer under the same id. */
function upToDate(saved: ChatMessage[] | undefined, shown: ChatMessage[] | undefined): boolean {
  const [there, here] = [lastKnown(saved), lastKnown(shown)]
  return there?.id === here?.id && (there?.role !== 'assistant' || there.content?.trim() === here?.content?.trim())
}

/** Ids for what was sent here. A failed answer exists only on this page, so places do not match:
 *  the newest messages without an id get the newest unknown ones, role by role. */
function withIds(shown: UiMessage[], saved: ChatMessage[]): UiMessage[] {
  const known = new Set(shown.map((m) => m.id))
  const courses = new Map(saved.map((m) => [m.id, m.course]))
  const unknown = saved.filter((m) => m.id && !known.has(m.id))
  return shown
    .toReversed()
    .map((m) => {
      // a changed question has one version more now
      if (m.id) return courses.get(m.id) ? { ...m, course: courses.get(m.id) } : m
      if (unknown.at(-1)?.role !== m.role) return m
      // which parts of an earlier chat fit is known only there
      const { id, chat_sources } = unknown.pop()!
      return chat_sources ? { ...m, id, chat_sources } : { ...m, id }
    })
    .toReversed()
}

/** Previous answers of the question at `at`, asked again as it was, once what is below makes way. Only the text of answers
 *  becomes one; anything else stays together as an earlier course (`_keep_course` on the server). */
function withVersions(messages: UiMessage[], at: number): string[] | undefined {
  const below = messages.slice(at + 1)
  if (below.some((m) => m.role !== 'assistant' || m.auftraege?.length || m.calls?.length || m.note_suggestions?.length)) return undefined
  const answers = below.map((m) => m.content).filter(Boolean)
  return answers.length ? [...(messages[at].answer_versions ?? []), ...answers].slice(-10) : messages[at].answer_versions
}

const styleFrom = (persona: Persona): PersonaStyle => ({ thinking_level: persona.thinking ? 'full' : 'off', profile: persona.profile })

const emptyMeta = (): ChatMeta => ({ persona_id: null, context: null, meter: null, summary: null, summary_of: null, continued_in: null, interrupted_edit: null, temporary: false })
const emptyConv = (): Conversation => ({ messages: [], loading: false, loaded: false, error: null, remote: false, meta: emptyMeta() })

function metaOf(chat: Chat): ChatMeta {
  return {
    persona_id: chat.persona_id ?? null,
    persona_style: chat.persona_style ?? null,
    context: chat.context ?? null,
    meter: chat.meter ?? null,
    summary: chat.summary ?? null,
    summary_of: chat.summary_of ?? null,
    continued_in: chat.continued_in ?? null,
    interrupted_edit: chat.interrupted_edit ?? null,
    temporary: !!chat.temporary,
    manner: chat.manner ?? null,
    imported: chat.imported ?? null,
    unsaved: chat.unsaved === true,
    condensed: chat.condensed ?? [],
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
  const activeRef = useRef(activeId)
  activeRef.current = activeId
  const [stream, setStream] = useState<StreamState | null>(null)
  /** How the last answer streamed here ended; null: the server is still writing it. */
  const [outcome, setOutcome] = useState<'done' | 'stopped' | 'failed' | null>(null)
  /** The person's own choice; in a chat with a persona its `persona_style` counts. */
  const [ownLevel, setOwnLevel] = useState<ThinkingLevel>(() => {
    try {
      if (localStorage.getItem(THINK_KEY) !== '1') return 'off'
      return localStorage.getItem(THINK_LEVEL_KEY) === 'short' ? 'short' : 'full'
    } catch {
      return 'off'
    }
  })
  const [ownProfile, setOwnProfile] = useState<SamplerProfile>(() => {
    try {
      const v = localStorage.getItem(PROFILE_KEY)
      return v === 'praezise' || v === 'kreativ' ? v : 'normal'
    } catch {
      return 'normal'
    }
  })
  /** Persona for the next new chat (null = Standard); an open chat keeps its own. */
  const [draftPersona, setDraftPersona] = useState<DraftPersona | null>(null)
  /** The next new chat is a temporary one. */
  const [draftTemporary, setDraftTemporary] = useState(false)
  /** Manner of answering for the next new chat (null: the one from the settings). */
  const [draftManner, setDraftManner] = useState<string | null>(null)
  /** The chat shown beside the open one; it is followed live like the open one. */
  const [besideId, setBesideId] = useState<string | null>(null)
  const besideRef = useRef(besideId)
  besideRef.current = besideId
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
  /** Chats deleted in this window: its own news about them is no news. Each puts back what was not sent ("Undo"). */
  const ownDeletes = useRef(new Map<string, () => void>())
  const pollTimers = useRef<Record<string, number>>({})
  const syncRef = useRef<(id: string, showLoading?: boolean, onlyNews?: boolean) => Promise<void>>(async () => {})
  /** Answers streamed here from start to end: the status stream tells nothing new about them. */
  const ownRuns = useRef(new Set<string>())
  const attachRef = useRef<(id: string) => Promise<void>>(async () => {})
  /** Live attachments to answers this client did not start (or whose stream it lost). */
  const attachments = useRef(new Map<string, AbortController>())
  /** Where a dropped live stream stopped, so the remote view continues without a gap. */
  const resumeAt = useRef(new Map<string, { run: string; seq: number }>())

  const patchConv = useCallback((id: string, fn: (c: Conversation) => Conversation) => {
    setConversations((all) => {
      const cur = all[id] ?? emptyConv()
      return { ...all, [id]: fn(cur) }
    })
  }, [])

  /** Thinking and answer style of a chat; null: of the next new one. */
  const styleOf = useCallback((id: string | null): { level: ThinkingLevel; profile: SamplerProfile; persona: boolean } => {
    const set = id ? convRef.current[id]?.meta.persona_style : draftPersona && { ...draftPersona.style, ...draftPersona.changed }
    return { level: set?.thinking_level ?? ownLevel, profile: set?.profile ?? ownProfile, persona: !!set }
  }, [draftPersona, ownLevel, ownProfile])
  /** Changed in a chat with a persona: it stays in that chat. */
  const changePersonaStyle = useCallback((style: Partial<PersonaStyle>) => {
    const id = activeRef.current
    if (!id) return setDraftPersona((p) => p && { ...p, changed: { ...p.changed, ...style } })
    patchConv(id, (c) => ({ ...c, meta: { ...c.meta, persona_style: { ...c.meta.persona_style!, ...style } } }))
    // not saved: it counts in this window all the same, because every question carries it
    api.setPersonaStyle(id, style).catch(() => {})
  }, [patchConv])

  const setThinkingLevel = useCallback((v: ThinkingLevel) => {
    if (styleOf(activeRef.current).persona) return changePersonaStyle({ thinking_level: v })
    setOwnLevel(v)
    try {
      localStorage.setItem(THINK_KEY, v === 'off' ? '0' : '1')
      if (v !== 'off') localStorage.setItem(THINK_LEVEL_KEY, v)
    } catch {
      /* ignore */
    }
  }, [styleOf, changePersonaStyle])

  const setProfile = useCallback((v: SamplerProfile) => {
    if (styleOf(activeRef.current).persona) return changePersonaStyle({ profile: v })
    setOwnProfile(v)
    try {
      localStorage.setItem(PROFILE_KEY, v)
    } catch {
      /* ignore */
    }
  }, [styleOf, changePersonaStyle])

  const rememberActive = useCallback((id: string | null) => {
    setActiveId(id)
    try {
      if (id) localStorage.setItem(ACTIVE_KEY, id)
      else localStorage.removeItem(ACTIVE_KEY)
    } catch {
      /* ignore */
    }
  }, [])

  const reloadChats = useCallback(async () => {
    try {
      const list = await api.chats()
      list.sort((a, b) => dateValue(b.updated_at) - dateValue(a.updated_at))
      for (const c of list) {
        if (c.temporary) keepOnPage(c.id, true)
        // its first message still waits: the server gives it a name with that
        const next = convRef.current[c.id]?.loaded && !convRef.current[c.id].messages.length && queued(c.id)[0]
        if (next) c.title = autoTitle(asked(next.text, next.mode.documents?.length ?? 0, next.mode.images?.length ?? 0))
      }
      setChats(list)
      // a chat this page knows can be newer than the list
      const known = (id: string) => list.some((c) => c.id === id) || id in convRef.current
      forgetChatDrafts(known)
      forgetQueues(known)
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
   * `onlyNews`: leave everything as it is unless the server has other messages than this page
   * (a failed answer, for example, exists only here).
   */
  const syncConversation = useCallback(
    async (id: string, showLoading = false, onlyNews = false) => {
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
          deleted: gone,
          remote: gone ? false : c.remote,
          // nobody writes an answer in a chat that is gone: what came of it stays, to read and copy
          messages: gone ? c.messages.map((m) => (m.pending ? { ...m, pending: false, note: null, interrupted: true } : m)) : c.messages,
          error: c.loaded ? c.error : errorText(err),
        }))
        return
      }
      if (streamRef.current?.chatId === id) {
        patchConv(id, (c) => ({ ...c, loading: false }))
        return
      }
      if (onlyNews && !chat.generating && upToDate(chat.messages, convRef.current[id]?.messages)) return
      if (chat.generating) {
        remoteChats.current.add(id)
        patchConv(id, (c) => {
          const last = c.messages[c.messages.length - 1]
          // keep a partial answer that was streamed here before the connection broke
          const keep = last && last.role === 'assistant' && last.pending ? last : null
          const pending: UiMessage = keep
            ? { ...keep, error: null, note: keep.note ?? remoteNote() }
            : { key: nextKey(), role: 'assistant', content: '', thinking: '', pending: true, note: remoteNote() }
          return { messages: [...fromServer(chat.messages, c.messages, true), pending], loading: false, loaded: true, error: null, remote: true, meta: metaOf(chat) }
        })
        // follow the live text instead of polling (falls back to polling if that fails)
        attachRef.current(id)
      } else {
        const wasRemote = remoteChats.current.delete(id)
        patchConv(id, (c) => ({ messages: fromServer(chat.messages, c.messages), loading: false, loaded: true, error: null, remote: false, meta: metaOf(chat) }))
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
  const follow = useCallback(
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
                patchPending((m) => ({ ...m, note: t('chat.answer.loadingModel', { name: modelOf(ev.data) }) }))
                break
              case 'reading': {
                const share = readShare(ev.data)
                patchPending((m) => ({ ...m, note: m.content ? liveNote() : share == null ? t('chat.answer.reading') : t('chat.answer.readingPart', { percent: Math.round(share * 100) }) }))
                break
              }
              case 'werkzeug':
                patchPending((m) => ({ ...m, note: t('chat.answer.orderingImage') }))
                break
              case 'condense':
                patchPending((m) => ({ ...m, note: (ev.data as { state?: string } | null)?.state === 'running' ? t('flow.condense.first') : liveNote() }))
                break
              case 'skill':
                patchPending((m) => withSkill(m, ev.data))
                break
              case 'call':
                batcher.flush()
                patchPending((m) => withCall(m, ev.data))
                break
              case 'research':
                patchConv(id, (c) => ({ ...c, messages: withResearch(c.messages, parseResearch(ev.data)) }))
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
                patchPending((m) => ({ ...m, pending: false, note: null, stats: info.stats, stopped: info.stopped, id: info.id ?? m.id, skills: info.skills ?? m.skills, auftraege: info.auftraege ?? m.auftraege, auftraege_zu_viele: info.zuViele ?? m.auftraege_zu_viele, note_suggestions: info.notes ?? m.note_suggestions, calls: info.calls ?? m.calls }))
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
  /**
   * Only for the open chat, and in one window at a time: a browser allows six connections to the
   * server for all windows together. With one more per window none is left, and Stop has to wait
   * until the answer is written. The others show that an answer is coming and load it at its end.
   */
  const attachRemote = useCallback(
    async (id: string) => {
      if (attachments.current.has(id) || streamRef.current?.chatId === id) return
      if (id !== activeRef.current && id !== besideRef.current) schedulePoll(id, POLL_MS)
      else if (!navigator.locks) await follow(id)
      else await navigator.locks.request(FOLLOW_LOCK, { ifAvailable: true }, (lock) => (lock ? follow(id) : schedulePoll(id, POLL_MS)))
    },
    [follow, schedulePoll],
  )
  attachRef.current = attachRemote

  const loadConversation = useCallback((id: string) => syncConversation(id, true), [syncConversation])

  /** Another window may have written in a chat that is loaded here. */
  const catchUp = useCallback((id: string | null) => {
    if (id && convRef.current[id]?.loaded && !remoteChats.current.has(id)) void syncRef.current(id, false, true)
  }, [])
  // opened again: the news about it may have been missed
  useEffect(() => {
    if (!enabled) return
    if (activeId && remoteChats.current.has(activeId)) void syncRef.current(activeId) // from now on live
    else catchUp(activeId)
  }, [enabled, activeId, catchUp])

  // iPhone unlocked, Safari back in front, Wi-Fi back: check pending answers right away
  useEffect(() => {
    if (!enabled) return
    const kick = () => {
      if (document.visibilityState !== 'visible') return
      for (const id of remoteChats.current) syncRef.current(id)
      catchUp(activeId)
    }
    document.addEventListener('visibilitychange', kick)
    window.addEventListener('online', kick)
    return () => {
      document.removeEventListener('visibilitychange', kick)
      window.removeEventListener('online', kick)
    }
  }, [enabled, activeId, catchUp])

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
        return list.find((c) => !c.archived)?.id ?? null
      })
    })
  }, [enabled, reloadChats])

  // load active conversation on demand, and the one beside it
  useEffect(() => {
    if (!enabled) return
    for (const id of [activeId, besideId]) {
      if (!id) continue
      const c = conversations[id]
      if (!c || (!c.loaded && !c.loading && !c.error)) loadConversation(id)
    }
  }, [enabled, activeId, besideId, conversations, loadConversation])
  useEffect(() => {
    if (!enabled || !besideId) return
    if (remoteChats.current.has(besideId)) void syncRef.current(besideId) // from now on live
    else catchUp(besideId)
  }, [enabled, besideId, catchUp])

  const selectChat = useCallback((id: string) => rememberActive(id), [rememberActive])
  const newChat = useCallback(() => {
    // a message begun for a temporary chat is written nowhere: the new chat goes on with it
    setDraftTemporary(hasDraft(TEMPORARY_DRAFT))
    rememberActive(null)
  }, [rememberActive])

  /** Turns the empty new chat into one of its own, with what is set for it, and opens it. `content`: its first message. */
  const start = useCallback(async (content: string, created?: (id: string) => void) => {
    const quotes = quotedIn(draftTemporary ? TEMPORARY_DRAFT : chatDraft(null))
    // a new chat belongs to the active project (its context goes to Qwen)
    const chat = await api.createChat(draftPersona?.id, storedProjekt(), draftTemporary, draftManner, quotes, draftPersona?.changed)
    if (chat.temporary) keepOnPage(chat.id, true)
    // the server titles the chat from the first message; mirror that right away
    setChats((list) => [
      { id: chat.id, title: autoTitle(content), updated_at: chat.updated_at ?? new Date().toISOString(), projekt_id: chat.projekt_id ?? null, temporary: !!chat.temporary },
      ...list,
    ])
    setConversations((all) => ({ ...all, [chat.id]: { ...emptyConv(), loaded: true, meta: metaOf(chat) } }))
    setDraftPersona(null)
    setDraftManner(null)
    setDraftTemporary(false)
    await handOverConnections(chat.id)
    created?.(chat.id)
    rememberActive(chat.id)
    return chat.id
  }, [draftPersona, draftTemporary, draftManner, rememberActive])

  /**
   * Send a message, or (mode) answer the last own message again ("Regenerate": the server
   * drops the answers after it), edit an own message (it changes, everything after it is
   * answered anew, no branches), or continue an answer cut at the length limit ("Continue").
   *
   * Rejects when the server refused it (BusyError: an answer is running; else the server's
   * reason, for example that another window wrote on in this chat and nothing was replaced) and when a new answer for "Regenerate" or "Edit" failed. The conversation is then
   * what it was before, and the caller keeps text and attachments. Resolves with false when
   * nothing was sent, also because it was stopped in time, or when an edit was stopped before the first word.
   */
  const send = useCallback(
    async (text: string, mode: SendMode = { kind: 'message' }) => {
      const docs = mode.kind === 'message' ? (mode.documents ?? []) : []
      const images = mode.kind === 'message' ? (mode.images ?? []) : []
      const withKnowledge = mode.kind === 'message' && !!mode.wissen
      const withChats = mode.kind === 'message' && !!mode.chats
      const research = mode.kind === 'message' && !!mode.research
      const sources = mode.kind === 'message' ? (mode.sources ?? []) : []
      const skill = mode.kind === 'message' ? mode.skill : null
      const spoken = mode.kind === 'message' && !!mode.spoken
      const style = styleOf((mode.kind === 'message' && mode.chatId) || activeId)
      const profile = style.profile
      const level: ThinkingLevel = spoken ? 'off' : style.level
      const content = asked(text, docs.length, images.length)
      const needsText = mode.kind === 'message' || mode.kind === 'edit'
      if ((needsText && !content) || streamRef.current) return false
      if (mode.kind !== 'message' && !activeId) return false
      let id = (mode.kind === 'message' && mode.chatId) || activeId
      if (id && remoteChats.current.has(id)) throw new BusyError()
      const ctrl = new AbortController()
      abortRef.current = ctrl
      const pendingStream: StreamState = { chatId: id ?? '', phase: 'sending', note: research ? RESEARCH_NOTE : withKnowledge ? KNOWLEDGE_NOTE : withChats ? CHATS_NOTE : null, waitSeconds: null, waitAt: Date.now(), stopping: false }
      streamRef.current = pendingStream
      setStream(pendingStream)
      setOutcome(null)
      const endStream = () => {
        if (abortRef.current === ctrl) abortRef.current = null
        if (stopRetry.current === ctrl) stopRetry.current = null
        window.clearTimeout(stopTimer.current)
        streamRef.current = null
        setStream(null)
      }
      if (!id) {
        try {
          id = await start(content, mode.kind === 'message' ? mode.created : undefined)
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
      /** The conversation before this request, to put back if the server refuses it. */
      const before = convRef.current[chatId]?.messages ?? []
      const started: StreamState = { ...pendingStream, chatId, stopping: streamRef.current?.stopping ?? false }
      streamRef.current = started
      setStream(started)
      const userMsg: UiMessage = {
        key: nextKey(),
        role: 'user',
        content,
        created_at: new Date().toISOString(),
        thinking_requested: level !== 'off',
        thinking_level: level,
        profile,
        ...(docs.length ? { documents: docs } : {}),
        ...(images.length ? { images } : {}),
        ...(mode.kind === 'message' && (withKnowledge || research) ? { knowledge_folders: mode.folders } : {}),
        ...(research ? { research: researchStart() } : {}),
        ...(sources.length ? { chat_sources: sources } : {}),
        ...(skill ? { skill } : {}),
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
          const kept = c.messages.slice(0, last + 1)
          if (last >= 0) kept[last] = { ...kept[last], answer_versions: withVersions(c.messages, last) }
          return { ...c, messages: [...kept, assistant] }
        })
      } else if (mode.kind === 'edit') {
        // the edited message changes in place; everything after it makes way for the new answer
        patchConv(chatId, (c) => {
          const at = c.messages.findIndex((m) => m.id === mode.messageId || m.key === mode.messageId)
          if (at < 0) return c
          const edited: UiMessage = {
            ...c.messages[at],
            content,
            answer_versions: content === c.messages[at].content ? withVersions(c.messages, at) : undefined,
            edited_at: content !== c.messages[at].content ? new Date().toISOString() : c.messages[at].edited_at,
          }
          return { ...c, messages: [...c.messages.slice(0, at), edited, assistant], meta: { ...c.meta, interrupted_edit: null } }
        })
      } else if (mode.kind === 'continue') {
        // the cut answer streams on in place
        patchConv(chatId, (c) => ({ ...c, messages: c.messages.map((m) => (m.key === aKey ? { ...m, pending: true, error: null, stopped: false, interrupted: false } : m)) }))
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
      /** Refused, or failed with the old messages back in place: the caller shows the reason. */
      let refused: Error | null = null
      /** "Regenerate" and "Edit" without a new answer: the server put the old messages back. */
      let putBack = false
      let unsent = false
      const replaces = mode.kind === 'regenerate' || mode.kind === 'edit'
      const onEvent = (ev: SseEvent) => {
        if (!gate.accept(ev.id)) return
        if (gate.run) ownRuns.current.add(gate.run)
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
                  ? { ...m, wissen: Array.isArray(data.wissen) ? data.wissen : undefined, wissen_hinweis: data.hinweis ?? null }
                  : m,
              ),
            }))
            setStream((s) => (s && (s.note === KNOWLEDGE_NOTE || s.note === CHATS_NOTE) ? { ...s, note: null } : s))
            break
          }
          case 'documents': {
            // which parts of long documents go along with this question
            const data = (ev.data ?? {}) as { documents?: Partial<ChatDocument>[]; document_parts?: DocumentPart[] }
            const target = mode.kind === 'edit' ? mode.messageId : userMsg.key
            patchConv(chatId, (c) => {
              const known = new Map(c.messages.flatMap((m) => m.documents ?? []).map((d) => [d.id, d]))
              return {
                ...c,
                messages: c.messages.map((m) => (m.key === target || (!!m.id && m.id === target) ? {
                  ...m,
                  documents: m.documents?.map((d) => ({ ...d, ...data.documents?.find((now) => now.id === d.id) })),
                  document_parts: data.document_parts?.map((p) => ({ ...p, original: known.get(p.id)?.original })),
                } : m)),
              }
            })
            break
          }
          case 'research': {
            const found = parseResearch(ev.data)
            const target = mode.kind === 'edit' ? mode.messageId : userMsg.key
            patchConv(chatId, (c) => ({ ...c, messages: withResearch(c.messages, found, (m) => m.key === target || (!!m.id && m.id === target)) }))
            // the card says what is going on; a wait or a load it was in is over
            phaseNow = 'sending'
            setStream((s) => s && { ...s, phase: 'sending', note: found?.state === 'running' ? RESEARCH_NOTE : null, waitSeconds: null })
            break
          }
          case 'condense': {
            // the older part becomes a short version first; the answer follows in the same run
            const data = ev.data as { state?: string; condensed?: CondensedPart[] } | null
            const now = data?.condensed
            if (Array.isArray(now)) patchConv(chatId, (c) => ({ ...c, meta: { ...c.meta, condensed: now } }))
            phaseNow = 'sending'
            setStream((s) => s && { ...s, phase: 'sending', note: data?.state === 'running' ? CONDENSE_NOTE : null, waitSeconds: null })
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
          case 'reading': {
            // the model has the question: nothing is waited for or loaded any more
            phaseNow = 'reading'
            const read = { share: readShare(ev.data), at: Date.now() }
            setStream((s) => s && (s.phase === 'reading' ? { ...s, read } : { ...s, phase: 'reading', note: null, waitSeconds: null, waitAt: read.at, read }))
            break
          }
          case 'werkzeug':
            // Qwen writes a tool call (hidden): "Ordering an image …" until the answer ends
            setStream((s) => s && { ...s, note: TOOL_NOTE })
            break
          case 'skill':
            // the model fetched one of the saved instructions and writes on with it
            patchAssistant((m) => withSkill(m, ev.data))
            break
          case 'call':
            batcher.flush()
            patchAssistant((m) => withCall(m, ev.data))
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
            setOutcome(info.stopped ? 'stopped' : 'done')
            putBack = replaces && !info.id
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
                skills: info.skills ?? m.skills,
                auftraege: info.auftraege ?? m.auftraege,
                auftraege_zu_viele: info.zuViele ?? m.auftraege_zu_viele,
                note_suggestions: info.notes ?? m.note_suggestions,
                calls: info.calls ?? m.calls,
              }))
            }
            patchConv(chatId, (c) => ({ ...c, meta: withDone(c.meta, info) }))
            break
          }
          case 'error':
            ended = true
            batcher.flush()
            setOutcome('failed')
            putBack = replaces
            if (replaces) refused = new Error(detailText(ev.data, t('chat.answer.failed')))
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
        setOutcome(null)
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
          // newer messages this page has not seen must not disappear with the ones it replaces
          const seen = { last_message_id: lastId(before) }
          const think = { thinking: level !== 'off', thinking_level: level }
          const target =
            mode.kind === 'regenerate'
              ? ['regenerate', { ...seen, ...(mode.model ? { model: mode.model } : {}) }]
              : mode.kind === 'continue'
                ? ['continue', {}]
                : mode.kind === 'edit'
                  ? [`messages/${encodeURIComponent(mode.messageId)}/edit`, { content, ...think, profile, ...seen }]
                  : [
                      'messages',
                      {
                        content,
                        ...think,
                        profile,
                        ...(docs.length ? { documents: docs.map((d) => d.id) } : {}),
                        ...(images.length ? { images: images.map((im) => im.id) } : {}),
                        ...(withKnowledge ? { wissen: true, folders: mode.folders } : {}),
                        ...(research ? { research: true, folders: mode.folders } : {}),
                        ...(sources.length ? { chat_sources: sources.map((s) => s.id) } : {}),
                        ...(withChats ? { chats: true } : {}),
                        ...(skill ? { skill: skill.id } : {}),
                        ...(spoken ? { spoken: true } : {}),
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
          setOutcome('stopped')
          patchAssistant((m) => ({ ...m, pending: false, stopped: true }))
        } else if (err instanceof ApiError && err.code === 'busy') {
          // an answer is already running in this chat (e.g. after a dropped connection)
          busy = true
          resync = true
          setOutcome('failed')
          patchConv(chatId, (c) => ({ ...c, messages: before }))
        } else if (err instanceof ApiError && err.code === 'stopped') {
          // the server was still looking for what goes along with the question: it is not in the chat
          unsent = true
          setOutcome('stopped')
          patchConv(chatId, (c) => ({ ...c, messages: before }))
        } else if (err instanceof ApiError || err instanceof OfflineError) {
          // nothing was saved: back to what was there. Not reachable: once it is, look again
          refused = err
          setOutcome('failed')
          if (err instanceof OfflineError) remoteChats.current.add(chatId)
          patchConv(chatId, (c) => ({ ...c, messages: before }))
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
      } else if (refused || putBack || unsent) {
        // show what the server really has, not what this page assumed
        syncRef.current(chatId)
      } else if (ended) {
        // ids of the messages sent here (edit, "Merken") and the server's context count
        api
          .chat(chatId)
          .then((chat) => {
            if (streamRef.current?.chatId === chatId) return
            // another window already asked the next question
            if (chat.generating) return void syncRef.current(chatId)
            const saved = chat.messages ?? []
            patchConv(chatId, (c) => ({
              ...c,
              meta: metaOf(chat),
              // more than this page knew: the server put messages back that a full disk had held up
              messages: saved.length > c.messages.length ? fromServer(saved, c.messages) : withIds(c.messages, saved),
            }))
          })
          .catch(() => {})
      }
      if (busy) throw new BusyError()
      if (refused) throw refused
      return !unsent && !(putBack && mode.kind === 'edit')
    },
    [activeId, styleOf, start, patchConv, reloadChats],
  )

  const stop = useCallback(async () => {
    const s = streamRef.current
    if (!s) {
      // an answer started in another window or before a reload: the server writes it
      if (!activeId || !remoteChats.current.has(activeId)) return
      await api.stopChat(activeId)
      await syncRef.current(activeId)
      return
    }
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
  }, [activeId])

  /** What the chat shows changes on the server, without a new answer. */
  const exchange = useCallback(
    async (request: (chatId: string) => Promise<Chat>) => {
      if (!activeId) return
      try {
        const chat = await request(activeId)
        patchConv(activeId, (c) => ({ ...c, messages: fromServer(chat.messages, c.messages), meta: metaOf(chat) }))
      } catch (err) {
        void syncRef.current(activeId) // refused: show what the server really has
        throw err
      }
    },
    [activeId, patchConv],
  )
  /** "Use this answer": a previous answer of an own message takes the place of the current one. */
  const chooseVersion = useCallback((messageId: string, index: number) => exchange((id) => api.chooseAnswer(id, messageId, index)), [exchange])
  /** Another version of a question, with everything that followed it. */
  const switchCourse = useCallback((messageId: string, index: number) => exchange((id) => api.switchCourse(id, messageId, index)), [exchange])

  /** Only what the server knows about the chat besides its messages: its fill, and what is condensed. */
  const refreshMeta = useCallback(async (id: string) => {
    if (!convRef.current[id]?.loaded || streamRef.current?.chatId === id) return
    try {
      const chat = await api.chat(id)
      if (streamRef.current?.chatId !== id) patchConv(id, (c) => ({ ...c, meta: metaOf(chat) }))
    } catch {
      /* the next answer brings it */
    }
  }, [patchConv])

  /** A persona was changed or deleted: what it sets counts at once in the chats that have it, and in the next new one. */
  const personasChanged = useCallback((list: Persona[]) => {
    setDraftPersona((p) => {
      const now = p && list.find((one) => one.id === p.id)
      return now ? { ...p, style: styleFrom(now) } : null
    })
    for (const [id, c] of Object.entries(convRef.current)) if (c.meta.persona_id) void refreshMeta(id)
  }, [refreshMeta])

  /** "Discard" for an edit that broke off. */
  const discardEdit = useCallback(async () => {
    if (!activeId) return
    await api.discardEdit(activeId)
    patchConv(activeId, (c) => ({ ...c, meta: { ...c.meta, interrupted_edit: null } }))
  }, [activeId, patchConv])

  /** Persona of the open chat (or of the next new chat); null = Standard. */
  const setChatPersona = useCallback(
    async (persona: Persona | null) => {
      const id = activeId
      const style = persona && styleFrom(persona)
      if (!id) return setDraftPersona(persona && style && { id: persona.id, style })
      const { persona_id, persona_style } = convRef.current[id]?.meta ?? emptyMeta()
      patchConv(id, (c) => ({ ...c, meta: { ...c.meta, persona_id: persona?.id ?? null, persona_style: style } }))
      try {
        await api.setChatPersona(id, persona?.id ?? null)
      } catch (err) {
        patchConv(id, (c) => ({ ...c, meta: { ...c.meta, persona_id, persona_style } }))
        throw err
      }
    },
    [activeId, patchConv],
  )

  /** Manner of answering of the open chat (or of the next new chat). */
  const setChatManner = useCallback(
    async (manner: string) => {
      const id = activeId
      if (!id) return setDraftManner(manner)
      const before = convRef.current[id]?.meta.manner ?? null
      patchConv(id, (c) => ({ ...c, meta: { ...c.meta, manner } }))
      try {
        await chatViewApi.setManner(id, manner)
      } catch (err) {
        patchConv(id, (c) => ({ ...c, meta: { ...c.meta, manner: before } }))
        throw err
      }
    },
    [activeId, patchConv],
  )

  // unseen answers and the archive (chatShelf.ts)
  useShelfNews(setChats, reloadChats)

  // over the status stream: an answer started or ended in some window. `missed`: the stream was
  // interrupted, so there may have been news
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ id?: unknown; generating?: unknown; run?: unknown; last_message_id?: unknown; missed?: unknown; deleted?: unknown; condensed?: unknown; unsaved?: unknown }>).detail
      if (d?.missed) {
        // an answer that was on its way when the connection broke: is it still?
        for (const id of remoteChats.current) if (!attachments.current.has(id)) void syncRef.current(id)
        return catchUp(activeId)
      }
      if (typeof d?.id !== 'string') return
      if (d.condensed === true) return void refreshMeta(d.id)
      if (typeof d.unsaved === 'boolean' && convRef.current[d.id] && !!convRef.current[d.id].meta.unsaved !== d.unsaved) {
        const unsaved = d.unsaved
        patchConv(d.id, (c) => ({ ...c, meta: { ...c.meta, unsaved } }))
      }
      if (d.deleted === true && !ownDeletes.current.has(d.id)) {
        // the chat stays readable where it is open, and the page says why nothing can be sent
        const id = d.id
        forgetQuestions(id)
        setChats((list) => list.filter((c) => c.id !== id))
        if (convRef.current[id]) patchConv(id, (c) => ({ ...c, deleted: true }))
        return
      }
      if (typeof d.generating !== 'boolean') return
      // answers this page streams or follows itself end here on their own
      if (ownRuns.current.has(String(d.run)) || streamRef.current?.chatId === d.id || attachments.current.has(d.id)) return
      if (remoteChats.current.has(d.id)) return d.generating ? undefined : void syncRef.current(d.id)
      if (d.generating || (d.last_message_id ?? undefined) !== lastId(convRef.current[d.id]?.messages)) catchUp(d.id)
      if (!d.generating) void reloadChats()
    }
    window.addEventListener(CHAT_EVENT, on)
    return () => window.removeEventListener(CHAT_EVENT, on)
  }, [activeId, catchUp, reloadChats, patchConv, refreshMeta])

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
   * that carries the summary, and the view switches to it, unless another chat was opened meanwhile (`shown`).
   */
  const summarize = useCallback(async (): Promise<{ id: string; shown: boolean } | null> => {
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
      void syncRef.current(chatId)
      await reloadChats()
      const shown = activeRef.current === chatId
      if (shown) rememberActive(created)
      return { id: created, shown }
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

  /** "Keep this chat": a temporary chat is saved from now on. */
  const keep = useCallback(
    async (id: string) => {
      await api.keepChat(id)
      keepOnPage(id, false)
      setChats((list) => list.map((c) => (c.id === id ? { ...c, temporary: false } : c)))
      patchConv(id, (c) => ({ ...c, meta: { ...c.meta, temporary: false } }))
    },
    [patchConv],
  )

  /** "Edit as document": the person's version takes the place of an answer. */
  const editAnswer = useCallback(
    async (chatId: string, messageId: string, content: string) => {
      const chat = await api.editAnswer(chatId, messageId, content)
      patchConv(chatId, (c) => ({ ...c, messages: fromServer(chat.messages, c.messages), meta: metaOf(chat) }))
    },
    [patchConv],
  )

  const remove = useCallback(
    async (id: string) => {
      ownDeletes.current.set(id, () => {})
      try {
        await api.deleteChat(id)
      } catch (err) {
        ownDeletes.current.delete(id)
        throw err
      }
      const back = [leaveDraft(id), leaveQueue(id)]
      if (!chats.find((c) => c.id === id)?.temporary) ownDeletes.current.set(id, () => back.forEach((put) => put()))
      forgetQuestions(id)
      remoteChats.current.delete(id)
      attachments.current.get(id)?.abort()
      resumeAt.current.delete(id)
      clearPoll(id)
      const rest = chats.filter((c) => c.id !== id)
      setChats(rest)
      const next = activeId === id ? rest.find((c) => !c.archived)?.id ?? null : activeId
      if (activeId === id) rememberActive(next)
      // the one beside takes the place of the open one: nothing is left to stand beside it
      if (besideRef.current === id || besideRef.current === next) setBesideId(null)
      setConversations((all) => {
        const next = { ...all }
        delete next[id]
        return next
      })
    },
    [activeId, chats, rememberActive, clearPoll],
  )

  /** The first message of the open chat was taken back before it went out: the page is the new chat again, with what was
   *  chosen for it. False: something was said there, or this is not known; the chat stays. */
  const unstart = useCallback(async (): Promise<boolean> => {
    const id = activeId
    const c = id ? convRef.current[id] : undefined
    if (!id || !c?.loaded || c.messages.length || queued(id).length) return false
    ownDeletes.current.set(id, () => {})
    let was: Awaited<ReturnType<typeof api.dropUnsent>>
    try {
      was = await api.dropUnsent(id)
    } catch {
      ownDeletes.current.delete(id)
      return false
    }
    setChats((list) => list.filter((chat) => chat.id !== id))
    setConversations(({ [id]: _gone, ...rest }) => rest)
    if (activeRef.current !== id) return false
    // sent again meanwhile: nothing would take it there any more, so it goes back into the field
    const again = queued(id).map((q) => q.text).join('\n\n')
    leaveQueue(id)
    if (again) setDraft(chatDraft(id), (now) => (now.trim() ? `${again}\n${now}` : again))
    setDraftPersona(was.persona_id && was.persona_style ? { id: was.persona_id, style: was.persona_style, changed: was.changed ?? undefined } : null)
    setDraftManner(was.manner ?? 'standard')
    setDraftTemporary(c.meta.temporary)
    setDraftConnections(was.connections)
    rememberActive(null)
    return true
  }, [activeId, rememberActive])

  /** A deleted chat was restored: what was written in it and not sent comes back too. */
  const restored = useCallback(async (id: string) => {
    const putBack = ownDeletes.current.get(id)
    ownDeletes.current.delete(id)
    await reloadChats()
    putBack?.()
  }, [reloadChats])

  const active = activeId ? conversations[activeId] ?? null : null
  const activeSummary = activeId ? chats.find((c) => c.id === activeId) ?? null : null

  const styleHere = styleOf(activeId)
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
    start,
    stop,
    chooseVersion,
    switchCourse,
    discardEdit,
    refreshMeta,
    personasChanged,
    /** An answer is being written in this chat by another window, or was left behind by this one. */
    remoteIn: (id: string) => !!conversations[id]?.remote,
    stream,
    outcome,
    thinkingLevel: styleHere.level,
    setThinkingLevel,
    profile: styleHere.profile,
    setProfile,
    /** Both come from the persona of this chat and count only in it. */
    styleOfPersona: styleHere.persona,
    /** Persona of the open chat, or the one picked for the next new chat. */
    persona: activeId ? (conversations[activeId]?.meta.persona_id ?? null) : (draftPersona?.id ?? null),
    setChatPersona,
    summary,
    summarize,
    cancelSummary,
    rename,
    setPinned,
    setProjekt,
    /** The open chat is a temporary one, or the next new chat will be. */
    temporary: activeId ? !!(activeSummary?.temporary ?? active?.meta.temporary) : draftTemporary,
    setDraftTemporary,
    setDraftPersona,
    keep,
    editAnswer,
    remove,
    unstart,
    restored,
    retryConversation: loadConversation,
    /** Manner of answering of the open chat; for a new chat null means: as in the settings. */
    manner: activeId ? (conversations[activeId]?.meta.manner ?? 'standard') : draftManner,
    setChatManner,
    /** The chat beside the open one, only to read (ChatBeside.tsx). */
    besideId,
    beside: besideId ? (conversations[besideId] ?? null) : null,
    setBeside: setBesideId,
  }
}

export type ChatsApi = ReturnType<typeof useChats>
