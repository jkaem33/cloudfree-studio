import { wordRate, wordsIn } from '../lib/amount'
import { clearView, hiddenBelow, useDock } from '../lib/underlap'
import { redactDraft } from '../lib/redact'
import { TEMPORARY_DRAFT, chatDraft, draftWriter, moveDraft, quotedIn, returnDraft, sentAfter, setDraft, setSentAfter, useDraft } from '../lib/drafts'
import { usePreload } from '../lib/preload'
import { useUnsaved } from '../lib/unsaved'
import type { OpenedFiles } from '../lib/openedFiles'
import { AnswerEditor } from './AnswerEditor'
import { AnswerVersions, EarlierAnswer, InterruptedEdit, Pager, useEarlierAnswer } from './AnswerVersions'
import { Collections, useFolderChoice } from './Collections'
import { Prompts, savedLabel, savedTexts } from './Prompts'
import { AutoRead, Speech, useReader } from './Speech'
import { Fragment, memo, startTransition, useCallback, useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import {
  ArrowDown,
  ArrowUp,
  AtSign,
  Brain,
  Check,
  ChevronRight,
  Copy, BookOpen,
  Download,
  Ellipsis,
  FileCode,
  FileText,
  FoldVertical,
  Gauge,
  History,
  Hourglass,
  Info,
  ImagePlus,
  ListPlus,
  Menu,
  MessageCircleDashed,
  Paperclip,
  Pencil,
  Plus,
  Pin,
  PinOff,
  Printer,
  RotateCw,
  Save,
  ScrollText,
  ScrollText as SkillIcon,
  SlidersHorizontal,
  Sparkles,
  Square,
  SquarePen,
  StepForward,
  StickyNote,
  UserRound,
  Volume2,
  WandSparkles,
  X,
} from 'lucide-react'
import { ApiError, OfflineError, api } from '../api/client'
import type { ChatDocument, KnowledgePassage, Note, Persona, SamplerProfile, Skill, ThinkingLevel } from '../api/types'
import { BusyError, CHATS_NOTE, CONDENSE_NOTE, KNOWLEDGE_NOTE, TOOL_NOTE, VISION_NOTE, asked, canContinue, type ChatsApi, type SendMode, type StreamState, type UiMessage } from '../state/chats'
import { QUEUE_MAX, enqueue, queued } from '../state/queue'
import { errorText, useStudio, type HelperState } from '../state/studio'
import { chatToMarkdown, downloadText, markdownFileName, noteDraftFrom, rememberDraft } from '../lib/chatExport'
import { approx, decimal, loadingText } from '../lib/format'
import { loadedModelName } from '../lib/models'
import { askedFormat } from '../lib/madeFormat'
import { ChatSettings, profileLabel, type SettingsTab } from './ChatSettings'
import { ChipMenu, NOTHING, ContinuedFrom, ContinuedIn, LongChatNote, MenuButton, SummaryProgress, contextLevel, type MenuEntry } from './ChatExtras'
import { ImportedFrom } from './ImportedFrom'
import { Markdown } from './Markdown'
import { SkillFromChat } from './SkillFromChat'
import { StartPage } from './StartPage'
import { ComposerDocs, DOC_ACCEPT, MessageDocs, useDocumentDrafts } from './ChatDocuments'
import { DocumentPanel, type MadeFormat, type PanelView } from './DocumentPanel'
import { ChatImageViewer, ComposerImages, IMAGE_ACCEPT, MessageImages, isImageFile, useImageDrafts } from './ChatImages'
import { DictateChip } from './Dictation'
import { TalkPanel } from './Talk'
import { TalkChip, TalkIcon } from './VoiceChips'
import { openModelsPage } from '../state/models'
import { useTalk } from '../state/talk'
import { sendsDictation } from '../lib/voicePrefs'
import { FilePicker } from './FileField'
import { KnowledgeChip, MessageSources, PassageDialog, sourceName, useKnowledgeToggle } from './Knowledge'
import { ConnectionCalls, ConnectionsChip } from './ConnectionCalls'
import { callOpen } from '../lib/connections'
import type { ChatImage } from '../api/types'
import { CHAT_FOCUS_EVENT, bestRange, focusChatMessage, highlightRanges, termRanges, type ChatFocus } from '../lib/chatSearch'
import { ModelPill } from './ModelPill'
import { OwnText } from './OwnText'
import { copyOf } from '../lib/copyAnswer'
import { openFor } from './ChatFind'
import { ModelsButton } from './ModelsButton'
import { ChatAuftraege } from './BigIdeas'
import { ProjektTag, useActiveProjekt } from './Projects'
import { slashQuery, useSlashMenu } from './SlashMenu'
import { knownNotes, sourcesApi, type NoteChoice } from '../api/sources'
import { RESEARCH_NOTE } from '../state/research'
import { MessageChats } from './ChatSources'
import { useComposerSources } from './ComposerSources'
import { NoteCard } from './Notes'
import { ProjectFoldersLine, moveKnowledge, useProjectKnowledge } from './ProjectFolders'
import { ResearchCard } from './ResearchCard'
import { COARSE_QUERY, ConfirmDialog, ErrorNote, IconButton, PHONE_QUERY, Spinner, copyText, cx, useAnnounce, useMediaQuery, useCopyAllowed, useNow, useToast, useToastClearance } from './ui'
import { useNameWithKeys } from './ShortcutKeys'
import { ChoiceContext, type ChoiceTarget } from './ChoiceBlock'
import { useChatFlow } from './useChatFlow'
import { useChatSurface, type ChatSurface } from './useChatSurface'
import { chatAction, useChatAction, useFolded } from '../lib/chatView'
import { useOffers } from '../lib/offers'
import { promptLang } from '../lib/promptTools'
import { useSteady } from '../lib/steady'
import { t as translate, useT, type MessageKey } from '../i18n'
import { ChatMeter } from './ChatMeter'
import { ChatTitle } from './ChatTitle'
import { meterFromMessages } from '../lib/meter'

/** Stable empty list, so effects that depend on the messages do not re-run every render. */
const NO_MESSAGES: UiMessage[] = []

const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

const PROFILE_HINTS: Record<SamplerProfile, MessageKey> = {
  praezise: 'chat.profile.praeziseHint',
  normal: 'chat.profile.normalHint',
  kreativ: 'chat.profile.kreativHint',
}

/** The levels with their name, their hint and what the chip says. */
const THINKING: [ThinkingLevel, MessageKey, MessageKey, MessageKey][] = [
  ['off', 'chat.thinking.off', 'chat.thinking.offHint', 'chat.composer.thinking'],
  ['short', 'chat.thinking.short', 'chat.thinking.shortHint', 'chat.thinking.shortChip'],
  ['full', 'chat.thinking.full', 'chat.thinking.fullHint', 'chat.thinking.fullChip'],
]

/** An own message being changed: its new text, and the one that stands in the chat. */
interface Edit {
  id: string
  text: string
  before: string
}

interface Props {
  chats: ChatsApi
  active: boolean
  onOpenDrawer: () => void
  /** Phone drawer open (the menu button says so to the screen reader). */
  drawerOpen?: boolean
  showMenuButton: boolean
  /** "Use in Image mode": put the helper's prompt into the image composer and switch. */
  onUsePrompt: (prompt: string) => void
  /** To the image mode, as the switch in the sidebar does. */
  onImageMode?: () => void
  /** Shell's new chat: pushes /chat (keeps the old chat in history) and focuses the composer. */
  onNewChat: () => void
  composerFocus: number
  /**
   * From the gallery ("Discuss in chat", "Critique image"): images for a new chat. With
   * `text` the message goes out right away (the critique), otherwise the images wait in the composer.
   */
  incoming?: { seq: number; images: ChatImage[]; text?: string | null } | null
  /** Files given to the Mac app: they wait in the composer of a new chat. */
  openedFiles?: OpenedFiles
}

/** A chat opens with this many messages at its end; what stands above them follows without holding up the page. */
const AT_ONCE = 30

/** The server takes at most this many characters per message (app.py, MessageIn). */
const MESSAGE_MAX = 100_000

/** Only this browser: a note that was read. */
const ANSWERS_ONLY = 'studio.answersOnly.v1'

export function ChatView({ chats, active: visible, onOpenDrawer, drawerOpen, showMenuButton, onUsePrompt, onImageMode, onNewChat, composerFocus, incoming, openedFiles }: Props) {
  const { connection, runPromptHelper, helper, chatHelper, status } = useStudio()
  const modelName = loadedModelName(status)
  const toast = useToast()
  const t = useT()
  const named = useNameWithKeys()
  const [promptsOpen, setPromptsOpen] = useState(false)
  const compact = useMediaQuery(PHONE_QUERY)
  const coarse = useMediaQuery(COARSE_QUERY)
  const { active, activeId, activeSummary, stream, outcome } = chats
  const [personas, setPersonas] = useState<Persona[]>([])
  const [settings, setSettings] = useState<{ open: boolean; tab: SettingsTab }>({ open: false, tab: 'personas' })
  /** Own message being edited in place. */
  const [edits, setEdits] = useState<Record<string, Edit>>({})
  const editing = activeId ? edits[activeId] ?? null : null
  const setEditing = useCallback((chat: string, edit: Edit | null) => setEdits(({ [chat]: _, ...rest }) => (edit ? { ...rest, [chat]: edit } : rest)), [])
  /** "Remember this": the draft note under a turn (from "merk dir …"/"remember …" or the Remember action). */
  const [noteFor, setNoteFor] = useState<{ key: string; text: string } | null>(null)
  const [dismissedNotes, setDismissedNotes] = useState<Set<string>>(() => new Set())
  /** "Send again" in the middle of a chat puts what follows aside: ask first. */
  const [confirmResend, setConfirmResend] = useState<{ id: string; content: string } | null>(null)
  // each chat has its own unsent message, and so has the new one
  /** Name of the unsent message shown here. Its attachments and what went wrong with it belong to it too. */
  const here = !activeId && chats.temporary ? TEMPORARY_DRAFT : chatDraft(activeId)
  const [text, setText] = useDraft(here)
  // a new one per chat, and after each move: what started before it follows the message, what starts later does not
  const [moves, moved] = useState(0)
  const late = useMemo(() => ({ ...draftWriter(here), moves }), [here, moves])
  // a longer text cannot be sent anyway
  const redacted = useMemo(() => status?.protection?.mode === 'enterprise' && text.length <= MESSAGE_MAX ? redactDraft(text) : text, [text, status?.protection?.mode])
  /** `again`: what the button "Try again" repeats. */
  const [errors, setErrors] = useState<Record<string, { text: string; again?: SendMode } | null>>({})
  const [notes, setNotes] = useState<Record<string, string | null>>({})
  const sendError = errors[here]
  const sendNote = notes[here]
  const setSendError = useCallback((chat: string, error: string | null, again?: SendMode) => setErrors((all) => ({ ...all, [chat]: error ? { text: error, again } : null })), [])
  const setSendNote = useCallback((chat: string, note: string | null) => setNotes((all) => ({ ...all, [chat]: note })), [])
  /** Nothing of the chat is hidden below. */
  const [atBottom, setAtBottom] = useState(true)
  /** Room below the newest question so the answer grows downward without moving the page. */
  const [tail, setTail] = useState<{ key: string; px: number } | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  /** Whose text the prompt helper works on. */
  const [helperFor, setHelperFor] = useState<string | null>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const dock = useDock(wrapRef)
  const pinNext = useRef(false)
  /** Documents attached in the composer (text already extracted on the server). */
  const docs = useDocumentDrafts(here)
  /** Images for Qwen to look at (only when Qwen3.6 has its image encoder). */
  const images = useImageDrafts(here)
  const vision = !!status?.llm.vision
  const noModel = status?.features?.chat?.reason === 'model_missing'
  const [shownImage, setShownImage] = useState<ChatImage | null>(null)
  /** "Knowledge": passages from your shared folders go with the question. */
  const [foldersForSearch, setFoldersForSearch] = useFolderChoice(activeId, active?.messages ?? NO_MESSAGES)
  const mayCopy = useCopyAllowed()
  const [knowledgeOn, setKnowledgeOn] = useKnowledgeToggle()
  const knowledge = status?.leerlauf?.wissen
  // Enterprise reads no folder outside its volume (the server refuses it): no switch for it either
  /** Reading own folders needs one small model that is not there yet. */
  const researchMissing = !knowledge?.available && status?.features?.knowledge?.reason === 'model_missing' && status?.protection?.mode !== 'enterprise'
  const knowledgeOffered = !!knowledge?.available && knowledge.folders > 0 && status?.protection?.mode !== 'enterprise'
  /** New answers are read aloud. */
  const reader = useReader()
  const [readAloud, setReadAloud] = useState(false)
  /** "Earlier chats": search them for the next questions, also when a question does not ask about them. */
  const [withChats, setWithChats] = useState(false)
  const [skills, setSkills] = useState<Skill[]>([])
  /** Skill chosen for the next message, per unsent message. */
  const [chosen, setChosen] = useState<Record<string, Skill | null>>({})
  const skill = chosen[here] ?? null
  const chooseSkill = useCallback((chat: string, next: Skill | null) => setChosen((all) => ({ ...all, [chat]: next })), [])
  /** For the next message only; the field is where it goes on. */
  const pickSkill = (next: Skill | null) => {
    chooseSkill(here, next)
    requestAnimationFrame(() => inputRef.current?.focus())
  }
  /** "How full is this chat?" in the menu: opens the meter. */
  const [meterAsked, setMeterAsked] = useState(0)
  /** "Choose another model": opens the list at the top. */
  const [modelAsked, setModelAsked] = useState(0)
  /** The model without tools whose note the person has closed. */
  const [answersOnly, setAnswersOnly] = useState(() => { try { return localStorage.getItem(ANSWERS_ONLY) } catch { return null } })
  /** The answer open as a document. */
  const [answerEdit, setAnswerEdit] = useState<{ chatId: string; id: string; content: string } | null>(null)
  /** The chat a skill is being made from. */
  const [skillFrom, setSkillFrom] = useState<string | null>(null)
  const [shownPassage, setShownPassage] = useState<KnowledgePassage | null>(null)
  // a gallery image for a new chat: into the composer, or (critique) straight to Qwen
  const handledIncoming = useRef(0)
  const adoptImage = images.adopt
  useEffect(() => {
    if (!incoming || incoming.seq === handledIncoming.current || activeId) return
    handledIncoming.current = incoming.seq
    let home = chatDraft(null)
    const toComposer = (note?: string) => {
      for (const im of incoming.images) adoptImage(im, home)
      if (incoming.text) setDraft(home, incoming.text)
      if (note) setSendNote(home, note)
      requestAnimationFrame(() => inputRef.current?.focus())
    }
    if (!incoming.text) {
      toComposer()
      return
    }
    pinNext.current = true
    chats
      .send(incoming.text, { kind: 'message', images: incoming.images, created: (id) => { home = chatDraft(id) } })
      .then((ok) => {
        if (!ok) toComposer(translate('chat.view.critiqueWaiting'))
      })
      .catch((err) => {
        toComposer()
        setSendError(home, errorText(err))
      })
  }, [incoming, activeId, chats, adoptImage, setSendError, setSendNote])
  const barRef = useRef<HTMLDivElement>(null)
  const filePicker = useRef<HTMLInputElement>(null)
  // The bar is one row. When it would overflow (mic, Knowledge, recording …), the style and persona
  // menus and the prompt helper fold into icon chips (`data-tight`), labels stay as aria-labels.
  // Still too wide after folding (extreme zoom), it wraps (`data-wrap`, not observed: no loop).
  useLayoutEffect(() => {
    const bar = barRef.current
    if (!bar) return
    const check = () => {
      // an open menu hangs out of the bar and would count; once it is gone, this runs again
      if (bar.querySelector('[role="menu"]')) return
      const was = bar.hasAttribute('data-tight')
      // measure the unfolded row (synchronous: no paint in between)
      bar.removeAttribute('data-wrap')
      if (was) bar.removeAttribute('data-tight')
      const tight = bar.scrollWidth > bar.clientWidth + 1
      if (tight) bar.setAttribute('data-tight', '')
      if (tight && bar.scrollWidth > bar.clientWidth + 1) bar.setAttribute('data-wrap', '')
    }
    check()
    // next frame, not inside the observer: wrapping changes the bar's own height, which inside
    // the callback would end in "ResizeObserver loop completed with undelivered notifications"
    let frame = 0
    const resize = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(check)
    })
    resize.observe(bar)
    // chips appear, vanish or change (mic recording, Knowledge chip): measure again
    const mutate = new MutationObserver(check)
    mutate.observe(bar, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class'] })
    return () => {
      cancelAnimationFrame(frame)
      resize.disconnect()
      mutate.disconnect()
    }
  }, [])
  const [dropping, setDropping] = useState(false)
  /** The document panel: an attached or sent document, or a file made from the chat. */
  const [panel, setPanel] = useState<PanelView | null>(null)
  const pane = useRef<HTMLElement>(null)
  /** What was clicked last: Safari does not focus a button on a click, so the focus alone does not name the opener. */
  const clicked = useRef<HTMLElement | null>(null)
  const opened = useRef(0)
  const opening = () => {
    const focused = document.activeElement
    return { seq: ++opened.current, opener: focused instanceof HTMLElement && focused !== document.body ? focused : clicked.current }
  }
  const openPage = useCallback(
    (doc: ChatDocument, page: number | null, choices?: ChatDocument[]) => setPanel({ type: 'document', doc, page, choices, ...opening() }),
    [],
  )
  /** The first message of a new chat gives it its id: the panel stays, it is still the same chat. */
  const keepPanel = useRef<string | null>(null)
  /** Focus to restore once the edit box is gone (keyboard users keep their place). */
  const focusAfterEdit = useRef<string | null>(null)
  /** A search hit to show once its chat is open. */
  const [found, setFound] = useState<ChatFocus | null>(null)

  const streamingHere = !!stream && (stream.chatId === activeId || (!activeId && stream.chatId === ''))
  const streamingElsewhere = !!stream && !streamingHere
  const offline = connection === 'offline'
  // the Mac is still writing an answer here that this device does not stream (e.g. after a drop)
  const remoteHere = !!active?.remote && !streamingHere
  /** An answer is on its way here, and Studio is there to be told to stop. */
  const running = (streamingHere || remoteHere) && !offline

  const title = activeSummary?.title || (activeId ? t('chat.view.chatTitle') : t('chat.view.newChat'))
  // the open chat's project (a new chat joins the active one): its context goes to Qwen
  const { list: projektList, projekt: activeProjekt } = useActiveProjekt()
  const chatProjekt = activeId ? (projektList?.find((p) => p.id === activeSummary?.projekt_id) ?? null) : activeProjekt
  const [withKnowledge, setWithKnowledge] = useProjectKnowledge(chatProjekt, here, knowledgeOn, setKnowledgeOn)
  /** The project says which folders are searched; there is nothing to choose then. */
  const projectFolders = !!chatProjekt?.folders?.length
  const refs = useComposerSources({
    here, text, setText, input: inputRef, chatId: activeId, disabled: offline || slashQuery(text) != null, onFile: docs.addFromFolder,
    knowledge: knowledge?.available && status?.protection?.mode !== 'enterprise' ? knowledge : null,
  })
  const messages = active?.messages ?? NO_MESSAGES
  /** The chat that is drawn from its beginning. A search hit may stand anywhere, so it does not wait for that. */
  const [whole, setWhole] = useState<string | null>(null)
  const start = whole === activeId || found?.chatId === activeId ? 0 : Math.max(0, messages.length - AT_ONCE)
  useEffect(() => { if (active?.loaded) startTransition(() => setWhole(activeId)) }, [activeId, active?.loaded])
  const meta = active?.meta
  const interrupted = streamingHere || remoteHere ? null : meta?.interrupted_edit
  const continuedFrom = meta?.summary && meta.summary_of ? meta.summary_of : null
  const empty = (!activeId || (!!active?.loaded && messages.length === 0)) && !streamingHere && !continuedFrom && !queued(activeId).length
  useToastClearance(wrapRef, visible, empty)
  const summaryHere = chats.summary && chats.summary.chatId === activeId ? chats.summary : null
  const ctxLevel = contextLevel(meta?.context)
  // speed and time of the answers: the server's meter (2.1), else computed from the saved stats
  const chatMeter = useMemo(() => meta?.meter ?? meterFromMessages(messages), [meta?.meter, messages])
  const persona = personas.find((p) => p.id === chats.persona) ?? null

  const { personasChanged } = chats
  const knownPersonas = useRef('')
  const loadPersonas = useCallback(async () => {
    try {
      const list = await api.personas()
      setPersonas(list)
      const [before, now] = [knownPersonas.current, JSON.stringify(list)]
      knownPersonas.current = now
      if (before && before !== now) personasChanged(list)
    } catch {
      /* the chip shows "Default"; the dialog reports errors itself */
    }
  }, [personasChanged])
  const loadSkills = useCallback(async () => {
    try {
      const list = await api.skills()
      setSkills(list)
      // the chosen one may be gone or renamed
      setChosen((all) => Object.fromEntries(Object.entries(all).map(([chat, s]) => [chat, list.find((x) => x.id === s?.id) ?? null])))
    } catch {
      /* the commands go without them; the dialog reports errors itself */
    }
  }, [])
  useEffect(() => {
    if (!visible || connection === 'offline') return
    void loadPersonas()
    void loadSkills()
  }, [visible, connection, loadPersonas, loadSkills])

  // a file dropped next to the chat (sidebar, header): App's window guard keeps Studio in the tab

  // another chat: no note draft from the previous one
  useEffect(() => {
    setNoteFor(null)
    if (!activeId || keepPanel.current !== activeId) setPanel(null)
    keepPanel.current = null
  }, [activeId])

  // a search hit in the sidebar: remember it until its chat is open
  useEffect(() => {
    const onFocus = (e: Event) => setFound((e as CustomEvent<ChatFocus>).detail)
    window.addEventListener(CHAT_FOCUS_EVENT, onFocus)
    return () => window.removeEventListener(CHAT_FOCUS_EVENT, onFocus)
  }, [])
  const foundMark = useRef<{ timer: number; clear: () => void } | null>(null)
  useEffect(() => {
    if (!found || found.chatId !== activeId || !active?.loaded) return
    const el = scroller.current
    if (!el) return
    // after "opening a chat shows its end" has run
    const raf = requestAnimationFrame(() => {
      const target = found.messageId
        ? el.querySelector<HTMLElement>(`[data-msg-id="${CSS.escape(found.messageId)}"] .msg`)
        : null
      setFound(null)
      setWhole(activeId)
      // a hit inside a document: show that page right away
      const docHit = found.document
      if (docHit) {
        const doc = messages.flatMap((m) => m.documents ?? []).find((d) => d.id === docHit.id)
        if (doc) openPage(doc, docHit.page)
      }
      if (!target) return
      if (foundMark.current) {
        window.clearTimeout(foundMark.current.timer)
        foundMark.current.clear()
      }
      const ranges = termRanges(target, found.terms)
      const best = bestRange(ranges, found.terms)
      openFor(best)
      const behavior = reduceMotion() ? 'auto' : 'smooth'
      requestAnimationFrame(() => {
        const view = clearView(el)
        // in a long message its middle is not where the words are
        if (best && target.offsetHeight > view.height * 0.8) el.scrollBy({ top: best.getBoundingClientRect().top - view.top - view.height * 0.35, behavior })
        else target.scrollIntoView({ block: 'center', behavior })
      })
      target.classList.add('is-found')
      const unmark = highlightRanges(ranges)
      const clear = () => {
        target.classList.remove('is-found')
        unmark()
      }
      foundMark.current = { clear, timer: window.setTimeout(clear, 4000) }
    })
    return () => cancelAnimationFrame(raf)
  }, [found, activeId, active?.loaded, messages, openPage])

  const openSettings = (tab: SettingsTab) => setSettings({ open: true, tab })

  /** Pixels between the end of the chat and the bottom of the screen. */
  const below = useRef(0)
  /** `scrollTop` with the newest question at the top. Who has not scrolled since then reads the answer from its beginning. */
  const pinnedAt = useRef<number | null>(null)
  const measure = useCallback(() => {
    const el = scroller.current
    if (!el?.clientHeight) return
    below.current = el.scrollHeight - el.scrollTop - el.clientHeight
    setAtBottom(hiddenBelow(el) < 40)
  }, [])
  // the chat also grows without being scrolled: an answer comes in, a picture is there, the message field gets higher
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const watch = new ResizeObserver(measure)
    watch.observe(el)
    if (el.firstElementChild) watch.observe(el.firstElementChild)
    return () => watch.disconnect()
  }, [measure])

  // opening a chat shows its end
  useLayoutEffect(() => {
    setTail(null)
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
    below.current = 0
    pinnedAt.current = null
    setAtBottom(true)
  }, [activeId, active?.loaded])
  // the messages above the end are there now: what is being read stays where it is
  useLayoutEffect(() => {
    const el = scroller.current
    if (el && !start) el.scrollTop = el.scrollHeight - el.clientHeight - below.current
  }, [start])

  // another window wrote on in this chat: the room moves to the new last answer, so nothing jumps
  useLayoutEffect(() => {
    const last = messages[messages.length - 1]
    if (tail && !pinNext.current && last?.role === 'assistant' && last.key !== tail.key && messages.some((m) => m.key === tail.key)) setTail({ ...tail, key: last.key })
  }, [messages, tail])

  // autosize the composer
  useLayoutEffect(() => {
    const ta = inputRef.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = `${Math.min(ta.scrollHeight, Math.round(window.innerHeight * 0.4))}px`
  }, [text])

  // a question was sent: pin it to the top and let the answer grow below it (no auto-scroll)
  useLayoutEffect(() => {
    if (!pinNext.current) return
    const el = scroller.current
    const lastUser = [...messages].reverse().find((m) => m.role === 'user')
    const answer = messages[messages.length - 1]
    if (!el || !lastUser || !answer || answer.role !== 'assistant') return
    const userEl = el.querySelector<HTMLElement>(`[data-turn="${CSS.escape(lastUser.key)}"]`)
    if (!userEl) return
    pinNext.current = false
    // attached images, documents and knowledge sources sit above the bubble in the same turn
    // (.msg-turn is display: contents): pin the turn's first piece, not the bubble, or they
    // end up scrolled away under the header
    // (the sr-only "You" heading comes first but has no box of its own: skip it)
    const first = userEl.parentElement?.querySelector<HTMLElement>(':scope > :not(.sr-only)') ?? userEl
    dock() // the field is empty again
    const end = userEl.offsetTop + userEl.offsetHeight
    const view = clearView(el).height
    // of a long question with its files only the end stays, so that the answer begins on the screen
    const shown = Math.min(end - first.offsetTop, Math.max(96, view * 0.45))
    setTail({ key: answer.key, px: Math.max(0, view - shown - 28 - 16 - 24) })
    const top = Math.max(0, end - shown - 16)
    pinnedAt.current = top
    requestAnimationFrame(() => {
      el.scrollTo({ top, behavior: reduceMotion() ? 'auto' : 'smooth' })
    })
  }, [messages, dock])

  // the first message moves the composer from the centre to its place at the bottom (FLIP)
  const wasEmpty = useRef(empty)
  const lastTop = useRef<number | null>(null)
  useLayoutEffect(() => {
    const wrap = wrapRef.current
    if (!wrap) return
    if (wasEmpty.current && !empty && lastTop.current != null && visible && !reduceMotion()) {
      const delta = lastTop.current - wrap.getBoundingClientRect().top
      if (Math.abs(delta) > 4)
        wrap.animate([{ transform: `translateY(${delta}px)` }, { transform: 'none' }], {
          duration: 320,
          easing: 'cubic-bezier(0.16, 1, 0.3, 1)',
        })
    }
    wasEmpty.current = empty
    lastTop.current = empty ? wrap.getBoundingClientRect().top : null
  })

  useEffect(() => {
    if (composerFocus > 0) requestAnimationFrame(() => inputRef.current?.focus())
  }, [composerFocus])

  useEffect(() => {
    if (!remoteHere) setSendNote(here, null)
  }, [remoteHere, here, setSendNote])

  // one quiet line for screen readers per phase; tokens are never announced
  const [announce, setAnnounce] = useState('')
  const wasStreaming = useRef(false)
  const phase = streamingHere ? stream?.phase : undefined
  const waitNote = streamingHere ? stream?.note : null
  useEffect(() => {
    if (phase) {
      wasStreaming.current = true
      const say: Record<string, string> = {
        waiting: translate('chat.announce.waiting'),
        loading: translate('chat.announce.loading', { name: modelName ?? translate('format.loading.noName') }),
        reading: translate('chat.answer.reading'),
        thinking: translate('chat.announce.thinking'),
        writing: translate('chat.announce.writing'),
      }
      // waiting: say what the answer waits for (image job, another answer, an unload), without the suffix
      const note = phase === 'waiting' ? waitNote?.replace(/ · .*$/, '').replace(/\.$/, '') : null
      if (note) setAnnounce(note)
      else if (phase === 'reading') {
        // mostly over in a moment
        const timer = window.setTimeout(() => setAnnounce(say.reading), READING_QUIET_MS)
        return () => window.clearTimeout(timer)
      } else if (say[phase]) setAnnounce(say[phase])
    } else if (wasStreaming.current) {
      wasStreaming.current = false
      // an error speaks for itself (role="alert"); null: the server is still writing
      setAnnounce(outcome === 'done' ? translate('chat.announce.done') : outcome === 'stopped' ? translate('chatMore.announce.stopped') : '')
    }
  }, [phase, waitNote, outcome, modelName])

  // an answer that another window or a reload left running: the line under it is no live region
  useEffect(() => {
    if (remoteHere) setAnnounce(translate('chat.view.stillAnswering'))
  }, [remoteHere, activeId])

  // the long-chat note is no live region (its numbers change after every answer):
  // say it once when the chat becomes long or full
  const lastLevel = useRef<{ chat: string | null; level: string }>({ chat: null, level: 'ok' })
  useEffect(() => {
    const prev = lastLevel.current
    lastLevel.current = { chat: activeId, level: ctxLevel }
    if (prev.chat !== activeId || prev.level === ctxLevel || meta?.continued_in) return
    const say =
      ctxLevel === 'full'
        ? translate('chat.announce.full')
        : ctxLevel === 'warn' && (prev.level === 'ok' || prev.level === 'none')
          ? translate('chat.announce.long')
          : null
    if (say) setAnnounce((a) => (a === translate('chat.announce.done') ? translate('chat.announce.doneAnd', { note: say }) : say))
  }, [activeId, ctxLevel, meta?.continued_in])

  /** Files from the picker, a drop or a paste: images to Qwen's eyes, the rest as documents. */
  const attachFiles = (files: Iterable<File>) => {
    const list = [...files]
    const pics = list.filter(isImageFile)
    const rest = list.filter((f) => !isImageFile(f))
    if (pics.length) {
      if (vision) images.add(pics)
      else toast(t('chat.view.noVision'), 'error')
    }
    if (rest.length) docs.add(rest)
  }

  // once the status says whether the chat model sees pictures
  useEffect(() => {
    if (!openedFiles?.files.length || activeId || !status) return
    openedFiles.taken(openedFiles.files)
    attachFiles(openedFiles.files)
  })

  /** Says so before anything is sent; the text stays where it is. */
  const tooLong = (msg: string) => {
    if (msg.length <= MESSAGE_MAX) return false
    setSendError(here, t('chatMore.send.tooLong', { length: msg.length, limit: MESSAGE_MAX }))
    return true
  }

  /** Another chat goes on with the unsent message, its attachments and the card of the prompt helper. */
  const carryOver = (from: string, to: string) => {
    moveDraft(from, to)
    docs.move(from, to)
    images.move(from, to)
    refs.move(from, to)
    moveKnowledge(from, to)
    setChosen(({ [from]: moving, ...rest }) => (moving ? { ...rest, [to]: moving } : rest))
    setHelperFor((chat) => (chat === from ? to : chat))
  }

  /** The next new chat becomes a temporary one, or a normal one again; what is typed goes along. */
  const switchTemporary = () => {
    carryOver(here, chats.temporary ? chatDraft(null) : TEMPORARY_DRAFT)
    chats.setDraftTemporary(!chats.temporary)
    inputRef.current?.focus()
  }
  const keepChat = async () => {
    if (!activeId) return
    try {
      await chats.keep(activeId)
      toast(t('chatTools.temporary.kept'))
      inputRef.current?.focus()
    } catch (err) {
      toast(t('chatTools.temporary.keepFailed', { error: errorText(err) }), 'error')
    }
  }

  const say = useAnnounce()
  const regenerateRef = useRef<(model?: string) => void>(() => {})
  const flow = useChatFlow({
    chats, visible, offline, busy: streamingHere || remoteHere, input: inputRef, say,
    onCondensed: () => {
      setTail(null)
      requestAnimationFrame(() => [...(scroller.current?.querySelectorAll('.condensed') ?? [])].at(-1)?.scrollIntoView({ block: 'center', behavior: reduceMotion() ? 'auto' : 'smooth' }))
    }, scroller, text, setText, onNewChat, copying: mayCopy,
    onSend: () => { pinNext.current = true },
    onRemoved: () => void chats.unstart().then((gone) => {
      if (!gone) return
      const next = chats.temporary ? TEMPORARY_DRAFT : chatDraft(null)
      carryOver(here, next)
      late.follow(next)
      talkFollows(next)
      moved((n) => n + 1)
    }),
    regenerate: useCallback((model?: string) => regenerateRef.current(model), []),
  })

  // a spoken conversation takes the place of the message field while it runs (Talk.tsx)
  const { talking, start: startTalk, end: endTalk, follow: talkFollows } = useTalk(here, visible, useCallback(() => {
    requestAnimationFrame(() => inputRef.current?.focus())
  }, []))
  const inField = asked(text, docs.ready.length, images.ready.length)
  const lastQuestion = messages.findLast((m) => m.role === 'user')
  /** After a reload: Studio has this message already, and still looks for what goes along with it. */
  const underway = remoteHere && !!lastQuestion && !lastQuestion.id && lastQuestion.content === inField
  const clearSent = useEffectEvent(() => {
    const after = sentAfter(here)
    if (!after || streamingHere) return
    const sent = messages.slice(messages.findIndex((m) => m.id === after) + 1).find((m) => m.id && m.role === 'user' && m.content === inField)
    const unknown = (ready: { id: string }[], there: { id: string }[] = []) => ready.some((f) => !there.some((t) => t.id === f.id))
    if (!sent || unknown(docs.ready, sent.documents) || unknown(images.ready, sent.images)) return
    setSentAfter(here, null)
    setText('')
    setSendError(here, null)
    docs.take()(true)
    images.take()(true)
    refs.take()(true, here)
  })
  useEffect(() => clearSent(), [here, messages, inField, streamingHere])
  /**
   * `said`: spoken, not typed; what stands in the field stays there. True once the answer is complete.
   * While an answer runs, the message waits; `now` stops that answer first.
   */
  const submit = async (said?: string, now?: 'now') => {
    const msg = (said ?? text).trim()
    const attached = docs.ready
    const pics = images.ready
    if ((!msg && attached.length === 0 && pics.length === 0) || docs.uploading || images.uploading || offline || underway) return
    const waits = !!stream || remoteHere || flow.condensing
    if (waits && said !== undefined) return
    if (tooLong(msg)) return
    setSendError(here, null)
    setSendNote(here, null)
    setSentAfter(here, null)
    // back into the field of its chat, before anything written there meanwhile
    let home = here
    const quotes = quotedIn(here)
    const putBack = () => {
      returnDraft(home, (now) => (now.trim() ? `${msg}\n${now}` : msg), quotes)
      chooseSkill(home, skill)
    }
    const created = (id: string) => {
      keepPanel.current = id
      carryOver(home, chatDraft(id))
      home = chatDraft(id)
      late.follow(home)
      talkFollows(home)
      moved((n) => n + 1)
    }
    const mode = { documents: attached, images: pics, wissen: knowledgeOffered && withKnowledge, folders: projectFolders ? undefined : foldersForSearch, chats: withChats, sources: refs.chosen, research: refs.research, skill }
    const first = now === 'now'
    if (waits && activeId && queued(activeId).length >= QUEUE_MAX) return void setSendNote(here, t('flow.queue.full', { count: QUEUE_MAX }))
    if (said === undefined) setText('')
    chooseSkill(home, null)
    pinNext.current = !waits
    // the attachments move onto the message right away (not only once the answer is done)
    const sentImages = images.take()
    const sentDocs = docs.take()
    const sentRefs = refs.take()
    let ok = false
    try {
      if (waits) {
        // the message waits in its chat and goes out by itself (state/queue.ts)
        ok = enqueue(activeId ?? await chats.start(asked(msg, attached.length, pics.length), created), msg, mode, first)
        if (first && activeId) flow.steer()
        else say(t('flow.queue.announced'))
        return
      }
      ok = await chats.send(msg, { ...mode, kind: 'message', spoken: said !== undefined, created })
      if (!ok) putBack()
    } catch (err) {
      pinNext.current = false
      putBack()
      if (err instanceof OfflineError) setSentAfter(home, messages.findLast((m) => m.id)?.id ?? '-')
      if (err instanceof BusyError) setSendNote(home, err.message)
      else setSendError(home, errorText(err))
    } finally {
      // not sent (error, or nothing went out): they come back to the composer
      sentImages(ok)
      sentDocs(ok)
      sentRefs(ok, home)
    }
    return ok
  }
  // "Send right after dictating": only in the chat where the dictation began
  const submitLatest = useRef({ here, submit })
  submitLatest.current = { here, submit }
  const afterDictation = (words: string) => {
    if (!sendsDictation(words)) return
    // the text is in the field with the next drawing of the page
    requestAnimationFrame(() => { if (submitLatest.current.here === here) void submitLatest.current.submit() })
  }

  // Stop works for every answer in this chat, also one that another window or a reload left running
  const [stoppingRemote, setStoppingRemote] = useState(false)
  const stopping = streamingHere ? !!stream?.stopping : stoppingRemote
  const stop = async () => {
    if (streamingHere) return void chats.stop()
    setStoppingRemote(true)
    try {
      await chats.stop()
    } catch (err) {
      setSendError(here, errorText(err))
    } finally {
      setStoppingRemote(false)
    }
  }
  // Escape stops too, but only from the message field or the page itself: elsewhere it closes
  // the menu, dialog or panel that has the focus
  const stopRef = useRef<(() => void) | null>(null)
  stopRef.current = visible && !drawerOpen && !stopping && running ? () => void stop() : null
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented || e.isComposing || !stopRef.current) return
      if ((e.target !== document.body && e.target !== inputRef.current) || document.querySelector('dialog[open]')) return
      e.preventDefault()
      stopRef.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  /** One branch per click: a second click while the first request runs would make a twin. */
  const [branching, setBranching] = useState(false)
  const branchFrom = async (messageId: string) => {
    if (!activeId || branching) return
    setBranching(true)
    try {
      const branch = await api.branchChat(activeId, messageId)
      await chats.reloadChats()
      chats.selectChat(branch.id)
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setBranching(false)
    }
  }

  const canResend = !stream && !offline && !remoteHere && !active?.remote && !active?.deleted && !summaryHere?.running && !flow.condensing

  /** Answer again, edit or continue: same error handling as sending. */
  const run = async (text: string, mode: SendMode, pin = true) => {
    if (!canResend) return false
    setSendError(here, null)
    setSendNote(here, null)
    pinNext.current = pin
    try {
      return await chats.send(text, mode)
    } catch (err) {
      pinNext.current = false
      if (err instanceof BusyError) setSendNote(here, err.message)
      // a changed question comes back in its box, with the button to send it
      else setSendError(here, errorText(err), mode.kind === 'regenerate' || mode.kind === 'continue' ? mode : undefined)
      return false
    }
  }

  // a stored question without an answer (server lost it): answer it where it stands.
  // The last one is answered again; one in the middle replaces what follows (after a confirm).
  const resend = (m: UiMessage, index: number) => {
    const after = messages.length - 1 - index
    if (after === 0) void run('', { kind: 'regenerate' })
    else if (m.id) setConfirmResend({ id: m.id, content: m.content })
  }

  // "Answer again": the last answer makes way for a new one
  const regenerate = (model?: string) => void run('', { kind: 'regenerate', ...(model ? { model } : {}) })
  regenerateRef.current = regenerate
  // "Continue": the answer was cut at the length limit
  const continueAnswer = () => void run('', { kind: 'continue' }, false)

  const submitEdit = async () => {
    if (!editing || !activeId) return
    const msg = editing.text.trim()
    if (!msg || tooLong(msg)) return
    focusAfterEdit.current = '#composer-input'
    setEditing(activeId, null)
    // not sent: the box comes back in its chat, also when another one is open by then
    if (!(await run(msg, { kind: 'edit', messageId: editing.id }))) setEditing(activeId, editing)
  }
  /** No edit box can show the changed question any more: its text goes into the message field. */
  const keepEdit = (chat: string, changed: string) => setDraft(chat, (now) => (now.trim() ? `${now}\n${changed}` : changed))
  useEffect(() => {
    if (!editing || !activeId || !active?.loaded || messages.some((m) => m.id === editing.id)) return
    // another window replaced the question that is being changed here
    setEditing(activeId, null)
    keepEdit(here, editing.text)
    setSendError(here, translate('chatMore.editGone'))
  }, [editing, setEditing, activeId, active?.loaded, messages, here, setSendError])
  // an edit that was started in any chat, but not what stands there anyway
  useUnsaved(chats.chats.some(({ id }) => edits[id] && edits[id].text !== edits[id].before))
  const cancelEdit = () => {
    if (editing) focusAfterEdit.current = `[data-msg-id="${CSS.escape(editing.id)}"] [data-act="edit"]`
    if (activeId) setEditing(activeId, null)
  }
  // after the edit box closes: back to the pencil (cancel) or to the composer (sent)
  useEffect(() => {
    const sel = focusAfterEdit.current
    if (editing || !sel) return
    focusAfterEdit.current = null
    requestAnimationFrame(() => scroller.current?.parentElement?.querySelector<HTMLElement>(sel)?.focus())
  }, [editing])

  const pickPersona = async (p: Persona | null) => {
    try {
      await chats.setChatPersona(p)
    } catch (err) {
      toast(t('chat.view.personaFailed', { error: errorText(err) }), 'error')
    }
  }

  const exportMarkdown = () =>
    chatToMarkdown(title, messages.filter((m) => !m.pending), {
      persona: persona?.name ?? null,
      summary: meta?.summary ?? null,
      summary_of: meta?.summary_of ?? null,
    })

  /** `suggestion`: the id of a note the model suggested (Notes.tsx). */
  const saveNote = async (text: string, projektId: string | null, choice: NoteChoice, suggestion?: string): Promise<Note[] | void> => {
    let note: Note | null
    try {
      note = suggestion && activeId
        ? (await sourcesApi.decideNote(activeId, suggestion, { action: 'save', text, projekt_id: projektId, ...choice })).note
        : await sourcesApi.addNote(text, projektId, choice)
    } catch (err) {
      const known = knownNotes(err)
      if (known) return known
      throw new Error(errorText(err), { cause: err })
    }
    const done = suggestion ?? noteDraft?.key
    if (done) setDismissedNotes((d) => new Set(d).add(done))
    if (!suggestion) setNoteFor(null)
    if (note?.before && choice.replaces) {
      const { id } = note
      toast(t('sources.notes.replaced'), 'neutral', {
        label: t('common.action.undo'),
        onClick: () => void sourcesApi.restoreNote(id).then(() => toast(t('sources.notes.restored')), (err) => toast(errorText(err), 'error')),
      })
      return
    }
    toast(t('chat.view.noteSaved'), 'neutral', {
      label: t('chat.view.notes'),
      onClick: () => openSettings('notizen'),
    })
  }

  const summarize = async () => {
    if (!activeId || stream) return
    setSendError(here, null)
    const next = await chats.summarize()
    // a full chat takes no message any more: what was typed goes on in the new one
    if (!next) return
    carryOver(here, chatDraft(next.id))
    late.follow(chatDraft(next.id))
    moved((n) => n + 1)
    if (!next.shown) toast(t('chat.summary.ready'), 'neutral', { label: t('common.action.open'), onClick: () => chats.selectChat(next.id) })
  }

  const helperFromComposer = async () => {
    const idea = text.trim()
    if (!idea) {
      inputRef.current?.focus()
      return
    }
    const quotes = quotedIn(here)
    setText('')
    setHelperFor(here)
    // nothing came of it (failed, cancelled): the words come back
    if (!(await runPromptHelper(idea, 'chat'))) late.write((now) => (now.trim() ? `${idea}\n${now}` : idea), quotes)
  }
  const helperHere = !!chatHelper && helperFor === here && (chatHelper.running || !!chatHelper.result || !!chatHelper.error)

  const chatFull = ctxLevel === 'full' && !meta?.context?.condenses
  const typed = usePreload({
    draft: here, chatId: activeId, text, pictures: images.ready.length, documents: docs.ready.length,
    knowledge: knowledgeOffered && withKnowledge,
    blocked: offline || !!stream || remoteHere || chatFull || !!summaryHere?.running,
  })
  /** Something is written that could go out, now or after the running answer. */
  const written =
    (!!text.trim() || docs.ready.length > 0 || images.ready.length > 0) &&
    !docs.uploading && !images.uploading && !offline && !chatFull && !summaryHere?.running && !underway
  const waiting = !!stream || remoteHere || flow.condensing
  // which documents an answer's "(p. 3)" points to: those of the nearest own message before it, and first of all those
  // that question got more of
  const partDocs = useRef(new WeakMap<UiMessage, ChatDocument[]>())
  const answerDocs = useMemo(() => {
    const map = new Map<string, ChatDocument[]>()
    const known = new Map<string, ChatDocument>()
    let last: ChatDocument[] | null = null
    let docs: ChatDocument[] | null = null
    for (const m of messages) {
      if (m.role === 'user') {
        m.documents?.forEach((d) => known.set(d.id, d))
        if (m.documents?.length) last = m.documents
        docs = last
        if (!m.document_parts?.length) continue
        const parts = m.document_parts.flatMap((p) => known.get(p.id) ?? [])
        // the same list as before: a new one would draw every answer again
        docs = partDocs.current.get(m) ?? [...parts, ...(last ?? []).filter((d) => !parts.includes(d))]
        partDocs.current.set(m, docs)
      } else if (m.role === 'assistant' && docs) map.set(m.key, docs)
    }
    return map
  }, [messages])
  // which passages an answer's "[W1]" points to: those of the own message right before it
  const answerSources = useMemo(() => {
    const map = new Map<string, KnowledgePassage[]>()
    let last: KnowledgePassage[] = []
    for (const m of messages) {
      if (m.role === 'user') last = m.wissen ?? []
      else if (last.length) map.set(m.key, last)
    }
    return map
  }, [messages])
  const lastAssistantKey = [...messages].reverse().find((m) => m.role === 'assistant')?.key

  // "merk dir …" / "remember …" in the newest question: offer to keep it as a note once the answer is there
  const autoNote = useMemo(() => {
    const last = messages[messages.length - 1]
    const q = messages[messages.length - 2]
    if (!last || last.role !== 'assistant' || last.pending || !q || q.role !== 'user') return null
    const draft = rememberDraft(q.content)
    return draft ? { key: q.key, text: draft } : null
  }, [messages])
  // the model may suggest one itself; one card is enough, and what was refused does not come back in other words
  const suggested = messages[messages.length - 1]?.note_suggestions
  const suggestion = !noteFor && suggested?.find((s) => s.state === 'open' && !dismissedNotes.has(s.id))
  const noteDraft = noteFor ?? (autoNote && !suggested?.length && !dismissedNotes.has(autoNote.key) ? autoNote : null)
  const refuseNote = (id: string) => {
    setDismissedNotes((d) => new Set(d).add(id))
    // not reachable: it may come again
    if (activeId) void sourcesApi.decideNote(activeId, id, { action: 'refuse' }).catch(() => {})
  }
  /** An earlier chat a question came with. It may be gone by now. */
  const openSourceChat = async (id: string) => {
    try {
      await api.chat(id)
      chats.selectChat(id)
    } catch (err) {
      toast(err instanceof ApiError && err.status === 404 ? t('sources.chats.gone') : errorText(err), 'error')
    }
  }

  const unsaved = useRef<{ chat: string | null; is: boolean }>({ chat: null, is: false })
  useEffect(() => {
    const before = unsaved.current
    unsaved.current = { chat: activeId, is: !!meta?.unsaved }
    if (before.chat !== activeId || !before.is || !meta || meta.unsaved) return
    toast(translate('chat.unsaved.saved'))
    setSendError(here, null) // a question was refused for the same reason
  }, [activeId, meta, toast, here, setSendError])

  const pinned = !!activeSummary?.pinned
  const temporaryHere = !!activeId && chats.temporary
  /** Search, questions, a second chat, the view, the manner and what Studio says beside this chat. */
  const surface = useChatSurface({
    chats, visible, phone: compact, pane, scroller, input: inputRef, home: here, text, setText, busy: streamingHere || remoteHere, pinnedAt,
    panelOpen: !!panel, closePanel: () => setPanel(null), editManners: () => openSettings('manners'),
  })
  /** The answer to a question with buttons goes out at once; what stands in the field stays there. */
  const answerChoice = (answer: string) => void run(answer, { kind: 'message', wissen: knowledgeOffered && withKnowledge, folders: projectFolders ? undefined : foldersForSearch, chats: withChats })
  const openMade = (format: MadeFormat, messageId: string | null = null) => {
    if (activeId) setPanel({ type: 'made', chatId: activeId, messageId, name: messageId ? t('chat.docs.answerFile', { title }) : title, format, ...opening() })
  }
  /** What the messages can do. Always the same object, so that typing does not draw them all again. */
  const act = useSteady<TurnActions>({
    usePrompt: onUsePrompt,
    regenerate: () => regenerate(),
    continueAnswer,
    answerChoice,
    focusInput: () => inputRef.current?.focus(),
    openFile: (m) => openMade(askedFormat(messages[messages.findIndex((x) => x.key === m.key) - 1]?.content), m.id),
    editAnswer: (m) => { if (activeId && m.id) setAnswerEdit({ chatId: activeId, id: m.id, content: m.content }) },
    branch: (m) => { if (m.id) void branchFrom(m.id) },
    edit: (m, text) => { if (activeId && m.id) setEditing(activeId, { id: m.id, text, before: m.content }) },
    cancelEdit,
    submitEdit: () => void submitEdit(),
    discardEdit: chats.discardEdit,
    remember: (m) => setNoteFor({ key: m.key, text: noteDraftFrom(m.content) }),
    resend: (m) => resend(m, messages.findIndex((x) => x.key === m.key)),
    chooseVersion: async (m, index) => {
      if (!m.id) return
      await chats.chooseVersion(m.id, index)
      // the button that did it is gone
      requestAnimationFrame(() => scroller.current?.querySelector<HTMLElement>(`[data-msg-id="${CSS.escape(m.id!)}"] + .msg-turn .pager [data-step="-1"]`)?.focus({ preventScroll: true }))
    },
    switchCourse: (m, index) => {
      if (m.id) chats.switchCourse(m.id, index).catch((err: unknown) => toast(t('chatMore.pager.failed', { error: errorText(err) }), 'error'))
    },
    openChat: (id) => void openSourceChat(id),
  })
  const answered = !!activeId && messages.some((m) => m.role === 'assistant' && !m.pending)
  const allHeaderItems: MenuEntry[] = [
    temporaryHere ? {
      key: 'keep',
      label: t('chatTools.temporary.keep'),
      icon: <Save width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: !!active?.deleted,
      onSelect: () => void keepChat(),
    } : {
      key: 'pin',
      label: pinned ? t('chat.menu.unpin') : t('chat.menu.pin'),
      name: t(pinned ? 'find.unpinChat' : 'find.pinChat'),
      icon: pinned ? (
        <PinOff width={15} height={15} strokeWidth={1.75} aria-hidden />
      ) : (
        <Pin width={15} height={15} strokeWidth={1.75} aria-hidden />
      ),
      disabled: !activeId,
      onSelect: async () => {
        if (!activeId) return
        try {
          await chats.setPinned(activeId, !pinned)
          toast(pinned ? t('chat.menu.unpinned') : t('chat.menu.pinned'))
        } catch (err) {
          toast(t(pinned ? 'chat.menu.unpinFailed' : 'chat.menu.pinFailed', { error: errorText(err) }), 'error')
        }
      },
    },
    surface.menu.find,
    {
      key: 'shorten',
      separated: true,
      label: t('flow.condense.group'),
      hint: t('flow.condense.groupHint'),
      icon: <FoldVertical width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: !answered || !canResend,
      onSelect: NOTHING,
      items: [
        flow.condenseMenu,
        {
          key: 'sum',
          label: t('chat.menu.summarize'),
          hint: t('chat.menu.summarizeHint'),
          icon: <ScrollText width={15} height={15} strokeWidth={1.75} aria-hidden />,
          disabled: !answered || !canResend || !!meta?.continued_in,
          onSelect: () => void summarize(),
        },
      ],
    },
    {
      key: 'export',
      label: t('flow.export'),
      icon: <Download width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0,
      onSelect: NOTHING,
      items: [
    ...(['docx', 'xlsx', 'pptx'] as const).map(format => ({
      key: format,
      label: { docx: 'Word (.docx)', xlsx: 'Excel (.xlsx)', pptx: 'PowerPoint (.pptx)' }[format],
      icon: <FileText width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0 || !activeId,
      onSelect: () => openMade(format),
    })),
    ...(mayCopy ? [{
      key: 'copy',
      label: t('chat.menu.copy'),
      icon: <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0,
      onSelect: async () => {
        if (await copyText(exportMarkdown())) toast(t('chat.menu.copied'))
        else toast(t('chat.menu.copyFailed'), 'error')
      },
    },
    {
      key: 'print',
      label: t('chat.menu.print'),
      icon: <Printer width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0,
      // in the Mac app: PrintBridge.swift
      onSelect: () => window.print(),
    }] : []),
    {
      key: 'md',
      label: t('chat.menu.markdown'),
      icon: <Download width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0,
      onSelect: () => downloadText(markdownFileName(title), exportMarkdown()),
    },
    {
      key: 'html',
      label: t('chat.menu.html'),
      icon: <FileCode width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0 || !activeId,
      onSelect: () => openMade('html'),
    },
      ],
    },
    { ...surface.menu.view, items: [
      ...surface.menu.view.items!,
      ...(meta?.context ? [{ key: 'meter', separated: true, label: t('chat.meter.open'), hint: t('chat.meter.openHint'), icon: <Gauge width={15} height={15} strokeWidth={1.75} aria-hidden />, onSelect: () => setMeterAsked((n) => n + 1) }] : []),
    ] },
    ...(answered && canResend
      ? [{
          key: 'mine',
          separated: true,
          label: t('chat.menu.mine'),
          icon: <UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />,
          onSelect: NOTHING,
          items: [
            { key: 'skill', label: t('share.skills.fromChat'), icon: <WandSparkles width={15} height={15} strokeWidth={1.75} aria-hidden />, onSelect: () => setSkillFrom(activeId) },
            { key: 'settings', label: t('chat.menu.manage'), icon: <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />, onSelect: () => openSettings('personas') },
          ],
        }]
      : [{ key: 'settings', separated: true, label: t('chat.menu.settings'), icon: <UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />, onSelect: () => openSettings('personas') }]),
    ...surface.menu.archive,
  ]
  // before the first message most of it has nothing to work on yet
  const headerItems: MenuEntry[] = empty
    ? [
        ...(compact && !activeId ? [{ key: 'temporary', label: t('chatTools.temporary.label'), hint: t('chatTools.temporary.hint'), checked: chats.temporary, onSelect: switchTemporary }] : []),
        ...allHeaderItems.filter((e) => !e.disabled),
      ]
    : allHeaderItems

  const thinks = chats.thinkingLevel !== 'off'
  const [, thinkingName, , thinkingChip] = THINKING.find(([level]) => level === chats.thinkingLevel)!
  const thinkingItems: MenuEntry[] = THINKING.map(([level, name, hint]) => ({
    key: level,
    label: t(name),
    hint: t(hint),
    checked: chats.thinkingLevel === level,
    onSelect: () => chats.setThinkingLevel(level),
  }))

  const profileItems: MenuEntry[] = (['praezise', 'normal', 'kreativ'] as SamplerProfile[]).map((p) => ({
    key: p,
    label: profileLabel(p),
    hint: t(PROFILE_HINTS[p]),
    checked: chats.profile === p,
    onSelect: () => chats.setProfile(p),
  }))
  const personaItems: MenuEntry[] = [
    {
      key: 'std',
      label: t('chat.persona.standard'),
      hint: chats.styleOfPersona ? t('chat.persona.restoreHint') : undefined,
      checked: !chats.persona || !persona,
      onSelect: () => void pickPersona(null),
    },
    ...personas.map((p) => ({
      key: p.id,
      label: p.name,
      hint: personaHint(p),
      checked: chats.persona === p.id,
      onSelect: () => void pickPersona(p),
    })),
    {
      key: 'edit',
      label: t('chat.persona.edit'),
      icon: <Pencil width={14} height={14} strokeWidth={1.75} aria-hidden />,
      separated: true,
      onSelect: () => openSettings('personas'),
    },
  ]
  const icon = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const
  /** What differs from the standard: the chip says it in words. */
  const styled = [surface.manner.name, chats.profile === 'normal' ? null : profileLabel(chats.profile), persona?.name].filter(Boolean).join(' · ')
  const mannerItems = surface.manner.items.filter((m) => m.key !== 'manner-edit' && !m.heading)
  const styleItems: MenuEntry[] = [
    ...mannerItems,
    { key: 'free', separated: true, label: t('chat.style.free'), hint: profileLabel(chats.profile), icon: <SlidersHorizontal {...icon} />, onSelect: NOTHING, items: profileItems },
    { key: 'persona', label: t('chat.style.persona'), hint: persona?.name ?? t('chat.style.noPersona'), icon: <UserRound {...icon} />, onSelect: NOTHING, items: personaItems },
    ...(reader.possible ? [{ key: 'aloud', label: t(readAloud ? 'chat.style.readOff' : 'chat.style.readOn'), icon: <Volume2 {...icon} />, onSelect: () => (reader.voice || readAloud ? setReadAloud(!readAloud) : reader.offer()) }] : []),
    ...surface.manner.items.filter((m) => m.key === 'manner-edit'),
  ]

  const attachLabel = vision ? t('chat.composer.attachVision') : t('chat.composer.attach')
  const togglePrompts = () => setPromptsOpen((shown) => !shown)
  const closePrompts = () => {
    setPromptsOpen(false)
    inputRef.current?.focus()
  }
  const plusItems: MenuEntry[] = [
    { key: 'attach', label: attachLabel, hint: vision ? t('chatMore.plus.attachHintVision') : t('chatMore.plus.attachHint'), icon: <Paperclip {...icon} />, onSelect: () => filePicker.current?.click() },
    ...refs.plus.filter((e) => e.key === 'research'),
    { key: 'own', label: t('chatMore.plus.own'), hint: t('chatMore.plus.ownHint'), icon: <AtSign {...icon} />, onSelect: NOTHING, items: [
      ...refs.plus.filter((e) => e.key !== 'research'),
      { key: 'past', label: withChats ? t('chatTools.past.turnOff') : t('chatTools.past.turnOn'), hint: t('chatTools.past.hint'), icon: <History {...icon} />, onSelect: () => setWithChats(!withChats) },
    ] },
    ...flow.plus,
    ...(compact ? [{ key: 'talk', label: t('appMore.talk.start'), hint: t('appMore.talk.startHint'), icon: <TalkIcon {...icon} />, disabled: chatFull, onSelect: startTalk }] : []),
    { key: 'ready', label: t('chatMore.plus.ready'), hint: t('chatMore.plus.readyHint'), icon: <BookOpen {...icon} />, onSelect: NOTHING, items: [
      { key: 'prompts', label: t('chatMore.plus.prompts'), hint: t('chatMore.plus.promptsHint'), icon: <BookOpen {...icon} />, onSelect: togglePrompts },
      { key: 'helper', label: t('chat.composer.helper'), hint: t('chatMore.plus.helperHint'), icon: <Sparkles {...icon} />, disabled: helper.running, onSelect: helperFromComposer },
      ...skills.map((s, i) => ({ key: 'skill-' + s.id, separated: i === 0, label: t('chatTools.skills.named', { name: s.name }), hint: s.when, checked: s.id === skill?.id, icon: <SkillIcon {...icon} />, onSelect: () => pickSkill(s.id === skill?.id ? null : s) })),
      { key: 'skills', separated: !skills.length, label: t(skills.length ? 'chatTools.skills.edit' : 'chatTools.skills.manage'), hint: skills.length ? undefined : t('chatTools.skills.manageHint'), icon: <SkillIcon {...icon} />, onSelect: () => openSettings('skills') },
    ] },
  ]
  const press = (button: string) => pane.current?.querySelector<HTMLElement>(button)?.click()
  useOffers('chat', [
    ...allHeaderItems,
    { key: 'rename', label: t('common.action.rename'), name: t('find.renameChat'), disabled: !activeId || !!active?.deleted, onSelect: () => press('.pane-head__rename') },
    ...(temporaryHere ? [] : [{ key: 'project', label: t('shell.sidebar.toProject'), name: t('find.chatToProject'), disabled: !activeId || !!active?.deleted, onSelect: () => chatAction({ do: 'project' }) }]),
    { key: 'delete', label: t('shell.sidebar.delete'), name: t('find.deleteChat'), disabled: !activeId || !!active?.deleted, onSelect: () => chatAction({ do: 'delete' }) },
    { key: 'again', label: t('flow.model.regenerate'), disabled: !answered || !canResend, onSelect: NOTHING,
      items: flow.again.length ? flow.again : [{ key: 'same', label: t('flow.model.again'), onSelect: () => regenerate() }] },
    ...plusItems,
    { key: 'thinking', label: t('chat.composer.thinking'), onSelect: NOTHING, items: thinkingItems },
    { key: 'style', label: t('chat.style.name'), onSelect: NOTHING, items: styleItems },
    { key: 'dictate', label: t('chat.composer.dictate'), onSelect: () => press('.chip.dictate') },
  ])
  useChatAction((action) => { if (action.do === 'settings') openSettings(action.tab) })
  const slash = useSlashMenu({
    text,
    setText,
    disabled: offline,
    entries: [
      { key: 'attach', label: attachLabel, icon: <Paperclip {...icon} />, run: () => filePicker.current?.click() },
      ...refs.slash,
      ...flow.slash,
      ...(chatFull ? [] : [{ key: 'talk', label: t('appMore.talk.start'), hint: t('appMore.talk.startHint'), icon: <TalkIcon {...icon} />, run: startTalk }]),
      { key: 'thinking', label: thinks ? t('chatMore.slash.thinkingOff') : t('chatMore.slash.thinkingOn'), icon: <Brain {...icon} />, run: () => chats.setThinkingLevel(thinks ? 'off' : 'full') },
      ...profileItems.filter((p) => !p.checked).map((p) => ({ key: 'style-' + p.key, label: t('chat.composer.free', { style: String(p.label) }), icon: <SlidersHorizontal {...icon} />, run: p.onSelect })),
      ...surface.commands,
      ...personaItems.filter((p) => p.key !== 'edit' && !p.checked).map((p) => ({ key: 'persona-' + p.key, label: t('chat.composer.persona', { name: String(p.label) }), icon: <UserRound {...icon} />, run: p.onSelect })),
      { key: 'prompts', label: t('models.library.prompts'), icon: <BookOpen {...icon} />, run: togglePrompts },
      { key: 'past', label: withChats ? t('chatTools.past.turnOff') : t('chatTools.past.turnOn'), icon: <History {...icon} />, run: () => setWithChats(!withChats) },
      ...skills.filter((s) => s.id !== skill?.id).map((s) => ({ key: 'skill-' + s.id, label: t('chatTools.skills.named', { name: s.name }), hint: s.when, icon: <SkillIcon {...icon} />, run: () => pickSkill(s) })),
      { key: 'new', label: t('chatMore.slash.newChat'), icon: <SquarePen {...icon} />, run: onNewChat },
      ...(text.startsWith('/') ? savedTexts() : []).map((saved, i) => ({ key: 'saved-' + i, label: savedLabel(saved), hint: t('chatMore.slash.saved'), icon: <BookOpen {...icon} />, run: () => setText(saved.text) })),
    ],
  })

  return (
    <main
      ref={pane}
      className={cx('pane chat', empty && 'chat--empty')}
      data-view={surface.view}
      aria-label={t('chat.view.label')}
      hidden={!visible || undefined}
      onClickCapture={(e) => { clicked.current = (e.target as Element).closest('button') }}
      // the whole chat takes files (not just the composer); the composer shows the ring
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return
        e.preventDefault()
        e.dataTransfer.dropEffect = offline ? 'none' : 'copy'
        if (!offline && !dropping) setDropping(true)
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropping(false)
      }}
      onDrop={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return
        e.preventDefault()
        setDropping(false)
        if (offline) toast(t('chat.view.dropOffline'), 'error')
        else if (e.dataTransfer.files.length) attachFiles(e.dataTransfer.files)
      }}
    >
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label={t('common.a11y.openSidebar')}
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <ChatTitle key={activeId ?? 'new'} title={title} onRename={activeId && !active?.deleted ? (next) => chats.rename(activeId, next) : null} quiet={compact && empty} />
        <ProjektTag projekt={chatProjekt} />
        {/* on a phone the header has no room for it; the long-chat note above the composer still warns */}
        <ChatMeter key={`meter-${activeId}`} ctx={meta?.context} meter={chatMeter} chat={activeId && messages.length ? activeId : null} onCondense={flow.condense}
          asked={meterAsked} quiet={compact || surface.view !== 'details'} never={compact} />
        {!activeId && !compact && (
          <button
            type="button"
            className={cx('chip temporary-switch', chats.temporary && 'is-on')}
            title={chats.temporary ? t('chatTools.temporary.on') : t('chatTools.temporary.off')}
            aria-label={t('chatTools.temporary.group')}
            aria-pressed={chats.temporary}
            onClick={switchTemporary}
          >
            <MessageCircleDashed width={15} height={15} strokeWidth={1.75} aria-hidden />
            <span className="chip-label">{t('chatTools.temporary.group')}</span>
          </button>
        )}
        {surface.headerButton}
        <MenuButton label={t('chat.view.actions')} className="icon-btn" items={headerItems}>
          <Ellipsis width={18} height={18} strokeWidth={1.75} aria-hidden />
        </MenuButton>
        <ModelPill stream={stream} compact={compact || !!panel || surface.narrow} asked={modelAsked} />
        {compact && !(empty && !activeId) && (
          <IconButton label={named('chat.view.newChatShortcut', 'app.newChat')} onClick={onNewChat}>
            <SquarePen width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
      </header>

      <p className="sr-only" role="status">
        {announce}
      </p>

      <div className="conv-scroll" ref={scroller} onScroll={measure}>
        <div className="conv" role="log" aria-live="off" aria-label={t('chat.view.conversation')}>
          {activeId && active?.loading && !active.loaded && <ConversationSkeleton />}
          {activeId && active?.error && !active.loaded && (
            <ErrorNote onRetry={() => chats.retryConversation(activeId)}>
              {t('chat.view.loadFailed', { error: active.error })}
            </ErrorNote>
          )}
          {empty && (
            <div className="conv-empty">
              <h2 className="conv-empty__title">{chats.temporary ? t('chatTools.temporary.label') : t('chat.view.emptyTitle')}</h2>
              <p className="conv-empty__text">{chats.temporary ? t('chatTools.temporary.emptyText') : t('chat.view.emptyText')}</p>
              {chats.temporary && !activeId && <button type="button" className="link-btn conv-empty__normal" onClick={switchTemporary}>{t('chatTools.temporary.leave')}</button>}
              {noModel && (
                <div className="conv-empty__model">
                  <p>{t('chat.start.noModel')}</p>
                  <button type="button" className="btn btn--primary" onClick={() => openModelsPage('chat')}>{t('chat.start.getModel')}</button>
                </div>
              )}
            </div>
          )}
          {continuedFrom && meta?.summary && (
            <ContinuedFrom title={continuedFrom.title} summary={meta.summary} onOpen={() => chats.selectChat(continuedFrom.id)} />
          )}
          {meta?.imported && <ImportedFrom {...meta.imported} />}
          {messages.map((m, i) => {
            if (i < start) return null
            const next = messages[i + 1]
            const isLastMsg = !next
            if (m.role !== 'user')
              return (
                <Fragment key={m.key}>
                  <AnswerTurn
                    m={m}
                    chatId={activeId}
                    gone={!!active?.deleted}
                    modelName={modelName}
                    stream={streamingHere && m.pending ? stream : null}
                    offline={offline && !!m.pending ? (chats.temporary ? 'temporary' : 'saved') : null}
                    newest={m.key === lastAssistantKey}
                    place={isLastMsg ? 'last' : i <= 1 ? 'first' : null}
                    condensed={flow.isCondensed(m)}
                    minHeight={tail?.key === m.key ? tail.px : undefined}
                    goesOn={isLastMsg && canContinue(m) && !chatFull}
                    canResend={canResend}
                    canBranch={!branching}
                    docsFrom={answerDocs.get(m.key)}
                    question={messages[i - 1]?.role === 'user' ? messages[i - 1] : undefined}
                    sources={answerSources.get(m.key)}
                    onOpenPage={openPage}
                    onOpenSource={setShownPassage}
                    around={surface.answer}
                    more={flow.more}
                    again={flow.again}
                    canAnswer={isLastMsg && !m.pending && canResend && !chatFull}
                    answered={next?.role === 'user' ? next.content : null}
                    act={act}
                    cards={isLastMsg && (meta?.unsaved || noteDraft || suggestion) ? <>
                      {meta?.unsaved && !m.pending && <NotSaved text={m.content} sources={answerSources.get(m.key)} />}
                      {noteDraft && messages[i - 1]?.key === noteDraft.key && (
                        <NoteCard
                          initial={noteDraft.text}
                          projekt={chatProjekt}
                          onSave={saveNote}
                          onDismiss={() => {
                            setDismissedNotes((d) => new Set(d).add(noteDraft.key))
                            setNoteFor(null)
                          }}
                        />
                      )}
                      {suggestion && !m.pending && (
                        <NoteCard key={suggestion.id} suggested initial={suggestion.text} projekt={chatProjekt}
                          onSave={(text, projektId, choice) => saveNote(text, projektId, choice, suggestion.id)} onDismiss={() => refuseNote(suggestion.id)} />
                      )}
                    </> : undefined}
                  />
                  {flow.card(m)}
                </Fragment>
              )
            const isEditing = !!m.id && editing?.id === m.id
            /** Its answer is on the way. */
            const answering = (streamingHere || remoteHere) && !messages[i + 2]
            return (
              <QuestionTurn
                key={m.key}
                m={m}
                condensed={flow.isCondensed(m)}
                edit={isEditing ? editing : null}
                replaces={!!next}
                interrupted={interrupted && interrupted.message_id === m.id ? interrupted : null}
                answering={answering}
                writes={!answering && !next?.content && !messages[i + 2]}
                // no answer follows this question and none is on its way: the turn was lost
                lost={next ? (next.role === 'user' ? 'middle' : null) : !streamingHere && !remoteHere && !active?.remote ? 'last' : null}
                canResend={canResend}
                coarse={coarse}
                onOpenPage={openPage}
                onOpenSource={setShownPassage}
                onOpenImage={setShownImage}
                act={act}
                card={noteFor?.key === m.key && (next?.role !== 'assistant' || !!messages[i + 2])
                  ? <NoteCard initial={noteFor.text} projekt={chatProjekt} onSave={saveNote} onDismiss={() => setNoteFor(null)} focus /> : undefined}
              />
            )
          })}
          {meta?.continued_in && !streamingHere && (
            <ContinuedIn title={meta.continued_in.title} onOpen={() => chats.selectChat(meta.continued_in!.id)} />
          )}
        </div>
      </div>

      <div className="composer-wrap composer-wrap--chat" ref={wrapRef}>
        {!empty && (
          <button
            type="button"
            className={cx('jump', !atBottom && 'is-shown')}
            aria-label={t('chat.view.jumpDown')}
            title={t('chat.view.jumpDown')}
            tabIndex={atBottom ? -1 : 0}
            aria-hidden={atBottom || undefined}
            onClick={() => {
              const el = scroller.current
              if (el) el.scrollTo({ top: el.scrollHeight, behavior: reduceMotion() ? 'auto' : 'smooth' })
            }}
          >
            <ArrowDown width={16} height={16} strokeWidth={1.75} aria-hidden />
          </button>
        )}
        <div className="composer-above">
          {helperHere && <HelperCard onUse={onUsePrompt} />}
          {summaryHere && (
            <SummaryProgress
              text={summaryHere.text}
              running={summaryHere.running}
              error={summaryHere.error}
              onCancel={chats.cancelSummary}
              onRetry={() => void summarize()}
            />
          )}
          {!summaryHere && !flow.condensing && meta?.context && !meta.continued_in && (
            <LongChatNote ctx={meta.context} onSummarize={() => void summarize()} onCondense={flow.condense} disabled={!canResend}
              memoryShort={status?.betrieb?.memory.pressure === 'kritisch'} />
          )}
          {surface.above}
          {flow.above}
          {active?.deleted && (
            <div className="composer-error">
              <ErrorNote>{temporaryHere ? t('chatTools.temporary.gone') : t('chatMore.deletedElsewhere')}</ErrorNote>
            </div>
          )}
          {status?.llm.tools === false && status.llm.model !== answersOnly && !offline && (
            <p className="composer-info">
              <Info width={14} height={14} strokeWidth={1.75} aria-hidden />
              <span>
                {t('chatTools.answersOnly.note')}{' '}
                <button type="button" className="link-btn" onClick={() => setModelAsked((n) => n + 1)}>{t('chatTools.answersOnly.choose')}</button>
              </span>
              <IconButton label={t('chatTools.answersOnly.close')} size="sm" onClick={() => {
                setAnswersOnly(status.llm.model)
                try { localStorage.setItem(ANSWERS_ONLY, status.llm.model) } catch { /* closed on this page at least */ }
                inputRef.current?.focus()
              }}>
                <X width={14} height={14} aria-hidden />
              </IconButton>
            </p>
          )}
          {temporaryHere && !active?.deleted && (
            <p className="composer-info temporary-note">
              <MessageCircleDashed width={14} height={14} strokeWidth={1.75} aria-hidden />
              <span>{t('chatTools.temporary.note')} </span>
              <button type="button" className="link-btn" onClick={() => void keepChat()}>{t('chatTools.temporary.keep')}</button>
            </p>
          )}
          {/* a new answer that broke off can stay in the chat: then it says so itself */}
          {sendError && sendError.text !== messages.at(-1)?.error && (
            <div className="composer-error">
              <ErrorNote onRetry={sendError.again && canResend ? () => void run('', sendError.again!, sendError.again!.kind !== 'continue') : undefined}>{sendError.text}</ErrorNote>
            </div>
          )}
          {sendNote ? (
            <p className="composer-info" role="status">
              <Hourglass width={14} height={14} aria-hidden />
              {sendNote}
            </p>
          ) : (
            streamingElsewhere && !offline && (
              <p className="composer-info" role="status">
                <Hourglass width={14} height={14} aria-hidden />
                <span className="composer-info__title">{t('chat.view.busyElsewhere', { title: chats.chats.find((c) => c.id === stream.chatId)?.title || t('chat.view.newChat') })}</span>
                {stream.chatId && <button type="button" className="link-btn" onClick={() => chats.selectChat(stream.chatId)}>{t('chat.view.goThere')}</button>}
              </p>
            )
          )}
        </div>
        {talking && <TalkPanel message={messages.at(-1)} busy={!!stream || remoteHere} onSend={async (said) => (await submit(said)) === true}
          onStopAnswer={stop} onClose={endTalk} />}
        <form
          hidden={talking || undefined}
          className={cx('composer', offline && 'is-disabled', dropping && 'is-dropping')}
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          {knowledgeOffered && (withKnowledge || refs.research) && chatProjekt && projectFolders && <ProjectFoldersLine projekt={chatProjekt} shared={knowledge?.folders} />}
          {knowledgeOffered && (withKnowledge || refs.research) && !projectFolders && <Collections value={foldersForSearch} change={setFoldersForSearch} disabled={streamingHere} shared={knowledge?.folders} />}
          {promptsOpen && <Prompts id="chat-prompts" text={text} onClose={closePrompts} insert={value => {
            setText(text ? text + '\n' + value : value)
            closePrompts()
          }} />}
          {text !== redacted && <button className="btn btn--secondary btn--sm" type="button"
            onClick={()=>{setText(redacted);inputRef.current?.focus()}}>{t('models.workspace.redactDraft')}</button>}
          {slash.menu}
          {refs.menu}
          <ComposerImages drafts={images.drafts} onRemove={images.remove} />
          <ComposerDocs drafts={docs.drafts} onOpen={(d) => openPage(d, null)} onReadScan={docs.readScan} onFocusLost={() => inputRef.current?.focus()} onRemove={(key) => {
            const gone = docs.drafts.find((d) => d.key === key)?.doc
            if (gone) setPanel((v) => (v?.type === 'document' && v.doc.id === gone.id ? null : v))
            docs.remove(key)
          }} />
          {refs.chips}
          {skill && (
            <p className="skill-chosen">
              <SkillIcon width={14} height={14} strokeWidth={1.75} aria-hidden />
              <span>{t('chatTools.skills.named', { name: skill.name })}</span>
              <IconButton label={t('chatTools.skills.without', { name: skill.name })} size="sm" onClick={() => pickSkill(null)}>
                <X width={14} height={14} aria-hidden />
              </IconButton>
            </p>
          )}
          <label htmlFor="composer-input" className="sr-only">
            {t('chat.composer.label')}
          </label>
          <textarea
            id="composer-input"
            ref={inputRef}
            className="composer__input"
            rows={1}
            value={text}
            placeholder={
              offline
                ? t('chat.composer.placeholderOffline')
                : waiting
                  ? t('flow.queue.placeholder')
                : chatFull
                  ? t('chat.composer.placeholderFull')
                  : docs.ready.length > 1
                    ? t('chat.composer.placeholderDocs')
                    : docs.ready.length === 1
                      ? t('chat.composer.placeholderDoc')
                      : images.ready.length > 1
                        ? t('chat.composer.placeholderImages')
                        : images.ready.length === 1
                          ? t('chat.composer.placeholderImage')
                          : t('chat.composer.placeholder')
            }
            onChange={(e) => {
              setText(e.target.value)
              typed()
            }}
            onPaste={(e) => {
              // a screenshot, or files copied in their folder: attach them (text pastes as usual)
              const files = [...e.clipboardData.files]
              if (!files.length) return
              e.preventDefault()
              attachFiles(files)
            }}
            {...slash.field}
            {...refs.field}
            onKeyDown={(e) => {
              if (slash.onKeyDown(e) || refs.onKeyDown(e) || surface.onInputKey(e)) return
              // touch keyboards have no Shift+Return: there Return is a new line, the button sends
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && (!coarse || e.metaKey || e.ctrlKey)) {
                e.preventDefault()
                e.stopPropagation()
                // with ⌘ or Ctrl a message does not wait for the running answer
                submit(undefined, (e.metaKey || e.ctrlKey) && !coarse ? 'now' : undefined)
              }
            }}
            disabled={offline}
            enterKeyHint={coarse ? 'enter' : 'send'}
          />
          <div className="composer__bar composer__bar--chat" ref={barRef}>
            <MenuButton label={t('chatMore.plus.label')} title={t('chatMore.plus.title')} className="chip chip--icon" placement="up" items={plusItems}
              disabled={offline}>
              {helper.running && helper.target === 'chat' ? <Spinner size={14} /> : <Plus width={16} height={16} strokeWidth={1.75} aria-hidden />}
            </MenuButton>
            <FilePicker picker={filePicker} accept={vision ? `${DOC_ACCEPT},${IMAGE_ACCEPT}` : DOC_ACCEPT} multiple onFiles={attachFiles} />
            <AutoRead message={messages.at(-1)} live={streamingHere && !talking} on={visible && readAloud} />
            <ChipMenu
              icon={<Brain width={15} height={15} strokeWidth={1.75} aria-hidden />}
              text={t(thinkingChip)}
              tight={thinks ? t(thinkingName) : undefined}
              label={t('chat.thinking.label', { level: t(thinkingName) })}
              items={thinkingItems}
              on={thinks}
              className="chip--thinking"
            />
            <ChipMenu
              icon={<SlidersHorizontal width={15} height={15} strokeWidth={1.75} aria-hidden />}
              text={styled || t('chat.style.name')}
              tight={persona?.name}
              label={styled ? t('chat.composer.style', { style: styled }) : t('chat.style.title')}
              items={styleItems}
              on={!!styled}
              className={cx('chip--style', persona ? 'chip--persona' : 'chip--fold')}
            />
            {knowledgeOffered && knowledge && <KnowledgeChip on={withKnowledge} onToggle={setWithKnowledge} status={knowledge} />}
            <ConnectionsChip chatId={activeId} disabled={offline} />
            {withChats && (
              <button type="button" className="chip is-on" aria-pressed onClick={() => { setWithChats(false); inputRef.current?.focus() }} title={t('chatTools.past.turnOff')}>
                <History width={15} height={15} strokeWidth={1.75} aria-hidden />
                <span className="chip-label">{t('chatTools.past.chip')}</span>
              </button>
            )}
            <span className="composer__gap" />
            <DictateChip inputRef={inputRef} onInsert={late.write} onDone={afterDictation} keys="chat.dictate" disabled={chatFull} label={t('chat.composer.dictate')} />
            <TalkChip onTalk={startTalk} disabled={offline || chatFull} />
            {running && (
              <button
                type="button"
                className="send send--stop"
                onClick={stop}
                aria-label={t('chat.composer.stop')}
                title={t('chat.composer.stop')}
                disabled={stopping}
              >
                {stopping ? <Spinner size={16} /> : <Square width={14} height={14} fill="currentColor" aria-hidden />}
              </button>
            )}
            {waiting && !offline && (written || !running) ? (
              <button type="submit" className="send" aria-label={t('flow.queue.addShort')} title={coarse ? t('flow.queue.addShort') : t('flow.queue.add')} disabled={!written}>
                <ListPlus width={18} height={18} aria-hidden strokeWidth={2} />
              </button>
            ) : !running && (
              <button
                type="submit"
                className="send"
                aria-label={t('chat.composer.send')}
                title={coarse ? t('chat.composer.send') : t('chat.composer.sendEnter')}
                disabled={!written}
              >
                <ArrowUp width={18} height={18} aria-hidden strokeWidth={2.25} />
              </button>
            )}
          </div>
        </form>
        {empty && !chats.temporary && (
          <StartPage
            active={visible}
            chats={chatProjekt ? chats.chats.filter((c) => c.projekt_id === chatProjekt.id) : chats.chats}
            text={text}
            vision={vision}
            onText={(example) => { setText(example); inputRef.current?.focus() }}
            onImage={() => (text.trim() ? onUsePrompt(text.trim()) : onImageMode?.())}
            onAttach={() => filePicker.current?.click()}
            onTalk={startTalk}
            onResearch={refs.startResearch ?? (researchMissing ? () => openModelsPage('knowledge') : null)}
            researchMissing={researchMissing}
            onChat={chats.selectChat}
          />
        )}
      </div>
      <ConfirmDialog
        open={!!confirmResend}
        title={t('chat.resend.title')}
        confirmLabel={t('chat.resend.confirm')}
        onCancel={() => setConfirmResend(null)}
        onConfirm={() => {
          const c = confirmResend
          setConfirmResend(null)
          if (c) void run(c.content, { kind: 'edit', messageId: c.id })
        }}
      >
        {t('chat.resend.body')}
      </ConfirmDialog>
      <DocumentPanel
        view={panel}
        chatId={panel?.type === 'document' && messages.some((m) => m.documents?.some((d) => d.id === panel.doc.id)) ? activeId : null}
        pane={pane}
        focusAfter={inputRef}
        onChoose={(doc) => setPanel((v) => (v?.type === 'document' ? { ...v, doc } : v))}
        onClose={() => setPanel(null)}
      />
      {surface.overlay}
      {flow.overlay}
      <ChatImageViewer image={shownImage} onClose={() => setShownImage(null)} />
      <AnswerEditor
        answer={answerEdit?.content ?? null}
        onSave={async (content) => {
          if (answerEdit) await chats.editAnswer(answerEdit.chatId, answerEdit.id, content)
        }}
        onClose={() => setAnswerEdit(null)}
      />
      <SkillFromChat chatId={skillFrom} onClose={() => setSkillFrom(null)} onSaved={() => void loadSkills()} />
      <PassageDialog
        passage={shownPassage}
        onClose={() => setShownPassage(null)}
        onOpenFile={async (passage) => {
          const file = await sourcesApi.passageFile(passage)
          // the dialog closes first: the focus is back on what opened it, and returns there from the panel
          flushSync(() => setShownPassage(null))
          const doc = { ...file, id: passage.pfad, page_count: 0 } as ChatDocument
          setPanel({ type: 'document', doc, page: passage.seite ?? null, passage, ...opening() })
        }}
        onOpenChat={(chatId, messageId) => {
          setShownPassage(null)
          chats.selectChat(chatId)
          focusChatMessage({ chatId, messageId, terms: [] })
        }}
      />
      <ChatSettings
        open={settings.open}
        tab={settings.tab}
        onTab={(tab) => setSettings((s) => ({ ...s, tab }))}
        onClose={() => setSettings((s) => ({ ...s, open: false }))}
        onPersonasChanged={loadPersonas}
        onSkillsChanged={loadSkills}
        onUseSkill={pickSkill}
      />
    </main>
  )
}

