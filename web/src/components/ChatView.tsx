import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  Bookmark,
  Brain,
  Check,
  ChevronRight,
  Copy,
  Download,
  Ellipsis,
  Hourglass,
  ImagePlus,
  Menu,
  Paperclip,
  Pencil,
  Pin,
  PinOff,
  Printer,
  RotateCw,
  ScrollText,
  SlidersHorizontal,
  Sparkles,
  Square,
  SquarePen,
  StepForward,
  UserRound,
  WandSparkles,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type { ChatDocument, KnowledgePassage, Persona, SamplerProfile } from '../api/types'
import { BusyError, KNOWLEDGE_NOTE, PROFILE_LABELS, TOOL_NOTE, VISION_NOTE, type ChatsApi, type SendMode, type UiMessage } from '../state/chats'
import { errorText, useStudio, type HelperState } from '../state/studio'
import { chatToMarkdown, downloadText, markdownFileName, noteDraftFrom, rememberDraft } from '../lib/chatExport'
import { approx, decimal, integer, loadingText } from '../lib/format'
import { ChatSettings, type SettingsTab } from './ChatSettings'
import { ChipMenu, ContextMeter, ContinuedFrom, ContinuedIn, LongChatNote, MenuButton, NoteSuggest, SummaryProgress, contextLevel, type MenuEntry } from './ChatExtras'
import { Markdown } from './Markdown'
import { ComposerDocs, DOC_ACCEPT, DocumentViewer, MessageDocs, useDocumentDrafts } from './ChatDocuments'
import { ChatImageViewer, ComposerImages, IMAGE_ACCEPT, MessageImages, isImageFile, useImageDrafts } from './ChatImages'
import { DictateChip } from './Diktat'
import { KnowledgeChip, MessageSources, PassageDialog, sourceName, useKnowledgeToggle } from './Wissen'
import type { ChatImage } from '../api/types'
import { CHAT_FOCUS_EVENT, highlightTerms, type ChatFocus } from '../lib/chatSearch'
import { ModelPill } from './ModelPill'
import { ChatAuftraege } from './Gross'
import { ProjektTag, useActiveProjekt } from './Projekte'
import { COARSE_QUERY, ConfirmDialog, ErrorNote, IconButton, MOD, PHONE_QUERY, Spinner, copyText, cx, useAnnounce, useMediaQuery, useNow, useToast, useToastClearance } from './ui'
import { promptLang } from '../lib/promptTools'

/** Stable empty list, so effects that depend on the messages do not re-run every render. */
const NO_MESSAGES: UiMessage[] = []

const SUGGESTIONS = [
  { label: 'Bild-Prompt: Porträt bei Kerzenlicht', text: 'Schreib mir einen Bild-Prompt für ein ruhiges Porträt bei Kerzenlicht.' },
  { label: 'Wie baut ein Diffusionsmodell ein Bild?', text: 'Erklär mir in drei Sätzen, wie ein Diffusionsmodell ein Bild aufbaut.' },
  { label: 'Absage an den Vermieter', text: 'Hilf mir, eine höfliche Absage an einen Vermieter zu formulieren.' },
]

const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

const PROFILE_HINTS: Record<SamplerProfile, string> = {
  praezise: 'Sachlich, wenig Zufall',
  normal: 'Empfehlung von Qwen',
  kreativ: 'Mehr Abwechslung',
}

interface Props {
  chats: ChatsApi
  active: boolean
  onOpenDrawer: () => void
  /** Phone drawer open (the menu button says so to the screen reader). */
  drawerOpen?: boolean
  showMenuButton: boolean
  /** "Im Bild-Modus verwenden": put the helper's prompt into the image composer and switch. */
  onUsePrompt: (prompt: string) => void
  /** Shell's new chat: pushes /chat (keeps the old chat in history) and focuses the composer. */
  onNewChat: () => void
  composerFocus: number
  /**
   * From the gallery ("Im Chat besprechen", "Bild prüfen lassen"): images for a new chat. With
   * `text` the message goes out right away (the critique), otherwise the images wait in the composer.
   */
  incoming?: { seq: number; images: ChatImage[]; text?: string | null } | null
}

