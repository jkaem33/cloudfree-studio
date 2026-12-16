import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, Brain, Check, ChevronRight, Copy, Hourglass, ImagePlus, Menu, RotateCw, Sparkles, Square, SquarePen, WandSparkles, X } from 'lucide-react'
import { BusyError, type ChatsApi, type UiMessage } from '../state/chats'
import { errorText, useStudio, type HelperState } from '../state/studio'
import { approx, decimal, integer, loadingText } from '../lib/format'
import { Markdown } from './Markdown'
import { ModelPill } from './ModelPill'
import { COARSE_QUERY, ErrorNote, IconButton, MOD, PHONE_QUERY, Spinner, copyText, cx, useMediaQuery, useNow } from './ui'

/** Stable empty list, so effects that depend on the messages do not re-run every render. */
const NO_MESSAGES: UiMessage[] = []

const SUGGESTIONS = [
  { label: 'Bild-Prompt: Porträt bei Kerzenlicht', text: 'Schreib mir einen Bild-Prompt für ein ruhiges Porträt bei Kerzenlicht.' },
  { label: 'Wie baut ein Diffusionsmodell ein Bild?', text: 'Erklär mir in drei Sätzen, wie ein Diffusionsmodell ein Bild aufbaut.' },
  { label: 'Absage an den Vermieter', text: 'Hilf mir, eine höfliche Absage an einen Vermieter zu formulieren.' },
]

const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

interface Props {
  chats: ChatsApi
  active: boolean
  onOpenDrawer: () => void
  showMenuButton: boolean
  /** "Im Bild-Modus verwenden": put the helper's prompt into the image composer and switch. */
  onUsePrompt: (prompt: string) => void
  /** Shell's new chat: pushes /chat (keeps the old chat in history) and focuses the composer. */
  onNewChat: () => void
  composerFocus: number
}