/** What the messages of the open chat can do. */
type TurnActions = {
  usePrompt: (prompt: string) => void
  regenerate: () => void
  continueAnswer: () => void
  answerChoice: (answer: string) => void
  focusInput: () => void
  /** The answer as a Word or Excel file. */
  openFile: (m: UiMessage) => void
  editAnswer: (m: UiMessage) => void
  branch: (m: UiMessage) => void
  edit: (m: UiMessage, text: string) => void
  cancelEdit: () => void
  submitEdit: () => void
  discardEdit: ChatsApi['discardEdit']
  remember: (m: UiMessage) => void
  resend: (m: UiMessage) => void
  chooseVersion: (m: UiMessage, index: number) => Promise<void>
  switchCourse: (m: UiMessage, index: number) => void
  openChat: (id: string) => void
}

/** An answer in its place. Memoised, like the question: a long chat is not drawn again at every key typed below it. */
const AnswerTurn = memo(function AnswerTurn({ m, chatId, gone, modelName, stream, offline, newest, place, condensed, minHeight, goesOn, canResend, canBranch, docsFrom, question, sources, onOpenPage, onOpenSource, around, more, again, canAnswer, answered, act, cards }: {
  m: UiMessage
  chatId: string | null
  /** The chat was deleted elsewhere. */
  gone: boolean
  modelName: string | null
  stream: ChatsApi['stream']
  offline: 'saved' | 'temporary' | null
  /** The last answer there is; a question may follow it. */
  newest: boolean
  place: 'first' | 'last' | null
  condensed: boolean
  minHeight?: number
  goesOn: boolean
  canResend: boolean
  canBranch: boolean
  /** The documents "(p. 3)" in the answer means. */
  docsFrom?: ChatDocument[]
  /** The question right above, with its earlier answers. */
  question?: UiMessage
  sources?: KnowledgePassage[]
  onOpenPage: (doc: ChatDocument, page: number | null, choices?: ChatDocument[]) => void
  onOpenSource: (p: KnowledgePassage) => void
  around: ChatSurface['answer']
  more: ReturnType<typeof useChatFlow>['more']
  again: MenuEntry[]
  /** A question with buttons at its end can be answered now. */
  canAnswer: boolean
  /** What the person wrote after it. */
  answered: string | null
  act: TurnActions
  /** Below the last answer. */
  cards?: React.ReactNode
}) {
  const last = place === 'last'
  const ready = !!chatId && !!m.id && !m.pending && !!m.content && !gone
  const pageDocs = useMemo(() => docsFrom?.filter((d) => d.kind === 'pdf' || d.kind === 'pptx'), [docsFrom])
  const earlier = useEarlierAnswer(m, m.pending ? undefined : question?.answer_versions, newest, false)
  const choice = useMemo<ChoiceTarget>(() => (canAnswer ? { onAnswer: act.answerChoice, onOther: act.focusInput } : { answered }), [canAnswer, answered, act])
  return (
    <div ref={earlier.turn} className={cx('msg-turn', condensed && 'is-condensed')} data-msg-id={m.id}>
      {earlier.shown != null && question ? (
        <EarlierAnswer
          text={question.answer_versions?.[earlier.shown] ?? ''}
          pager={earlier.pager}
          last={newest}
          minHeight={minHeight}
          onUse={() => act.chooseVersion(question, earlier.shown!)}
          swaps={!!m.content}
          disabled={!canResend}
        />
      ) : <AssistantMessage
        pager={earlier.pager}
        m={m}
        chatId={chatId}
        modelName={modelName}
        stream={stream}
        offline={offline}
        last={newest}
        minHeight={minHeight}
        onUsePrompt={act.usePrompt}
        onOpenFile={ready ? () => act.openFile(m) : undefined}
        onRegenerate={last && !m.pending && !gone ? act.regenerate : undefined}
        onContinue={goesOn && !gone ? act.continueAnswer : undefined}
        canRegenerate={canResend}
        pageDocs={pageDocs}
        onOpenPage={onOpenPage}
        sources={sources}
        onOpenSource={onOpenSource}
        around={around(m, last, {
          edit: ready ? () => act.editAnswer(m) : undefined,
          branch: chatId && m.id && !m.pending && canBranch ? () => act.branch(m) : undefined,
          flow: more(m, place, condensed),
          sources,
        })}
        again={again}
        choice={choice}
      >
        {cards}
      </AssistantMessage>}
    </div>
  )
})