export function ChatView({ chats, active: visible, onOpenDrawer, drawerOpen, showMenuButton, onUsePrompt, onNewChat, composerFocus, incoming }: Props) {
  const { connection, runPromptHelper, helper, chatHelper, status } = useStudio()
  const toast = useToast()
  const compact = useMediaQuery(PHONE_QUERY)
  const coarse = useMediaQuery(COARSE_QUERY)
  const { active, activeId, activeSummary, stream } = chats
  const [personas, setPersonas] = useState<Persona[]>([])
  const [settings, setSettings] = useState<{ open: boolean; tab: SettingsTab }>({ open: false, tab: 'personas' })
  /** Own message being edited in place. */
  const [editing, setEditing] = useState<{ key: string; id: string; text: string } | null>(null)
  /** "Merk dir das": the draft note under a turn (from "merk dir …" or the Merken action). */
  const [noteFor, setNoteFor] = useState<{ key: string; text: string } | null>(null)
  const [dismissedNotes, setDismissedNotes] = useState<Set<string>>(() => new Set())
  /** "Erneut senden" in the middle of a chat replaces what follows: ask first. */
  const [confirmResend, setConfirmResend] = useState<{ id: string; content: string; after: number } | null>(null)
  const [text, setText] = useState('')
  const [sendError, setSendError] = useState<string | null>(null)
  const [sendNote, setSendNote] = useState<string | null>(null)
  const [atBottom, setAtBottom] = useState(true)
  /** Room below the newest question so the answer grows downward without moving the page. */
  const [tail, setTail] = useState<{ key: string; px: number } | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const pinNext = useRef(false)
  /** Documents attached in the composer (text already extracted on the server). */
  const docs = useDocumentDrafts()
  /** Images for Qwen to look at (only when Qwen3.6 has its image encoder). */
  const images = useImageDrafts()
  const vision = !!status?.llm.vision
  const [shownImage, setShownImage] = useState<ChatImage | null>(null)
  /** "Wissen": passages from your shared folders go with the question. */
  const [withKnowledge, setWithKnowledge] = useKnowledgeToggle()
  const knowledge = status?.leerlauf?.wissen
  const knowledgeOffered = !!knowledge?.available && knowledge.folders > 0
  const [shownPassage, setShownPassage] = useState<KnowledgePassage | null>(null)
  // a gallery image for a new chat: into the composer, or (critique) straight to Qwen
  const handledIncoming = useRef(0)
  const adoptImage = images.adopt
  useEffect(() => {
    if (!incoming || incoming.seq === handledIncoming.current || activeId) return
    handledIncoming.current = incoming.seq
    const toComposer = (note?: string) => {
      for (const im of incoming.images) adoptImage(im)
      if (incoming.text) setText(incoming.text)
      if (note) setSendNote(note)
      requestAnimationFrame(() => inputRef.current?.focus())
    }
    if (!incoming.text) {
      toComposer()
      return
    }
    pinNext.current = true
    chats
      .send(incoming.text, { kind: 'message', images: incoming.images })
      .then((ok) => {
        if (!ok) toComposer('Qwen antwortet gerade woanders. Die Bildkritik liegt bereit; schick sie, sobald die Antwort da ist.')
      })
      .catch((err) => {
        toComposer()
        setSendError(errorText(err))
      })
  }, [incoming, activeId, chats, adoptImage])
  const fileRef = useRef<HTMLInputElement>(null)
  const barRef = useRef<HTMLDivElement>(null)
  // The bar is one row. When it would overflow (mic, Wissen, recording …), the style and persona
  // menus and the prompt helper fold into icon chips (`data-tight`), labels stay as aria-labels.
  // Still too wide after folding (extreme zoom), it wraps (`data-wrap`, not observed: no loop).
  useLayoutEffect(() => {
    const bar = barRef.current
    if (!bar) return
    const check = () => {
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
    // chips appear, vanish or change (mic recording, Wissen chip): measure again
    const mutate = new MutationObserver(check)
    mutate.observe(bar, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class'] })
    return () => {
      cancelAnimationFrame(frame)
      resize.disconnect()
      mutate.disconnect()
    }
  }, [])
  const [dropping, setDropping] = useState(false)
  /** Page view of a sent document ("(S. 3)" in an answer, or a click on the card). */
  const [viewer, setViewer] = useState<{ doc: ChatDocument; page: number | null; choices?: ChatDocument[] } | null>(null)
  const openPage = useCallback(
    (doc: ChatDocument, page: number | null, choices?: ChatDocument[]) => setViewer({ doc, page, choices }),
    [],
  )
  /** Focus to restore once the edit box is gone (keyboard users keep their place). */
  const focusAfterEdit = useRef<string | null>(null)
  /** Denken and Antwortstil before a persona set its own defaults; "Standard" restores them. */
  const beforePersona = useRef<{ thinking: boolean; profile: SamplerProfile } | null>(null)
  /** A search hit to show once its chat is open. */
  const [found, setFound] = useState<ChatFocus | null>(null)

  const streamingHere = !!stream && (stream.chatId === activeId || (!activeId && stream.chatId === ''))
  const streamingElsewhere = !!stream && !streamingHere
  const offline = connection === 'offline'
  // the Mac is still writing an answer here that this device does not stream (e.g. after a drop)
  const remoteHere = !!active?.remote && !streamingHere

  const title = activeSummary?.title || (activeId ? 'Chat' : 'Neuer Chat')
  // the open chat's project (a new chat joins the active one): its context goes to Qwen
  const { list: projektList, projekt: activeProjekt } = useActiveProjekt()
  const chatProjekt = activeId ? (projektList?.find((p) => p.id === activeSummary?.projekt_id) ?? null) : activeProjekt
  const messages = active?.messages ?? NO_MESSAGES
  const meta = active?.meta
  const continuedFrom = meta?.summary && meta.summary_of ? meta.summary_of : null
  const empty = (!activeId || (!!active?.loaded && messages.length === 0)) && !streamingHere && !continuedFrom
  useToastClearance(wrapRef, visible, empty)
  const summaryHere = chats.summary && chats.summary.chatId === activeId ? chats.summary : null
  const ctxLevel = contextLevel(meta?.context)
  const persona = personas.find((p) => p.id === chats.persona) ?? null

  const loadPersonas = useCallback(async () => {
    try {
      setPersonas(await api.personas())
    } catch {
      /* the chip shows "Standard"; the dialog reports errors itself */
    }
  }, [])
  useEffect(() => {
    if (visible && connection !== 'offline') void loadPersonas()
  }, [visible, connection, loadPersonas])

  // a file dropped next to the chat (sidebar, header): App's window guard keeps Studio in the tab

  // another chat: no edit box, no note draft from the previous one
  useEffect(() => {
    setEditing(null)
    setNoteFor(null)
    setViewer(null)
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
      target.scrollIntoView({ block: 'center', behavior: reduceMotion() ? 'auto' : 'smooth' })
      target.classList.add('is-found')
      const unmark = highlightTerms(target, found.terms)
      const clear = () => {
        target.classList.remove('is-found')
        unmark()
      }
      foundMark.current = { clear, timer: window.setTimeout(clear, 4000) }
    })
    return () => cancelAnimationFrame(raf)
  }, [found, activeId, active?.loaded, messages, openPage])

  const openSettings = (tab: SettingsTab) => setSettings({ open: true, tab })

  const onScroll = () => {
    const el = scroller.current
    if (!el) return
    const bottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80
    setAtBottom((b) => (b === bottom ? b : bottom))
  }

  // opening a chat shows its end
  useLayoutEffect(() => {
    setTail(null)
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
    setAtBottom(true)
  }, [activeId, active?.loaded])

  // a question was sent: pin it to the top and let the answer grow below it (no auto-scroll)
  useLayoutEffect(() => {
    if (!pinNext.current) return
    const el = scroller.current
    const lastUser = [...messages].reverse().find((m) => m.role === 'user')
    const answer = messages[messages.length - 1]
    if (!el || !lastUser || !answer || answer.role !== 'assistant') return
    const userEl = el.querySelector<HTMLElement>(`[data-turn="${lastUser.key}"]`)
    if (!userEl) return
    pinNext.current = false
    // attached images, documents and "Fundstellen" sit above the bubble in the same turn
    // (.msg-turn is display: contents): pin the turn's first piece, not the bubble, or they
    // end up scrolled away under the header
    // (the sr-only "Du" heading comes first but has no box of its own: skip it)
    const first = userEl.parentElement?.querySelector<HTMLElement>(':scope > :not(.sr-only)') ?? userEl
    const turnHeight = userEl.offsetTop + userEl.offsetHeight - first.offsetTop
    const px = Math.max(0, el.clientHeight - turnHeight - 28 - 16 - 24)
    setTail({ key: answer.key, px })
    requestAnimationFrame(() => {
      el.scrollTo({ top: Math.max(0, first.offsetTop - 16), behavior: reduceMotion() ? 'auto' : 'smooth' })
    })
  }, [messages])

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

  // autosize the composer
  useLayoutEffect(() => {
    const ta = inputRef.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = `${Math.min(ta.scrollHeight, Math.round(window.innerHeight * 0.4))}px`
  }, [text])

  useEffect(() => {
    if (!remoteHere) setSendNote(null)
  }, [remoteHere])

  // one quiet line for screen readers per phase; tokens are never announced
  const [announce, setAnnounce] = useState('')
  const wasStreaming = useRef(false)
  const phase = streamingHere ? stream?.phase : undefined
  const waitNote = streamingHere ? stream?.note : null
  useEffect(() => {
    if (phase) {
      wasStreaming.current = true
      const say: Record<string, string> = {
        waiting: 'Qwen wartet auf den Bildauftrag',
        loading: 'Qwen wird geladen',
        thinking: 'Qwen denkt nach',
        writing: 'Qwen schreibt',
      }
      // waiting: say what Qwen waits for (image job, another answer, an unload), without the suffix
      const note = phase === 'waiting' ? waitNote?.replace(/ · .*$/, '').replace(/\.$/, '') : null
      if (note) setAnnounce(note)
      else if (say[phase]) setAnnounce(say[phase])
    } else if (wasStreaming.current) {
      wasStreaming.current = false
      setAnnounce('Antwort fertig')
    }
  }, [phase, waitNote])

  // the long-chat note is no live region (its numbers change after every answer):
  // say it once when the chat becomes long or full
  const lastLevel = useRef<{ chat: string | null; level: string }>({ chat: null, level: 'ok' })
  useEffect(() => {
    const prev = lastLevel.current
    lastLevel.current = { chat: activeId, level: ctxLevel }
    if (prev.chat !== activeId || prev.level === ctxLevel || meta?.continued_in) return
    const say =
      ctxLevel === 'full'
        ? 'Dieser Chat ist voll. Fass ihn zusammen, um weiterzuschreiben.'
        : ctxLevel === 'warn' && (prev.level === 'ok' || prev.level === 'none')
          ? 'Der Chat wird lang. Zusammenfassen hilft.'
          : null
    if (say) setAnnounce((a) => (a === 'Antwort fertig' ? `${a}. ${say}` : say))
  }, [activeId, ctxLevel, meta?.continued_in])

  /** Files from the picker, a drop or a paste: images to Qwen's eyes, the rest as documents. */
  const attachFiles = (files: Iterable<File>) => {
    const list = [...files]
    const pics = list.filter(isImageFile)
    const rest = list.filter((f) => !isImageFile(f))
    if (pics.length) {
      if (vision) images.add(pics)
      else toast('Qwen kann hier keine Bilder ansehen: Der Bild-Teil des Modells fehlt.', 'error')
    }
    if (rest.length) docs.add(rest)
  }

  const submit = async () => {
    const t = text.trim()
    const attached = docs.ready
    const pics = images.ready
    if ((!t && attached.length === 0 && pics.length === 0) || docs.uploading || images.uploading || stream || offline || remoteHere)
      return
    setSendError(null)
    setSendNote(null)
    setText('')
    pinNext.current = true
    // the images move onto the message right away (not only once the answer is done)
    const sentImages = images.take()
    let ok = false
    try {
      ok = await chats.send(t, { kind: 'message', documents: attached, images: pics, wissen: knowledgeOffered && withKnowledge })
      if (ok) docs.clear()
    } catch (err) {
      setText(t)
      if (err instanceof BusyError) setSendNote(err.message)
      else setSendError(errorText(err))
    } finally {
      // not sent (error, or nothing went out): the images come back to the composer
      sentImages(ok)
    }
  }

  const canResend = !stream && !offline && !remoteHere && !active?.remote && !summaryHere?.running

  /** Regenerate, edit or continue: same error handling as sending. */
  const run = async (text: string, mode: SendMode, pin = true) => {
    if (!canResend) return false
    setSendError(null)
    setSendNote(null)
    pinNext.current = pin
    try {
      return await chats.send(text, mode)
    } catch (err) {
      if (err instanceof BusyError) setSendNote(err.message)
      else setSendError(errorText(err))
      return false
    }
  }

  // a stored question without an answer (server lost it): answer it where it stands.
  // The last one is answered again; one in the middle replaces what follows (after a confirm).
  const resend = (m: UiMessage, index: number) => {
    const after = messages.length - 1 - index
    if (after === 0) void run('', { kind: 'regenerate' })
    else if (m.id) setConfirmResend({ id: m.id, content: m.content, after })
  }

  // "Neu erzeugen": the last answer makes way for a new one
  const regenerate = () => void run('', { kind: 'regenerate' })
  // "Weiter": the answer was cut at the length limit
  const continueAnswer = () => void run('', { kind: 'continue' }, false)

  const submitEdit = async () => {
    if (!editing) return
    const t = editing.text.trim()
    if (!t) return
    const target = editing
    focusAfterEdit.current = '#composer-input'
    setEditing(null)
    const ok = await run(t, { kind: 'edit', messageId: target.id })
    if (!ok) setEditing(target)
  }
  const cancelEdit = () => {
    if (editing) focusAfterEdit.current = `[data-turn="${CSS.escape(editing.key)}"] [data-act="edit"]`
    setEditing(null)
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
      await chats.setChatPersona(p?.id ?? null)
      if (p) {
        // the persona's own defaults: Denken and, if it has one, the answer style.
        // What was set before is kept, so that "Standard" brings it back.
        if (!beforePersona.current) beforePersona.current = { thinking: chats.thinking, profile: chats.profile }
        chats.setThinking(p.thinking)
        if (p.profile) chats.setProfile(p.profile)
      } else if (beforePersona.current) {
        chats.setThinking(beforePersona.current.thinking)
        chats.setProfile(beforePersona.current.profile)
        beforePersona.current = null
      }
    } catch (err) {
      toast(`Persona ließ sich nicht setzen: ${errorText(err)}`, 'error')
    }
  }

  const exportMarkdown = () =>
    chatToMarkdown(title, messages.filter((m) => !m.pending), {
      persona: persona?.name ?? null,
      summary: meta?.summary ?? null,
      summary_of: meta?.summary_of ?? null,
    })

  const saveNote = async (text: string) => {
    try {
      await api.addNote(text)
    } catch (err) {
      throw new Error(errorText(err), { cause: err })
    }
    if (noteFor) setDismissedNotes((d) => new Set(d).add(noteFor.key))
    setNoteFor(null)
    toast('Notiz gespeichert. Qwen bekommt sie ab der nächsten Antwort.', 'neutral', {
      label: 'Notizen',
      onClick: () => openSettings('notizen'),
    })
  }

  const summarize = async () => {
    if (!activeId || stream) return
    setSendError(null)
    await chats.summarize()
  }

  const helperFromComposer = () => {
    const idea = text.trim()
    if (!idea) {
      inputRef.current?.focus()
      return
    }
    setText('')
    runPromptHelper(idea, 'chat')
  }
  const helperHere = !!chatHelper && (chatHelper.running || !!chatHelper.result || !!chatHelper.error)

  const chatFull = ctxLevel === 'full'
  const canSend =
    (!!text.trim() || docs.ready.length > 0 || images.ready.length > 0) &&
    !docs.uploading &&
    !images.uploading &&
    !stream &&
    !offline &&
    !remoteHere &&
    !chatFull &&
    !summaryHere?.running
  // which documents an answer's "(S. 3)" points to: those of the nearest own message before it
  const answerDocs = useMemo(() => {
    const map = new Map<string, ChatDocument[]>()
    let last: ChatDocument[] = []
    for (const m of messages) {
      if (m.role === 'user' && m.documents?.length) last = m.documents.filter((d) => d.kind === 'pdf')
      else if (m.role === 'assistant' && last.length) map.set(m.key, last)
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

  // "merk dir …" in the newest question: offer to keep it as a note once the answer is there
  const autoNote = useMemo(() => {
    const last = messages[messages.length - 1]
    const q = messages[messages.length - 2]
    if (!last || last.role !== 'assistant' || last.pending || !q || q.role !== 'user') return null
    const draft = rememberDraft(q.content)
    return draft ? { key: q.key, text: draft } : null
  }, [messages])
  const noteDraft = noteFor ?? (autoNote && !dismissedNotes.has(autoNote.key) ? autoNote : null)

  const pinned = !!activeSummary?.pinned
  const headerItems: MenuEntry[] = [
    {
      key: 'pin',
      label: pinned ? 'Nicht mehr anheften' : 'Anheften',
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
          toast(pinned ? 'Nicht mehr angeheftet.' : 'Angeheftet. Der Chat steht jetzt oben in der Seitenleiste.')
        } catch (err) {
          toast(`${pinned ? 'Lösen' : 'Anheften'} fehlgeschlagen: ${errorText(err)}`, 'error')
        }
      },
    },
    {
      key: 'md',
      separated: true,
      label: 'Als Markdown laden',
      icon: <Download width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0,
      onSelect: () => downloadText(markdownFileName(title), exportMarkdown()),
    },
    {
      key: 'copy',
      label: 'Ganzen Chat kopieren',
      icon: <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0,
      onSelect: async () => {
        if (await copyText(exportMarkdown())) toast('Chat als Markdown kopiert.')
        else toast('Kopieren ging nicht. Lade den Chat als Markdown.', 'error')
      },
    },
    {
      key: 'print',
      label: 'Drucken oder als PDF …',
      icon: <Printer width={15} height={15} strokeWidth={1.75} aria-hidden />,
      disabled: messages.length === 0,
      onSelect: () => window.print(),
    },
    {
      key: 'sum',
      label: 'Zusammenfassen und neu weiter',
      icon: <ScrollText width={15} height={15} strokeWidth={1.75} aria-hidden />,
      separated: true,
      disabled:
        !activeId || !messages.some((m) => m.role === 'assistant' && !m.pending) || !canResend || !!meta?.continued_in,
      onSelect: () => void summarize(),
    },
    {
      key: 'settings',
      label: 'Personas und Notizen …',
      icon: <UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />,
      onSelect: () => openSettings('personas'),
    },
  ]

  const profileItems: MenuEntry[] = (['praezise', 'normal', 'kreativ'] as SamplerProfile[]).map((p) => ({
    key: p,
    label: PROFILE_LABELS[p],
    hint: PROFILE_HINTS[p],
    checked: chats.profile === p,
    onSelect: () => chats.setProfile(p),
  }))

  const personaItems: MenuEntry[] = [
    {
      key: 'std',
      label: 'Standard',
      hint: beforePersona.current ? 'stellt Denken und Stil zurück' : undefined,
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
      label: 'Personas bearbeiten …',
      icon: <Pencil width={14} height={14} strokeWidth={1.75} aria-hidden />,
      separated: true,
      onSelect: () => openSettings('personas'),
    },
  ]

  return (
    <main
      className={cx('pane chat', empty && 'chat--empty')}
      aria-label="Chat"
      hidden={!visible || undefined}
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
        if (offline) toast('Server nicht erreichbar. Häng das Dokument an, sobald er wieder läuft.', 'error')
        else if (e.dataTransfer.files.length) attachFiles(e.dataTransfer.files)
      }}
    >
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label="Seitenleiste öffnen"
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title" title={title}>
          {title}
        </h1>
        <ProjektTag projekt={chatProjekt} />
        <ContextMeter ctx={meta?.context} />
        <MenuButton label="Chat-Aktionen" className="icon-btn" items={headerItems}>
          <Ellipsis width={18} height={18} strokeWidth={1.75} aria-hidden />
        </MenuButton>
        <ModelPill stream={stream} compact={compact} />
        {compact && (
          <IconButton label={`Neuer Chat (${MOD}⇧O)`} onClick={onNewChat}>
            <SquarePen width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
      </header>

      <p className="sr-only" role="status">
        {announce}
      </p>

      <div className="conv-scroll" ref={scroller} onScroll={onScroll}>
        <div className="conv" role="log" aria-live="off" aria-label="Unterhaltung">
          {activeId && active?.loading && !active.loaded && <ConversationSkeleton />}
          {activeId && active?.error && !active.loaded && (
            <ErrorNote onRetry={() => chats.retryConversation(activeId)}>
              Chat konnte nicht geladen werden. {active.error}
            </ErrorNote>
          )}
          {empty && (
            <div className="conv-empty">
              <h2 className="conv-empty__title">Woran arbeitest du?</h2>
              <p className="conv-empty__text">Qwen3.6 läuft lokal auf diesem Mac. Bilder entstehen im Modus „Bild“.</p>
            </div>
          )}
          {continuedFrom && meta?.summary && (
            <ContinuedFrom title={continuedFrom.title} summary={meta.summary} onOpen={() => chats.selectChat(continuedFrom.id)} />
          )}
          {messages.map((m, i) => {
            if (m.role !== 'user') {
              const isLastMsg = !messages[i + 1]
              return (
                <div key={m.key} className="msg-turn" data-msg-id={m.id}>
                  <AssistantMessage
                    m={m}
                    chatId={activeId}
                    live={streamingHere && !!m.pending}
                    stream={stream}
                    last={m.key === lastAssistantKey}
                    minHeight={tail?.key === m.key ? tail.px : undefined}
                    onUsePrompt={onUsePrompt}
                    onRegenerate={isLastMsg && !m.pending ? regenerate : undefined}
                    onContinue={isLastMsg && !m.pending && m.stats?.finish_reason === 'length' && !chatFull ? continueAnswer : undefined}
                    canRegenerate={canResend}
                    pageDocs={answerDocs.get(m.key)}
                    onOpenPage={openPage}
                    sources={answerSources.get(m.key)}
                    onOpenSource={setShownPassage}
                  />
                  {noteDraft && isLastMsg && messages[i - 1]?.key === noteDraft.key && (
                    <NoteSuggest
                      initial={noteDraft.text}
                      onSave={saveNote}
                      onDismiss={() => {
                        setDismissedNotes((d) => new Set(d).add(noteDraft.key))
                        setNoteFor(null)
                      }}
                    />
                  )}
                </div>
              )
            }
            const next = messages[i + 1]
            // no answer follows this question and none is on its way: the turn was lost
            const lost = next ? next.role === 'user' : !streamingHere && !remoteHere && !active?.remote
            const isEditing = editing?.key === m.key
            return (
              <div key={m.key} className="msg-turn" data-msg-id={m.id}>
                <h2 className="sr-only">Du</h2>
                {!!m.images?.length && !isEditing && <MessageImages images={m.images} onOpen={setShownImage} />}
                {!!m.documents?.length && !isEditing && (
                  <MessageDocs docs={m.documents} onOpen={(d) => openPage(d, d.kind === 'pdf' ? 1 : null)} />
                )}
                {m.wissen && !isEditing && <MessageSources passages={m.wissen} hint={m.wissen_hinweis} onOpen={setShownPassage} />}
                <div className={cx('msg msg--user', isEditing && 'is-editing')} data-turn={m.key}>
                  {isEditing ? (
                    <EditBox
                      text={editing.text}
                      replaces={messages.length - 1 - i}
                      onChange={(t) => setEditing({ ...editing, text: t })}
                      onCancel={cancelEdit}
                      onSubmit={submitEdit}
                      coarse={coarse}
                    />
                  ) : (
                    <>
                      <div className="msg__bubble">{m.content}</div>
                      <UserActions
                        m={m}
                        canEdit={canResend && !!m.id}
                        onEdit={() => m.id && setEditing({ key: m.key, id: m.id, text: m.content })}
                        onRemember={() => setNoteFor({ key: m.key, text: noteDraftFrom(m.content) })}
                      />
                    </>
                  )}
                </div>
                {noteFor && noteFor.key === m.key && (next?.role !== 'assistant' || !!messages[i + 2]) && (
                  <NoteSuggest initial={noteFor.text} onSave={saveNote} onDismiss={() => setNoteFor(null)} focus />
                )}
                {lost && !isEditing && (
                  <LostReply
                    disabled={!canResend}
                    hint={!next ? 'Stellt die Frage noch einmal' : 'Beantwortet die Frage hier neu; die Nachrichten danach werden ersetzt'}
                    onResend={() => resend(m, i)}
                  />
                )}
              </div>
            )
          })}
          {meta?.continued_in && !streamingHere && (
            <ContinuedIn title={meta.continued_in.title} onOpen={() => chats.selectChat(meta.continued_in!.id)} />
          )}
        </div>
      </div>

      <div className="composer-wrap" ref={wrapRef}>
        {!empty && (
          <button
            type="button"
            className={cx('jump', !atBottom && 'is-shown')}
            aria-label="Nach unten"
            title="Nach unten"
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
        {!summaryHere && meta?.context && !meta.continued_in && (
          <LongChatNote ctx={meta.context} onSummarize={() => void summarize()} disabled={!canResend} />
        )}
        {sendError && (
          <div className="composer-error">
            <ErrorNote>{sendError}</ErrorNote>
          </div>
        )}
        {sendNote ? (
          <p className="composer-info" role="status">
            <Hourglass width={14} height={14} aria-hidden />
            {sendNote}
          </p>
        ) : (
          (streamingElsewhere || remoteHere) && (
            <p className="composer-info" role="status">
              <Hourglass width={14} height={14} aria-hidden />
              {streamingElsewhere ? 'Qwen antwortet in einem anderen Chat. Senden geht danach.' : 'Qwen antwortet noch.'}
            </p>
          )
        )}
        <form
          className={cx('composer', offline && 'is-disabled', dropping && 'is-dropping')}
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <ComposerImages drafts={images.drafts} onRemove={images.remove} />
          <ComposerDocs drafts={docs.drafts} onRemove={docs.remove} />
          <label htmlFor="composer-input" className="sr-only">
            Nachricht an Qwen3.6
          </label>
          <textarea
            id="composer-input"
            ref={inputRef}
            className="composer__input"
            rows={1}
            value={text}
            placeholder={
              offline
                ? 'Server nicht erreichbar'
                : chatFull
                  ? 'Chat ist voll – erst zusammenfassen'
                  : docs.ready.length > 1
                    ? 'Was möchtest du über die Dokumente wissen?'
                    : docs.ready.length === 1
                      ? 'Was möchtest du über das Dokument wissen?'
                      : images.ready.length > 1
                        ? 'Was möchtest du über die Bilder wissen?'
                        : images.ready.length === 1
                          ? 'Was möchtest du über das Bild wissen?'
                          : 'Nachricht an Qwen3.6 …'
            }
            onChange={(e) => setText(e.target.value)}
            onPaste={(e) => {
              // a screenshot or photo from the clipboard: attach it (text pastes as usual)
              const files = [...e.clipboardData.files].filter(isImageFile)
              if (!files.length) return
              e.preventDefault()
              attachFiles(files)
            }}
            onKeyDown={(e) => {
              // touch keyboards have no Shift+Return: there Return is a new line, the button sends
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && (!coarse || e.metaKey || e.ctrlKey)) {
                e.preventDefault()
                e.stopPropagation()
                submit()
              }
            }}
            disabled={offline}
            enterKeyHint={coarse ? 'enter' : 'send'}
          />
          <div className="composer__bar" ref={barRef}>
            <input
              ref={fileRef}
              type="file"
              accept={vision ? `${DOC_ACCEPT},${IMAGE_ACCEPT}` : DOC_ACCEPT}
              multiple
              hidden
              tabIndex={-1}
              onChange={(e) => {
                if (e.target.files?.length) attachFiles(e.target.files)
                e.target.value = ''
              }}
            />
            <button
              type="button"
              className="chip chip--icon"
              onClick={() => fileRef.current?.click()}
              disabled={offline}
              aria-label={vision ? 'Dokument oder Bild anhängen' : 'Dokument anhängen'}
              title={
                vision
                  ? 'PDF, TXT, Markdown oder ein Bild anhängen (oder hierher ziehen, Bilder auch einfügen)'
                  : 'PDF, TXT oder Markdown anhängen (oder hierher ziehen)'
              }
            >
              <Paperclip width={15} height={15} strokeWidth={1.75} aria-hidden />
            </button>
            <DictateChip inputRef={inputRef} onInsert={setText} disabled={chatFull} label="Nachricht diktieren" />
            {knowledgeOffered && knowledge && <KnowledgeChip on={withKnowledge} onToggle={setWithKnowledge} status={knowledge} />}
            <button
              type="button"
              className={cx('chip', chats.thinking && 'is-on')}
              aria-pressed={chats.thinking}
              onClick={() => chats.setThinking(!chats.thinking)}
              title="Qwen denkt vor der Antwort nach. Langsamer, oft gründlicher."
            >
              <Brain width={15} height={15} strokeWidth={1.75} aria-hidden />
              <span className="chip-label">Denken</span>
            </button>
            <ChipMenu
              icon={<SlidersHorizontal width={15} height={15} strokeWidth={1.75} aria-hidden />}
              text={PROFILE_LABELS[chats.profile]}
              label={`Antwortstil: ${PROFILE_LABELS[chats.profile]}`}
              items={profileItems}
              className="chip--fold"
            />
            <ChipMenu
              icon={<UserRound width={15} height={15} strokeWidth={1.75} aria-hidden />}
              text={persona?.name ?? 'Standard'}
              label={`Persona: ${persona?.name ?? 'Standard'}`}
              items={personaItems}
              on={!!persona}
              className="chip--fold"
            />
            <button
              type="button"
              className="chip chip--fold"
              aria-label="Prompt-Helfer"
              onClick={helperFromComposer}
              disabled={offline || helper.running}
              title="Macht aus deiner Idee einen englischen Bild-Prompt"
            >
              {helper.running && helper.target === 'chat' ? (
                <Spinner size={14} />
              ) : (
                <Sparkles width={15} height={15} strokeWidth={1.75} aria-hidden />
              )}
              <span className="chip-label">Prompt-Helfer</span>
            </button>
            {streamingHere ? (
              <button
                type="button"
                className="send send--stop"
                onClick={chats.stop}
                aria-label="Antwort stoppen"
                title="Antwort stoppen"
                disabled={stream?.stopping}
              >
                {stream?.stopping ? <Spinner size={16} /> : <Square width={14} height={14} fill="currentColor" aria-hidden />}
              </button>
            ) : (
              <button
                type="submit"
                className="send"
                aria-label="Senden"
                title={remoteHere ? 'Qwen antwortet noch' : coarse ? 'Senden' : 'Senden (Enter)'}
                disabled={!canSend}
              >
                <ArrowUp width={18} height={18} aria-hidden strokeWidth={2.25} />
              </button>
            )}
          </div>
        </form>
        {empty && (
          <div className="suggest-row" role="group" aria-label="Vorschläge">
            {SUGGESTIONS.map((s) => (
              <button
                key={s.label}
                type="button"
                className="suggest"
                title={s.text}
                onClick={() => {
                  setText(s.text)
                  inputRef.current?.focus()
                }}
              >
                {s.label}
              </button>
            ))}
          </div>
        )}
      </div>
      <ConfirmDialog
        open={!!confirmResend}
        title="Frage hier neu beantworten?"
        confirmLabel="Neu beantworten"
        onCancel={() => setConfirmResend(null)}
        onConfirm={() => {
          const c = confirmResend
          setConfirmResend(null)
          if (c) void run(c.content, { kind: 'edit', messageId: c.id })
        }}
      >
        {confirmResend?.after === 1
          ? 'Qwen beantwortet die Frage an ihrer Stelle. Die Nachricht danach wird ersetzt.'
          : `Qwen beantwortet die Frage an ihrer Stelle. Die ${confirmResend?.after ?? 0} Nachrichten danach werden ersetzt.`}
      </ConfirmDialog>
      <DocumentViewer
        chatId={activeId}
        doc={viewer?.doc ?? null}
        page={viewer?.page ?? null}
        choices={viewer?.choices}
        onChoose={(doc) => setViewer((v) => (v ? { ...v, doc } : v))}
        onClose={() => setViewer(null)}
      />
      <ChatImageViewer image={shownImage} onClose={() => setShownImage(null)} />
      <PassageDialog passage={shownPassage} onClose={() => setShownPassage(null)} />
      <ChatSettings
        open={settings.open}
        tab={settings.tab}
        onTab={(tab) => setSettings((s) => ({ ...s, tab }))}
        onClose={() => setSettings((s) => ({ ...s, open: false }))}
        onPersonasChanged={loadPersonas}
      />
    </main>
  )
}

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
  replaces: number
  onChange: (t: string) => void
  onCancel: () => void
  onSubmit: () => void
  coarse: boolean
}) {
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
        Nachricht bearbeiten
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
          {replaces > 0 ? (replaces === 1 ? 'Ersetzt die Antwort danach.' : `Ersetzt die ${replaces} Nachrichten danach.`) : 'Qwen antwortet neu.'}
        </span>
        <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>
          Abbrechen
        </button>
        <button type="submit" className="btn btn--primary btn--sm" disabled={!text.trim()}>
          Senden
        </button>
      </div>
    </form>
  )
}