export function ChatView({ chats, active: visible, onOpenDrawer, showMenuButton, onUsePrompt, onNewChat, composerFocus }: Props) {
  const { connection, runPromptHelper, helper, chatHelper } = useStudio()
  const compact = useMediaQuery(PHONE_QUERY)
  const coarse = useMediaQuery(COARSE_QUERY)
  const { active, activeId, activeSummary, stream } = chats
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

  const streamingHere = !!stream && (stream.chatId === activeId || (!activeId && stream.chatId === ''))
  const streamingElsewhere = !!stream && !streamingHere
  const offline = connection === 'offline'
  // the Mac is still writing an answer here that this device does not stream (e.g. after a drop)
  const remoteHere = !!active?.remote && !streamingHere

  const title = activeSummary?.title || (activeId ? 'Chat' : 'Neuer Chat')
  const messages = active?.messages ?? NO_MESSAGES
  const empty = (!activeId || (!!active?.loaded && messages.length === 0)) && !streamingHere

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
    const px = Math.max(0, el.clientHeight - userEl.offsetHeight - 28 - 16 - 24)
    setTail({ key: answer.key, px })
    requestAnimationFrame(() => {
      el.scrollTo({ top: Math.max(0, userEl.offsetTop - 16), behavior: reduceMotion() ? 'auto' : 'smooth' })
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

  const submit = async () => {
    const t = text.trim()
    if (!t || stream || offline || remoteHere) return
    setSendError(null)
    setSendNote(null)
    setText('')
    pinNext.current = true
    try {
      await chats.send(t)
    } catch (err) {
      setText(t)
      if (err instanceof BusyError) setSendNote(err.message)
      else setSendError(errorText(err))
    }
  }

  // a stored question without an answer (server lost it): ask the same question again
  const resend = async (content: string) => {
    if (stream || offline || remoteHere) return
    setSendError(null)
    setSendNote(null)
    pinNext.current = true
    try {
      await chats.send(content)
    } catch (err) {
      if (err instanceof BusyError) setSendNote(err.message)
      else setSendError(errorText(err))
    }
  }
  const canResend = !stream && !offline && !remoteHere && !active?.remote

  // an answer that broke off (server ended mid-answer): answer the same question again
  const regenerate = async () => {
    if (!canResend) return
    setSendError(null)
    setSendNote(null)
    pinNext.current = true
    try {
      await chats.send('', { regenerate: true })
    } catch (err) {
      if (err instanceof BusyError) setSendNote(err.message)
      else setSendError(errorText(err))
    }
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

  const canSend = !!text.trim() && !stream && !offline && !remoteHere
  const lastAssistantKey = [...messages].reverse().find((m) => m.role === 'assistant')?.key

  return (
    <main className={cx('pane chat', empty && 'chat--empty')} aria-label="Chat" hidden={!visible || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton label="Seitenleiste öffnen" onClick={onOpenDrawer} className="pane-head__menu">
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title">{title}</h1>
        <ModelPill stream={stream} compact={compact} />
        {compact && (
          <IconButton label={`Neuer Chat (${MOD}K)`} onClick={onNewChat}>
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
          {messages.map((m, i) => {
            if (m.role !== 'user')
              return (
                <AssistantMessage
                  key={m.key}
                  m={m}
                  live={streamingHere && !!m.pending}
                  stream={stream}
                  last={m.key === lastAssistantKey}
                  minHeight={tail?.key === m.key ? tail.px : undefined}
                  onUsePrompt={onUsePrompt}
                  onRegenerate={m.interrupted && !messages[i + 1] ? regenerate : undefined}
                  canRegenerate={canResend}
                />
              )
            const next = messages[i + 1]
            const isLast = !next
            // no answer follows this question and none is on its way: the turn was lost
            const lost = next ? next.role === 'user' : !streamingHere && !remoteHere && !active?.remote
            return (
              <div key={m.key} className="msg-turn">
                <div className="msg msg--user" data-turn={m.key}>
                  <div className="msg__bubble">{m.content}</div>
                </div>
                {lost && (
                  <LostReply
                    disabled={!canResend}
                    hint={isLast ? 'Stellt die Frage noch einmal' : 'Stellt die Frage am Ende des Chats noch einmal'}
                    onResend={() => resend(m.content)}
                  />
                )}
              </div>
            )
          })}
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
        {sendError && (
          <div className="composer-error">
            <ErrorNote>{sendError}</ErrorNote>
          </div>
        )}
        {sendNote && (
          <p className="composer-info" role="status">
            <Hourglass width={14} height={14} aria-hidden />
            {sendNote}
          </p>
        )}
        <form
          className={cx('composer', offline && 'is-disabled')}
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <label htmlFor="composer-input" className="sr-only">
            Nachricht an Qwen3.6
          </label>
          <textarea
            id="composer-input"
            ref={inputRef}
            className="composer__input"
            rows={1}
            value={text}
            placeholder={offline ? 'Server nicht erreichbar' : 'Nachricht an Qwen3.6 …'}
            onChange={(e) => setText(e.target.value)}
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
          <div className="composer__bar">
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
            <button
              type="button"
              className="chip"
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
            {streamingElsewhere && <span className="composer__note">Qwen antwortet in einem anderen Chat</span>}
            {remoteHere && !streamingElsewhere && <span className="composer__note composer__note--keep">Qwen antwortet noch</span>}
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
          <div className="suggest-row" aria-label="Vorschläge">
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
    </main>
  )
}

const IDLE_CARD: HelperState = { target: 'chat', running: false, phase: 'idle', note: null, error: null }

/** The prompt helper, started from the chat: the result waits here until it goes to the Bild mode. */
function HelperCard({ onUse }: { onUse: (prompt: string) => void }) {
  const { chatHelper, cancelPromptHelper, dismissHelperResult } = useStudio()
  const helper = chatHelper ?? IDLE_CARD
  const [copied, setCopied] = useState(false)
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
        <div className={cx('helper-card__text', helper.running && 'is-streaming')} ref={textRef} aria-live="off">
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
        <div className="msg-lost">
          <span className="msg-lost__text">
            <span className="sr-only">Qwen3.6: </span>Keine Antwort erhalten
          </span>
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
  live,
  stream,
  last,
  minHeight,
  onUsePrompt,
  onRegenerate,
  canRegenerate = true,
}: {
  m: UiMessage
  live: boolean
  stream: ChatsApi['stream']
  last: boolean
  minHeight?: number
  onUsePrompt: (prompt: string) => void
  /** Only for the last answer when it broke off ("Abgebrochen"). */
  onRegenerate?: () => void
  canRegenerate?: boolean
}) {
  const [copied, setCopied] = useState(false)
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
    if (!live || m.content) return null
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
          <span>{loadingText(secs)}</span>
        </div>
      )
    }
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
  if (stats?.tokens_per_second != null) statParts.push(`${decimal(stats.tokens_per_second)} Tok/s`)
  if (stats?.seconds != null) statParts.push(`${decimal(stats.seconds)} s`)
  if (stats?.tokens != null) statParts.push(`${integer(stats.tokens)} ${stats.tokens === 1 ? 'Token' : 'Tokens'}`)
  const done = !live && !m.pending && (!!m.content || !!m.stopped || !!m.interrupted)

  return (
    <div
      className={cx('msg msg--ai', live && 'is-streaming', last && 'is-last')}
      style={minHeight ? { minHeight } : undefined}
    >
      <div className="msg__body">
        <span className="sr-only">Qwen3.6:</span>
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
        {m.content && <Markdown text={m.content} onUsePrompt={onUsePrompt} streaming={!!m.pending} />}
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
        {done && (
          <div className={cx('msg__foot', wasLive.current && 'is-fresh')}>
            {(statParts.length > 0 || m.stopped) && (
              <span className="msg__stats">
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
                    setCopied(true)
                    window.setTimeout(() => setCopied(false), 1600)
                  }
                }}
                aria-label={copied ? 'Kopiert' : 'Antwort kopieren'}
                title="Antwort kopieren"
              >
                {copied ? <Check width={15} height={15} aria-hidden /> : <Copy width={15} height={15} strokeWidth={1.75} aria-hidden />}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