/** A question with everything that went along with it. */
const QuestionTurn = memo(function QuestionTurn({ m, condensed, edit, replaces, interrupted, answering, writes, lost, canResend, coarse, onOpenPage, onOpenSource, onOpenImage, act, card }: {
  m: UiMessage
  condensed: boolean
  /** It is being changed. */
  edit: Edit | null
  /** Messages stand below it that make way for the new answer. */
  replaces: boolean
  interrupted: NonNullable<ChatsApi['active']>['meta']['interrupted_edit']
  answering: boolean
  /** The answer to its research can still be written. */
  writes: boolean
  lost: 'last' | 'middle' | null
  canResend: boolean
  coarse: boolean
  onOpenPage: (doc: ChatDocument, page: number | null) => void
  onOpenSource: (p: KnowledgePassage) => void
  onOpenImage: (image: ChatImage) => void
  act: TurnActions
  card?: React.ReactNode
}) {
  const t = useT()
  return (
    <div className={cx('msg-turn', condensed && 'is-condensed')} data-msg-id={m.id}>
      <h2 className="sr-only">{t('chat.view.you')}</h2>
      {interrupted && !edit && (
        <InterruptedEdit edit={interrupted} disabled={!canResend} onUse={() => act.edit(m, interrupted.content)} onDiscard={act.discardEdit} />
      )}
      {!!m.images?.length && !edit && <MessageImages images={m.images} onOpen={onOpenImage} />}
      {(!!m.documents?.length || !!m.document_parts?.length) && !edit && <MessageDocs docs={m.documents} parts={m.document_parts} onOpen={onOpenPage} />}
      {!!m.chat_sources?.length && !edit && <MessageChats chats={m.chat_sources} onOpen={act.openChat} />}
      {m.wissen && !edit && !(m.research?.state === 'running' && answering) && <MessageSources passages={m.wissen} hint={m.wissen_hinweis} onOpen={onOpenSource} />}
      {m.skill && !edit && <SkillsUsed skills={[m.skill]} />}
      <div className={cx('msg msg--user', edit && 'is-editing')} data-turn={m.key}>
        {edit ? (
          <EditBox text={edit.text} replaces={replaces} onChange={(text) => act.edit(m, text)} onCancel={act.cancelEdit} onSubmit={act.submitEdit} coarse={coarse} />
        ) : (
          <>
            <OwnText text={m.content} />
            <UserActions m={m} canEdit={canResend && !!m.id} onEdit={() => act.edit(m, m.content)} onRemember={() => act.remember(m)}>
              {m.course && <Pager label={t('chatMore.pager.question')} {...m.course} disabled={!canResend} onGo={(to) => act.switchCourse(m, to)} />}
            </UserActions>
          </>
        )}
      </div>
      {card}
      {m.research && !edit && (
        <ResearchCard research={m.research} live={answering} passages={m.wissen ?? []} onSource={onOpenSource} onWrite={writes ? act.regenerate : undefined} disabled={!canResend} />
      )}
      {lost && !edit && !(m.research && lost === 'last') && (
        <LostReply disabled={!canResend} hint={lost === 'last' ? t('chat.view.lostHintLast') : t('chat.view.lostHintMiddle')} onResend={() => act.resend(m)} />
      )}
      {lost && !edit && !!m.answer_versions?.length && (
        <AnswerVersions versions={m.answer_versions} disabled={!canResend} onUse={(index) => act.chooseVersion(m, index)} />
      )}
    </div>
  )
})