/** Under an own message (on hover or focus): edit, remember as a note, copy. */
function UserActions({ m, canEdit, onEdit, onRemember }: { m: UiMessage; canEdit: boolean; onEdit: () => void; onRemember: () => void }) {
  const [copied, setCopied] = useState(false)
  const announce = useAnnounce()
  return (
    <div className="msg-user-actions">
      <button
        type="button"
        className="msg__copy"
        data-act="edit"
        onClick={onEdit}
        disabled={!canEdit}
        aria-label="Nachricht bearbeiten"
        title="Bearbeiten: Qwen antwortet ab hier neu"
      >
        <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
      </button>
      <button type="button" className="msg__copy" onClick={onRemember} aria-label="Als Notiz merken" title="Als Notiz merken">
        <Bookmark width={15} height={15} strokeWidth={1.75} aria-hidden />
      </button>
      <button
        type="button"
        className="msg__copy"
        onClick={async () => {
          if (await copyText(m.content)) {
            announce('Nachricht kopiert')
            setCopied(true)
            window.setTimeout(() => setCopied(false), 1600)
          }
        }}
        aria-label="Nachricht kopieren"
        title="Nachricht kopieren"
      >
        {copied ? <Check width={15} height={15} aria-hidden /> : <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />}
      </button>
      {m.edited_at && <span className="msg-user-actions__edited">bearbeitet</span>}
    </div>
  )
}