/** Own message, edited in place: Enter sends (Shift+Enter new line), Escape cancels. */
function EditBox({
  text,
  replaces,
  onChange,
  onCancel,
  onSubmit,
  coarse,
}: {
  text: string
  replaces: boolean
  onChange: (t: string) => void
  onCancel: () => void
  onSubmit: () => void
  coarse: boolean
}) {
  const t = useT()
  const ref = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => {
    const ta = ref.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = `${Math.min(ta.scrollHeight, Math.round(window.innerHeight * 0.4))}px`
  }, [text])
  useEffect(() => {
    const ta = ref.current
    if (!ta) return
    ta.focus()
    ta.setSelectionRange(ta.value.length, ta.value.length)
  }, [])
  return (
    <form
      className="msg-edit"
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit()
      }}
    >
      <label className="sr-only" htmlFor="msg-edit-input">
        {t('chat.edit.label')}
      </label>
      <textarea
        id="msg-edit-input"
        ref={ref}
        className="msg-edit__input"
        value={text}
        rows={1}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault()
            e.stopPropagation()
            onCancel()
          } else if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && (!coarse || e.metaKey || e.ctrlKey)) {
            e.preventDefault()
            onSubmit()
          }
        }}
      />
      <div className="msg-edit__bar">
        <span className="msg-edit__hint">
          {replaces ? t('chat.edit.replaces') : t('chat.edit.answersAgain')}
        </span>
        <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>
          {t('common.action.cancel')}
        </button>
        <button type="submit" className="btn btn--primary btn--sm" disabled={!text.trim()}>
          {t('chat.composer.send')}
        </button>
      </div>
    </form>
  )
}