const IDLE_CARD: HelperState = { target: 'chat', running: false, phase: 'idle', note: null, error: null }

/** The prompt helper, started from the chat: the result waits here until it goes to the Bild mode. */
function HelperCard({ onUse }: { onUse: (prompt: string) => void }) {
  const { chatHelper, cancelPromptHelper, dismissHelperResult } = useStudio()
  const helper = chatHelper ?? IDLE_CARD
  const [copied, setCopied] = useState(false)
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
        ? loadingText(Math.max(0, Math.round((now - (helper.loadingAt ?? now)) / 1000)))
        : helper.note || 'Qwen wird vorbereitet …'
    : null
  const result = helper.result ?? ''
  return (
    <section className={cx('helper-card', helper.running && 'is-running')} aria-label="Bild-Prompt vom Prompt-Helfer">
      <div className="helper-card__head">
        <WandSparkles width={15} height={15} aria-hidden className="helper-card__icon" />
        <span className="helper-card__title">Bild-Prompt</span>
        {helper.idea && <span className="helper-card__idea">aus „{helper.idea}“</span>}
        {!helper.running && (
          <IconButton label="Prompt verwerfen" size="sm" onClick={dismissHelperResult} className="helper-card__close">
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
            Abbrechen
          </button>
        ) : (
          !helper.error &&
          result && (
            <>
              <button type="button" className="btn btn--primary btn--sm" onClick={() => onUse(result)}>
                <ImagePlus width={15} height={15} aria-hidden />
                Im Bild-Modus verwenden
              </button>
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={async () => {
                  if (await copyText(result)) {
                    announce('Prompt kopiert')
                    setCopied(true)
                    window.setTimeout(() => setCopied(false), 1500)
                  }
                }}
              >
                {copied ? <Check width={14} height={14} aria-hidden /> : <Copy width={14} height={14} aria-hidden />}
                {copied ? 'Kopiert' : 'Kopieren'}
              </button>
            </>
          )
        )}
      </div>
    </section>
  )
}

function LostReply({ disabled, hint, onResend }: { disabled: boolean; hint: string; onResend: () => void }) {
  return (
    <div className="msg msg--ai msg--lost">
      <div className="msg__body">
        <h2 className="sr-only">Qwen3.6</h2>
        <div className="msg-lost">
          <span className="msg-lost__text">Keine Antwort erhalten</span>
          <button type="button" className="btn btn--secondary btn--xs" onClick={onResend} disabled={disabled} title={hint}>
            <RotateCw width={13} height={13} aria-hidden />
            Erneut senden
          </button>
        </div>
      </div>
    </div>
  )
}

function ConversationSkeleton() {
  return (
    <div className="conv-skeleton" aria-busy="true" aria-label="Chat wird geladen">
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
  live,
  stream,
  last,
  minHeight,
  onUsePrompt,
  onRegenerate,
  onContinue,
  canRegenerate = true,
  pageDocs,
  onOpenPage,
  sources,
  onOpenSource,
}: {
  m: UiMessage
  /** The open chat (job cards order proposed drafts in it). */
  chatId?: string | null
  live: boolean
  stream: ChatsApi['stream']
  last: boolean
  minHeight?: number
  onUsePrompt: (prompt: string) => void
  /** Only for the last answer: "Neu erzeugen" (in the foot, and in the "Abgebrochen" strip). */
  onRegenerate?: () => void
  /** Only for the last answer when it was cut at the length limit: "Weiter". */
  onContinue?: () => void
  canRegenerate?: boolean
  /** PDFs this answer is about: "(S. 3)" in the text opens that page. */
  pageDocs?: ChatDocument[]
  onOpenPage?: (doc: ChatDocument, page: number, choices?: ChatDocument[]) => void
  /** Passages from your folders the question came with: "[W1]" in the text opens one. */
  sources?: KnowledgePassage[]
  onOpenSource?: (p: KnowledgePassage) => void
}) {
  const [copied, setCopied] = useState(false)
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
  const sourceLabel = useCallback((n: number) => {
    const p = sourcesRef.current?.find((x) => x.n === n)
    return p ? `Fundstelle W${n} zeigen: ${sourceName(p)}` : `Fundstelle W${n} zeigen`
  }, [])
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
  const pageLabel = useCallback((n: number) => {
    const fits = (docsRef.current ?? []).filter((d) => (d.pages_total ?? 0) >= n)
    if (fits.length === 1) return `Seite ${n} in ${fits[0].name} zeigen`
    if (fits.length > 1) return `Seite ${n} zeigen, in ${fits.length} Dokumenten möglich`
    return `Seite ${n} im Dokument zeigen`
  }, [])
  const [showThinking, setShowThinking] = useState(false)
  const phase = live ? stream?.phase : undefined
  const isThinking = phase === 'thinking'
  const startedAt = useRef(Date.now())
  const now = useNow(!!live && (phase === 'waiting' || phase === 'loading'))
  const remotePending = !live && !!m.pending
  const hasThinking = !!m.thinking && m.thinking.trim().length > 0
  // the foot fades in only for an answer that finished while this view was open
  const wasLive = useRef(live)
  if (live) wasLive.current = true

  const statusLine = (() => {
    if (remotePending && !m.content)
      return (
        <div className="msg-status">
          <Spinner size={15} />
          <span>{m.note || 'Qwen antwortet auf dem Mac …'}</span>
        </div>
      )
    if (!live || m.content || stream?.note === TOOL_NOTE) return null
    if (phase === 'waiting') {
      const elapsed = (now - (stream?.waitAt ?? startedAt.current)) / 1000
      const left = stream?.waitSeconds != null ? Math.max(0, stream.waitSeconds - elapsed) : null
      return (
        <div className="msg-status msg-status--wait">
          <Hourglass width={15} height={15} aria-hidden />
          <span>
            {stream?.note || 'Wartet, bis der Bildauftrag fertig ist'}
            {left != null && left > 0 ? <span className="msg-status__left"> · noch ~{approx(left)}</span> : null}
          </span>
        </div>
      )
    }
    if (phase === 'loading') {
      const secs = Math.max(0, Math.round((now - (stream?.waitAt ?? startedAt.current)) / 1000))
      return (
        <div className="msg-status">
          <Spinner size={15} />
          <span>{loadingText(secs, { vision: stream?.note === VISION_NOTE })}</span>
        </div>
      )
    }
    if (phase === 'sending' && stream?.note === KNOWLEDGE_NOTE)
      return (
        <div className="msg-status">
          <Spinner size={15} />
          <span>Sucht in deinen Ordnern …</span>
        </div>
      )
    if (phase === 'sending' || (!isThinking && !hasThinking))
      return (
        <div className="msg-status">
          <span className="typing" aria-hidden>
            <i />
            <i />
            <i />
          </span>
        </div>
      )
    return null
  })()

  const stats = m.stats
  const statParts: string[] = []
  if (stats?.tokens_per_second != null) statParts.push(`${decimal(stats.tokens_per_second)} Token/s`)
  if (stats?.seconds != null) statParts.push(`${decimal(stats.seconds)} s`)
  if (stats?.tokens != null) statParts.push(`${integer(stats.tokens)} Token`)
  const cut = stats?.finish_reason === 'length'
  if (cut && !onContinue) statParts.push('gekürzt')
  const done = !live && !m.pending && (!!m.content || !!m.stopped || !!m.interrupted || cut || !!m.auftraege?.length)

  return (
    <div
      className={cx('msg msg--ai', live && 'is-streaming', last && 'is-last')}
      style={minHeight ? { minHeight } : undefined}
    >
      <div className="msg__body">
        <h2 className="sr-only">Qwen3.6</h2>
        {(hasThinking || isThinking) && (
          <div className="think">
            <button
              type="button"
              className="think__toggle"
              aria-expanded={showThinking}
              onClick={() => setShowThinking((v) => !v)}
            >
              <ChevronRight width={14} height={14} aria-hidden className="think__chev" />
              {isThinking ? (
                <span className="think__live">Denkt nach …</span>
              ) : (
                <span>
                  Gedankengang
                  {m.thinkingSeconds ? <span className="think__secs"> · {m.thinkingSeconds} s</span> : null}
                </span>
              )}
            </button>
            {showThinking && <div className="think__text">{m.thinking}</div>}
          </div>
        )}
        {statusLine}
        {m.content && (
          <Markdown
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
        )}
        {live && stream?.note === TOOL_NOTE && (
          <div className="msg-status">
            <Spinner size={15} />
            <span>Bestellt einen Entwurf …</span>
          </div>
        )}
        {m.auftraege && m.auftraege.length > 0 && (
          <ChatAuftraege auftraege={m.auftraege} chatId={chatId} messageId={m.id} zuViele={m.auftraege_zu_viele} />
        )}
        {remotePending && m.content && (
          <div className="msg-status">
            <Spinner size={15} />
            <span>{m.note || 'Qwen antwortet auf dem Mac …'}</span>
          </div>
        )}
        {m.error && !m.interrupted && <ErrorNote>{m.error}</ErrorNote>}
        {live && <div className="msg__foot is-pending" aria-hidden />}
        {done && m.interrupted && (
          <div className="msg-cut" title={m.error ?? undefined}>
            <span className="msg-cut__label">Abgebrochen</span>
            <span className="msg-cut__why">{m.error ?? 'Die Antwort ist nicht fertig geworden.'}</span>
            {onRegenerate && (
              <button
                type="button"
                className="btn btn--secondary btn--xs"
                onClick={onRegenerate}
                disabled={!canRegenerate}
                title="Ersetzt diese Antwort durch eine neue"
              >
                <RotateCw width={13} height={13} aria-hidden />
                Neu erzeugen
              </button>
            )}
          </div>
        )}
        {done && cut && !m.interrupted && onContinue && (
          <div className="msg-cut msg-cut--length">
            <span className="msg-cut__label">Antwort gekürzt</span>
            <span className="msg-cut__why">
              {m.stats?.continued ? 'Qwen hat die Längengrenze erneut erreicht.' : 'Qwen hat die Längengrenze erreicht.'}
            </span>
            <button
              type="button"
              className="btn btn--secondary btn--xs"
              onClick={onContinue}
              disabled={!canRegenerate}
              title="Qwen schreibt an dieser Stelle weiter"
            >
              <StepForward width={13} height={13} aria-hidden />
              Weiter
            </button>
          </div>
        )}
        {done && (
          <div className={cx('msg__foot', wasLive.current && 'is-fresh')}>
            {(statParts.length > 0 || m.stopped) && (
              <span className="msg__stats" title="Token sind Wortteile, die Qwen erzeugt">
                {statParts.join(' · ')}
                {m.stopped && <span className="msg__stopped">{statParts.length ? ' · ' : ''}gestoppt</span>}
              </span>
            )}
            {m.content && (
              <button
                type="button"
                className="msg__copy"
                onClick={async () => {
                  if (await copyText(m.content)) {
                    announce('Antwort kopiert')
                    setCopied(true)
                    window.setTimeout(() => setCopied(false), 1600)
                  }
                }}
                aria-label="Antwort kopieren"
                title="Antwort kopieren"
              >
                {copied ? <Check width={15} height={15} aria-hidden /> : <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />}
              </button>
            )}
            {onRegenerate && !m.interrupted && (
              <button
                type="button"
                className="msg__copy"
                onClick={onRegenerate}
                disabled={!canRegenerate}
                aria-label="Neu erzeugen"
                title="Neu erzeugen: ersetzt diese Antwort"
              >
                <RotateCw width={15} height={15} strokeWidth={1.75} aria-hidden />
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

/** What choosing a persona changes, shown in the menu ("setzt Denken an · Präzise"). */
function personaHint(p: Persona): string {
  return `setzt Denken ${p.thinking ? 'an' : 'aus'}${p.profile ? ` · ${PROFILE_LABELS[p.profile]}` : ''}`
}