/** Under an own message (on hover or focus): edit, remember as a note, copy. */
function UserActions({ m, canEdit, onEdit, onRemember, children }: { m: UiMessage; canEdit: boolean; onEdit: () => void; onRemember: () => void; children?: React.ReactNode }) {
  const t = useT()
  const [copied, setCopied] = useState(false)
  const mayCopy = useCopyAllowed()
  const announce = useAnnounce()
  return (
    <div className="msg-user-actions">
      <button
        type="button"
        className="msg__copy"
        data-act="edit"
        onClick={onEdit}
        disabled={!canEdit}
        aria-label={t('chat.user.edit')}
        title={t('chat.user.editTitle')}
      >
        <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
      </button>
      <button type="button" className="msg__copy" onClick={onRemember} aria-label={t('chat.user.remember')} title={t('chat.user.remember')}>
        <StickyNote width={15} height={15} strokeWidth={1.75} aria-hidden />
      </button>
      {mayCopy && (
        <button
          type="button"
          className="msg__copy"
          onClick={async () => {
            if (await copyText(m.content)) {
              announce(t('chat.user.copied'))
              setCopied(true)
              window.setTimeout(() => setCopied(false), 1600)
            }
          }}
          aria-label={t('chat.user.copy')}
          title={t('chat.user.copy')}
        >
          {copied ? <Check width={15} height={15} aria-hidden /> : <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />}
        </button>
      )}
      {m.edited_at && <span className="msg-user-actions__edited">{t('chat.user.edited')}</span>}
      {children}
    </div>
  )
}

/** Which saved instructions went into an answer, or were chosen for a question. */
function SkillsUsed({ skills }: { skills: { name: string }[] }) {
  const t = useT()
  return (
    <p className="skills-used">
      <SkillIcon width={13} height={13} strokeWidth={1.75} aria-hidden />
      {t('chatTools.skills.used', { names: skills.map((s) => s.name).join(', '), count: skills.length })}
    </p>
  )
}

/** After a failed answer: let another installed model try. */
function OtherModel({ again, disabled }: { again: MenuEntry[]; disabled: boolean }) {
  const t = useT()
  const others = again.filter((m) => m.key !== 'same')
  if (!others.length) return null
  return (
    <MenuButton float label={t('flow.model.failed')} className="btn btn--secondary btn--xs" placement="up" items={others} disabled={disabled}>
      <RotateCw width={13} height={13} aria-hidden />
      {t('flow.model.failed')}
    </MenuButton>
  )
}

/** What helps when a question got no answer. Without a chat model the way to one stands in the message instead. */
function TryAgain({ onAgain, again, disabled }: { onAgain: () => void; again: MenuEntry[]; disabled: boolean }) {
  const t = useT()
  const { status } = useStudio()
  if (status?.features?.chat?.reason === 'model_missing') return null
  return (
    <div className="msg-again">
      <button type="button" className="btn btn--secondary btn--xs" onClick={onAgain} disabled={disabled}>
        <RotateCw width={13} height={13} aria-hidden />
        {t('common.action.retry')}
      </button>
      <OtherModel again={again} disabled={disabled} />
    </div>
  )
}

function ContinueButton({ onContinue, disabled }: { onContinue: () => void; disabled: boolean }) {
  const t = useT()
  return (
    <button type="button" className="btn btn--secondary btn--xs" onClick={onContinue} disabled={disabled} title={t('chat.answer.continueTitle')}>
      <StepForward width={13} height={13} aria-hidden />
      {t('chat.answer.continue')}
    </button>
  )
}

/** Reading a short question takes a moment: until then the three dots say enough. */
const READING_QUIET_MS = 3000
/** So long without any news from the model is unusual, on a slow computer too. */
const READING_LONG_MS = 180_000

/** What happens until the first word, and between two parts of an answer (`begun`). */
function LiveStatus({ stream, modelName, begun, thought }: { stream: StreamState; modelName: string | null; begun: boolean; thought: boolean }) {
  const t = useT()
  const { phase, note } = stream
  const now = useNow(phase === 'waiting' || phase === 'loading' || phase === 'reading')
  const passed = Math.max(0, now - stream.waitAt)
  const working = (text: string, more?: string) => (
    <div className="msg-status">
      <Spinner size={15} />
      <span>{text}{more && <span className="msg-status__more">{more}</span>}</span>
    </div>
  )
  if (stream.stopping) return <div className="msg-status msg-status--late"><Spinner size={15} /><span>{t('chat.answer.stopping')}</span></div>
  if (phase === 'waiting') {
    const left = stream.waitSeconds != null ? Math.max(0, stream.waitSeconds - passed / 1000) : null
    return (
      <div className="msg-status msg-status--wait">
        <Hourglass width={15} height={15} aria-hidden />
        <span>
          {note || t('chat.answer.waitImage')}
          {left != null && left > 0 ? <span className="msg-status__left">{t('chat.answer.left', { time: approx(left) })}</span> : null}
        </span>
      </div>
    )
  }
  if (phase === 'loading') return working(loadingText(Math.round(passed / 1000), { name: modelName, vision: note === VISION_NOTE }))
  if (phase === 'reading' && passed >= READING_QUIET_MS) {
    const share = stream.read?.share
    const time = approx(passed / 1000)
    return working(
      begun ? t('chat.answer.goesOnFor', { time }) : share == null ? t('chat.answer.readingFor', { time }) : t('chat.answer.readingPartFor', { percent: Math.round(share * 100), time }),
      now - (stream.read?.at ?? now) >= READING_LONG_MS ? t('chat.answer.readingLong') : undefined,
    )
  }
  if (phase === 'sending' && note === RESEARCH_NOTE) return null // ResearchCard
  if (phase === 'sending' && note === CONDENSE_NOTE) return working(t('flow.condense.first'))
  if (phase === 'sending' && (note === KNOWLEDGE_NOTE || note === CHATS_NOTE)) return working(note === CHATS_NOTE ? t('chatTools.past.searching') : t('chat.answer.searching'))
  // the words themselves show that it goes on
  if (phase === 'thinking' || (phase === 'writing' && (begun || thought))) return null
  return (
    <div className="msg-status">
      <span className="typing" aria-hidden>
        <i />
        <i />
        <i />
      </span>
    </div>
  )
}

/** Studio itself is gone while an answer was on its way. */
function OutOfReach({ saved, text, sources }: { saved: boolean; text: string; sources?: KnowledgePassage[] }) {
  const t = useT()
  return (
    <div className="msg-cut" role="alert">
      <span className="msg-cut__label">{t('chat.answer.outOfReach')}</span>
      <span className="msg-cut__why">{!saved ? t('chat.answer.outOfReachTemporary') : text ? t('chat.answer.outOfReachPart') : t('chat.answer.outOfReachNothing')}</span>
      {!saved && <CopyText text={text} sources={sources} />}
    </div>
  )
}

/** A full disk did not take this answer; Studio keeps trying (ChatStore.save_unsaved). */
function NotSaved({ text, sources }: { text: string; sources?: KnowledgePassage[] }) {
  const t = useT()
  return (
    <div className="msg-cut" role="status">
      <span className="msg-cut__label">{t('chat.unsaved.label')}</span>
      <span className="msg-cut__why">{t('chat.unsaved.why')}</span>
      <CopyText text={text} sources={sources} />
    </div>
  )
}

function CopyText({ text, sources }: { text: string; sources?: KnowledgePassage[] }) {
  const t = useT()
  const announce = useAnnounce()
  const [copied, setCopied] = useState(false)
  if (!useCopyAllowed() || !text) return null
  return (
    <button type="button" className="btn btn--secondary btn--xs" onClick={async () => {
      const copy = copyOf(text, sources)
      if (!(await copyText(copy.text, copy.html))) return
      announce(t('chat.answer.copied'))
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    }}>
      {copied ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
      {copied ? t('common.state.copied') : t('chat.unsaved.copy')}
    </button>
  )
}

/** The way out of an error that comes from a missing chat model. */
function NoModelHelp() {
  const { status } = useStudio()
  return status?.features?.chat?.reason === 'model_missing' ? <ModelsButton /> : null
}

const IDLE_CARD: HelperState = { target: 'chat', running: false, phase: 'idle', note: null, error: null }

/** The prompt helper, started from the chat: the result waits here until it goes to the Image mode. */
function HelperCard({ onUse }: { onUse: (prompt: string) => void }) {
  const t = useT()
  const { chatHelper, cancelPromptHelper, dismissHelperResult, status: studio } = useStudio()
  const helper = chatHelper ?? IDLE_CARD
  const [copied, setCopied] = useState(false)
  const mayCopy = useCopyAllowed()
  const announce = useAnnounce()
  const now = useNow(helper.running && helper.phase === 'loading')
  const textRef = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = textRef.current
    if (el && helper.running) el.scrollTop = el.scrollHeight
  }, [helper.result, helper.running])
  const status = helper.running
    ? helper.phase === 'writing'
      ? null
      : helper.phase === 'loading'
        ? loadingText(Math.max(0, Math.round((now - (helper.loadingAt ?? now)) / 1000)), { name: loadedModelName(studio) })
        : helper.note || t('chat.helper.preparing')
    : null
  const result = helper.result ?? ''
  return (
    <section className={cx('helper-card', helper.running && 'is-running')} aria-label={t('chat.helper.region')}>
      <div className="helper-card__head">
        <WandSparkles width={15} height={15} aria-hidden className="helper-card__icon" />
        <span className="helper-card__title">{t('chat.helper.title')}</span>
        {helper.idea && <span className="helper-card__idea">{t('chat.helper.from', { idea: helper.idea })}</span>}
        {!helper.running && (
          <IconButton label={t('chat.helper.dismiss')} size="sm" onClick={dismissHelperResult} className="helper-card__close">
            <X width={15} height={15} aria-hidden />
          </IconButton>
        )}
      </div>
      {helper.error ? (
        <ErrorNote>{helper.error}</ErrorNote>
      ) : (
        <div
          className={cx('helper-card__text', helper.running && 'is-streaming')}
          ref={textRef}
          aria-live="off"
          lang={!status && promptLang(result) === 'en' ? 'en' : undefined}
        >
          {status ? (
            <span className="helper-card__status" role="status">
              <Spinner size={13} /> {status}
            </span>
          ) : (
            result
          )}
        </div>
      )}
      <div className="helper-card__actions">
        {helper.running ? (
          <button type="button" className="btn btn--secondary btn--xs" onClick={cancelPromptHelper}>
            <Square width={10} height={10} fill="currentColor" aria-hidden />
            {t('common.action.cancel')}
          </button>
        ) : (
          !helper.error &&
          result && (
            <>
              <button type="button" className="btn btn--primary btn--sm" onClick={() => onUse(result)}>
                <ImagePlus width={15} height={15} aria-hidden />
                {t('chat.helper.useInImage')}
              </button>
              {mayCopy && (
                <button
                  type="button"
                  className="btn btn--ghost btn--sm"
                  onClick={async () => {
                    if (await copyText(result)) {
                      announce(t('chat.helper.copied'))
                      setCopied(true)
                      window.setTimeout(() => setCopied(false), 1500)
                    }
                  }}
                >
                  {copied ? <Check width={14} height={14} aria-hidden /> : <Copy width={14} height={14} aria-hidden />}
                  {copied ? t('common.state.copied') : t('common.action.copy')}
                </button>
              )}
            </>
          )
        )}
      </div>
    </section>
  )
}

function LostReply({ disabled, hint, onResend }: { disabled: boolean; hint: string; onResend: () => void }) {
  const t = useT()
  return (
    <div className="msg msg--ai msg--lost">
      <div className="msg__body">
        <h2 className="sr-only">{t('chat.answer.heading')}</h2>
        <div className="msg-lost">
          <span className="msg-lost__text">{t('chat.lost.text')}</span>
          <button type="button" className="btn btn--secondary btn--xs" onClick={onResend} disabled={disabled} title={hint}>
            <RotateCw width={13} height={13} aria-hidden />
            {t('chat.lost.resend')}
          </button>
        </div>
      </div>
    </div>
  )
}

function ConversationSkeleton() {
  const t = useT()
  return (
    <div className="conv-skeleton" aria-busy="true" aria-label={t('chat.view.loadingChat')}>
      <div className="sk sk--bubble" />
      <div className="sk-lines">
        <div className="sk sk--line" style={{ width: '92%' }} />
        <div className="sk sk--line" style={{ width: '78%' }} />
        <div className="sk sk--line" style={{ width: '54%' }} />
      </div>
    </div>
  )
}

function AssistantMessage({
  m,
  chatId,
  modelName,
  stream,
  offline,
  last,
  minHeight,
  onUsePrompt,
  onOpenFile,
  onRegenerate,
  onContinue,
  canRegenerate = true,
  pageDocs,
  onOpenPage,
  sources,
  onOpenSource,
  around,
  again,
  choice,
  pager,
  children,
}: {
  m: UiMessage
  /** The open chat (job cards order proposed images in it). */
  chatId?: string | null
  /** The active chat model: names the answer while it is written (then its stats do). */
  modelName: string | null
  /** Only while this answer comes in here. */
  stream: ChatsApi['stream']
  /** Studio does not answer while this answer is on its way; is the chat one it saves? */
  offline: 'saved' | 'temporary' | null
  last: boolean
  minHeight?: number
  onUsePrompt: (prompt: string) => void
  /** Show the answer as a Word or Excel file. */
  onOpenFile?: () => void
  /** Only for the last answer: "Answer again" (in the foot, and in the "Interrupted" strip). */
  onRegenerate?: () => void
  /** Only for the last answer when it did not get to its end: "Continue". */
  onContinue?: () => void
  canRegenerate?: boolean
  /** PDFs this answer is about: "(p. 3)" in the text opens that page. */
  pageDocs?: ChatDocument[]
  onOpenPage?: (doc: ChatDocument, page: number, choices?: ChatDocument[]) => void
  /** Passages from your folders the question came with: "[W1]" in the text opens one. */
  sources?: KnowledgePassage[]
  onOpenSource?: (p: KnowledgePassage) => void
  /** Bookmark and "What am I missing?" in the foot, notes and next questions below it. */
  around?: { buttons: React.ReactNode; below: React.ReactNode } | null
  /** Ways to answer again, with other installed models; empty: only the plain button. */
  again: MenuEntry[]
  /** What a question with buttons in this answer can do. */
  choice: ChoiceTarget
  /** Leads to the earlier answers. */
  pager?: React.ReactNode
  /** The card for a note. Inside, because the room kept free below the newest question would hide it. */
  children?: React.ReactNode
}) {
  const t = useT()
  const [copied, setCopied] = useState(false)
  const mayCopy = useCopyAllowed()
  const announce = useAnnounce()
  const sourcesRef = useRef(sources)
  sourcesRef.current = sources
  const onSource = useCallback(
    (n: number) => {
      const p = sourcesRef.current?.find((x) => x.n === n)
      if (p) onOpenSource?.(p)
    },
    [onOpenSource],
  )
  const sourceLabel = useCallback(
    (n: number) => {
      const p = sourcesRef.current?.find((x) => x.n === n)
      return p ? t('chat.answer.showSource', { n: String(n), name: sourceName(p) }) : t('chat.answer.showSourceBare', { n: String(n) })
    },
    [t],
  )
  const docsRef = useRef(pageDocs)
  docsRef.current = pageDocs
  const maxPage = Math.max(0, ...(pageDocs ?? []).map((d) => d.pages_total ?? 0))
  // several PDFs: a page number alone does not say which one; the page view then offers a choice
  const onPage = useCallback(
    (n: number) => {
      const list = docsRef.current ?? []
      const fits = list.filter((d) => (d.pages_total ?? 0) >= n)
      const doc = fits[0] ?? list[0]
      if (doc) onOpenPage?.(doc, n, fits.length > 1 ? fits : undefined)
    },
    [onOpenPage],
  )
  const pageLabel = useCallback(
    (n: number) => {
      const page = String(n)
      const fits = (docsRef.current ?? []).filter((d) => (d.pages_total ?? 0) >= n)
      if (fits.length === 1) return t('chat.answer.showPageIn', { page, name: fits[0].name })
      if (fits.length > 1) return t('chat.answer.showPageMany', { page, count: fits.length })
      return t('chat.answer.showPage', { page })
    },
    [t],
  )
  const [showThinking, setShowThinking] = useFolded()
  const live = !!stream
  const isThinking = stream?.phase === 'thinking'
  const remotePending = !live && !!m.pending
  const hasThinking = !!m.thinking && m.thinking.trim().length > 0
  // the foot fades in only for an answer that finished while this view was open
  const wasLive = useRef(live)
  if (live) wasLive.current = true

  const statusLine = offline ? <OutOfReach saved={offline === 'saved'} text={m.content} sources={sources} />
    : m.calls?.some(callOpen) ? null
    : stream ? stream.note !== TOOL_NOTE && <LiveStatus stream={stream} modelName={modelName} begun={!!m.content || !!m.calls?.length} thought={hasThinking} />
    : remotePending && (
      <div className="msg-status">
        <Spinner size={15} />
        <span>{m.note || t('chat.answer.remote')}</span>
      </div>
    )

  const stats = m.stats
  const cut = stats?.finish_reason === 'length'
  /** It stopped before its end; what came until then stands. Looks the same before and after a reload. */
  const broken = !m.pending && (!!m.interrupted || (!!m.error && (!!m.content || hasThinking)))
  /** For people who want to know how fast it was: in the view "All details", and at the end of the menu. */
  const numbers = [
    stats?.tokens_per_second != null && t('chat.answer.rate', { n: wordRate(stats.tokens_per_second) }),
    stats?.seconds != null && t('common.unit.seconds', { n: decimal(stats.seconds) }),
    stats?.tokens != null && t('chat.answer.amount', { count: wordsIn(stats.tokens) }),
  ].filter(Boolean).join(' · ')
  const state = [cut && !onContinue && t('chat.answer.cut'), m.stopped && t('chat.answer.stopped'), m.edited_at && t('chat.user.edited')].filter(Boolean).join(' · ')
  const done = !live && !m.pending && (!!m.content || !!m.stopped || broken || cut || !!m.auftraege?.length)
  /** The model can end its turn while it still thinks: then there is nothing below the question. */
  const empty = !live && !m.pending && !done && !!stats && !m.error && !m.calls?.length

  return (
    <div
      className={cx('msg msg--ai', live && 'is-streaming', last && 'is-last')}
      style={minHeight ? { minHeight } : undefined}
    >
      <div className="msg__body">
        <h2 className="sr-only">{m.stats?.model || (m.pending && modelName) || t('chat.answer.heading')}</h2>
        {(hasThinking || isThinking) && (
          <div className="think">
            <button
              type="button"
              className="think__toggle"
              aria-expanded={showThinking}
              onClick={() => setShowThinking(!showThinking)}
            >
              <ChevronRight width={14} height={14} aria-hidden className="think__chev" />
              {isThinking ? (
                <span className="think__live">{t('chat.answer.thinkingLive')}</span>
              ) : (
                <span>
                  {t('chat.answer.thoughts')}
                  {m.thinkingSeconds ? <span className="think__secs"> · {t('common.unit.seconds', { n: m.thinkingSeconds })}</span> : null}
                  {m.stats?.thinking_cut ? <span className="think__secs"> · {t('chat.answer.thinkingCut')}</span> : null}
                  {m.stats?.thinking_unlimited ? <span className="think__secs"> · {t('chat.answer.thinkingUnlimited')}</span> : null}
                </span>
              )}
            </button>
            {showThinking && <div className="think__text">{m.thinking}</div>}
          </div>
        )}
        {!!m.skills?.length && <SkillsUsed skills={m.skills} />}
        <ConnectionCalls calls={m.calls?.filter((call) => !callOpen(call))} />
        {!m.content && statusLine}
        {m.content && (
          <ChoiceContext value={choice}>
          <Markdown
            answer
            text={m.content}
            onUsePrompt={onUsePrompt}
            streaming={!!m.pending}
            onPage={maxPage > 0 && onOpenPage ? onPage : undefined}
            pageLabel={pageLabel}
            maxPage={maxPage}
            onSource={sources?.length && onOpenSource ? onSource : undefined}
            sourceLabel={sourceLabel}
            maxSource={sources?.length ?? 0}
          />
          </ChoiceContext>
        )}
        {stream?.note === TOOL_NOTE && !offline && (
          <div className="msg-status">
            <Spinner size={15} />
            <span>{t('chat.answer.orderingImage')}</span>
          </div>
        )}
        {m.auftraege && m.auftraege.length > 0 && (
          <ChatAuftraege auftraege={m.auftraege} chatId={chatId} messageId={m.id} zuViele={m.auftraege_zu_viele} />
        )}
        <ConnectionCalls calls={m.calls?.filter(callOpen)} />
        {m.content && statusLine}
        {m.error && !m.pending && !broken && (
          <>
            <ErrorNote>{m.error} <NoModelHelp /></ErrorNote>
            {onRegenerate && <TryAgain onAgain={onRegenerate} again={again} disabled={!canRegenerate} />}
          </>
        )}
        {empty && onRegenerate && (
          <div className="msg-cut">
            <span className="msg-cut__label">{t('chat.lost.text')}</span>
            <button type="button" className="btn btn--secondary btn--xs" onClick={onRegenerate} disabled={!canRegenerate} title={t('chat.answer.regenerateTitle')}>
              <RotateCw width={13} height={13} aria-hidden />
              {t('chat.answer.regenerate')}
            </button>
            <OtherModel again={again} disabled={!canRegenerate} />
          </div>
        )}
        {live && <div className="msg__foot is-pending" aria-hidden />}
        {broken && (
          <div className="msg-cut">
            <span className="msg-cut__label">{t('chat.answer.interrupted')}</span>
            <span className="msg-cut__why" role={wasLive.current ? 'alert' : undefined}>{m.error ?? t('chat.answer.notFinished')}</span>
            <span className="msg-cut__acts">
              {onContinue && <ContinueButton onContinue={onContinue} disabled={!canRegenerate} />}
              {onRegenerate && (
                <button
                  type="button"
                  className="btn btn--secondary btn--xs"
                  onClick={onRegenerate}
                  disabled={!canRegenerate}
                  title={t('chat.answer.regenerateTitle')}
                >
                  <RotateCw width={13} height={13} aria-hidden />
                  {t('chat.answer.regenerate')}
                </button>
              )}
              {onRegenerate && <OtherModel again={again} disabled={!canRegenerate} />}
            </span>
          </div>
        )}
        {done && cut && !broken && onContinue && (
          <div className="msg-cut msg-cut--length">
            <span className="msg-cut__label">{t('chat.answer.cutLabel')}</span>
            <span className="msg-cut__why">{m.stats?.continued ? t('chat.answer.hitLimitAgain') : t('chat.answer.hitLimit')}</span>
            <ContinueButton onContinue={onContinue} disabled={!canRegenerate} />
          </div>
        )}
        {done && (
          <div className={cx('msg__foot', wasLive.current && 'is-fresh')}>
            {pager}
            {numbers && <span className="msg__stats msg__numbers" title={t('chat.answer.statsTitle')}>{numbers}</span>}
            {state && <span className="msg__stats">{state}</span>}
            {m.stopped && !cut && !broken && onContinue && <ContinueButton onContinue={onContinue} disabled={!canRegenerate} />}
            {m.content && mayCopy && (
              <button
                type="button"
                className="msg__copy"
                onClick={async () => {
                  const { text, html } = copyOf(m.content, sources)
                  if (await copyText(text, html)) {
                    announce(t('chat.answer.copied'))
                    setCopied(true)
                    window.setTimeout(() => setCopied(false), 1600)
                  }
                }}
                aria-label={t('chat.answer.copy')}
                title={t('chat.answer.copy')}
              >
                {copied ? <Check width={15} height={15} aria-hidden /> : <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />}
              </button>
            )}
            {m.content && !live && <Speech text={m.content} />}
            {onRegenerate && !broken && again.length > 0 && canRegenerate && (
              <MenuButton float label={t('flow.model.regenerate')} title={t('chat.answer.regenerateFootTitle')} className="msg__copy" placement="up" items={again}>
                <RotateCw width={15} height={15} strokeWidth={1.75} aria-hidden />
              </MenuButton>
            )}
            {onRegenerate && !broken && !(again.length > 0 && canRegenerate) && (
              <button
                type="button"
                className="msg__copy"
                onClick={onRegenerate}
                disabled={!canRegenerate}
                aria-label={t('chat.answer.regenerate')}
                title={t('chat.answer.regenerateFootTitle')}
              >
                <RotateCw width={15} height={15} strokeWidth={1.75} aria-hidden />
              </button>
            )}
            {onOpenFile && (
              <button type="button" className="msg__copy" onClick={onOpenFile} title={t('chat.docs.openAnswerTitle')} aria-label={t('chat.docs.openAnswer')}>
                <FileText width={15} height={15} strokeWidth={1.75} aria-hidden />
              </button>
            )}
            {around?.buttons}
          </div>
        )}
        {!done && !live && !m.pending && pager && <div className="msg__foot">{pager}</div>}
        {done && around?.below}
        {children}
      </div>
    </div>
  )
}

/** What choosing a persona changes, shown in the menu ("turns thinking on · Precise"). */
function personaHint(p: Persona): string {
  if (p.profile) {
    const profile = profileLabel(p.profile)
    return translate(p.thinking ? 'chat.persona.thinkingOnWith' : 'chat.persona.thinkingOffWith', { profile })
  }
  return translate(p.thinking ? 'chat.persona.thinkingOn' : 'chat.persona.thinkingOff')
}
