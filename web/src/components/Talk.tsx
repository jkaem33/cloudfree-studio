import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { AudioLines, Brain, Ear as EarIcon, Hand, MicOff, Settings2, Square, Volume2, X, type LucideIcon } from 'lucide-react'
import { errorText, useStudio } from '../state/studio'
import { openModelsPage, useModelList } from '../state/models'
import type { UiMessage } from '../state/chats'
import { canDictate, micErrorText } from '../lib/dictation'
import { featureReason } from '../lib/platform'
import { toolBlocked } from '../lib/policy'
import { shellApp } from '../lib/shellApp'
import { readable, talk, type TalkNote, type TalkPhase, type TalkState } from '../lib/talk'
import { openEar, prepareVoice, writeDown } from '../lib/talkEar'
import { setVoicePrefs, useVoicePrefs } from '../lib/voicePrefs'
import { formatNumber, getLang, t as translate, useT, type MessageKey } from '../i18n'
import { useLocalVoice } from './Speech'
import { cx } from './ui'
import './talk.css'

const SYSTEM = 'system'

/** What a conversation needs and what of it is here. `missing`: why it cannot start, null = ready. */
function useTalkParts() {
  const t = useT()
  const { status, connection } = useStudio()
  const { list } = useModelList(true)
  const system = useLocalVoice()
  const prefs = useVoicePrefs()
  const usable = list?.models.filter((m) => m.verified && m.supported && !m.retired && m.compatibility?.level !== 'incompatible'
    && (!m.license.requires_acceptance || m.license.accepted) && m.state === 'installed') ?? []
  const voices = usable.filter((m) => m.role === 'tts')
  const whisper = !!status?.diktat?.available
  const cpu = whisper ? '' : usable.find((m) => m.role === 'asr')?.id ?? ''
  const native = voices.find((v) => v.name.includes(getLang() === 'de' ? 'Deutsch' : 'English'))
  const chosen = voices.find((v) => v.id === prefs.voice)
  const installed = prefs.voice === SYSTEM && system ? undefined : chosen ?? native ?? (system ? undefined : voices[0])
  const voice: SpeechSynthesisVoice | string | undefined = installed?.id ?? system
  const blocked = toolBlocked(status, 'audio')
  const chat = status?.features?.chat
  const missing: { text: string; models?: boolean; wait?: boolean } | null =
    blocked ? { text: t(blocked) }
    : connection === 'offline' ? { text: t('appMore.talk.offline') }
    : !canDictate() ? { text: t(shellApp() === 'desktop' ? 'appMore.talk.noMicrophoneApp' : 'appMore.talk.noMicrophone') }
    : chat && !chat.available ? { text: featureReason(status?.features, 'chat') ?? t('platform.reason.generic'), models: chat.reason === 'model_missing' }
    : !list && (!whisper || !voice) ? { text: t('appMore.talk.looking'), wait: true }
    : !whisper && !cpu ? { text: t('appMore.talk.noRecognizer'), models: true }
    : !voice ? { text: t('appMore.talk.noVoice'), models: true }
    : null
  return { missing, voices, system, voice, installed, cpu, prefs }
}

const LOOK: Record<TalkPhase, { icon: LucideIcon; name: MessageKey; hint: MessageKey }> = {
  listen: { icon: EarIcon, name: 'appMore.talk.listen', hint: 'appMore.talk.listenHint' },
  understand: { icon: AudioLines, name: 'appMore.talk.understand', hint: 'appMore.talk.understandHint' },
  think: { icon: Brain, name: 'appMore.talk.think', hint: 'appMore.talk.thinkHint' },
  speak: { icon: Volume2, name: 'appMore.talk.speak', hint: 'appMore.talk.speakHint' },
}
const NOTE: Record<TalkNote, MessageKey> = { again: 'appMore.talk.again', echo: 'appMore.talk.echo', mute: 'appMore.talk.mute' }

interface Props {
  /** The last message of this chat: the answer that is being written. */
  message?: UiMessage
  /** An answer is being written in this chat, or the chat is not free for another reason. */
  busy: boolean
  /** Sends a message as if it had been typed. false: not sent, the chat says why. */
  onSend: (text: string) => Promise<boolean>
  onStopAnswer: () => Promise<void> | void
  onClose: () => void
}

/**
 * The conversation takes the place of the message field while it runs. What is said and answered is
 * in the chat above as usual; here stands only who has the word, and how to end it.
 */
export function TalkPanel({ message, busy, onSend, onStopAnswer, onClose }: Props) {
  const t = useT()
  const parts = useTalkParts()
  const { prefs } = parts
  const [state, setState] = useState<TalkState>({ phase: 'listen' })
  /** Runs, or why it does not (any more). */
  const [ended, setEnded] = useState<string | null>(null)
  const [round, setRound] = useState(0)
  const [options, setOptions] = useState(false)
  const [starting, setStarting] = useState(true)
  const titleId = useId()
  const optionsId = useId()
  const panel = useRef<HTMLElement>(null)
  const meter = useRef<HTMLSpanElement>(null)
  /** What the running conversation reads: always the newest. */
  const now = useRef({ message, busy, onSend, onStopAnswer, parts, echo: false })
  useEffect(() => { now.current = { ...now.current, message, busy, onSend, onStopAnswer, parts } })
  const interrupt = useRef<(() => void) | null>(null)
  const close = useRef(onClose)
  useEffect(() => { close.current = onClose })

  const ready = !parts.missing
  useEffect(() => {
    if (!ready) return
    const ctrl = new AbortController()
    const { signal } = ctrl
    let ear: Awaited<ReturnType<typeof openEar>> | undefined
    setEnded(null)
    setStarting(true)
    setState({ phase: 'listen' })
    now.current.echo = false
    window.speechSynthesis?.cancel()
    const hide = () => {
      if (!document.hidden) return
      setEnded(translate('appMore.talk.hidden'))
      ctrl.abort()
    }
    document.addEventListener('visibilitychange', hide)
    void (async () => {
      try {
        ear = await openEar((level) => meter.current?.style.setProperty('--lvl', Math.min(1, level * 7).toFixed(2)))
        // closed while the browser still asked for the microphone
        if (signal.aborted) return
        setStarting(false)
        const free = async () => { while (now.current.busy) { signal.throwIfAborted(); await new Promise((ok) => setTimeout(ok, 60)) } }
        const end = await talk({
          ear,
          write: (sound, s) => writeDown(sound, now.current.parts.cpu, s),
          send: (text) => {
            const before = now.current.message?.key
            let failed: Error | null = null
            let over = false
            now.current.onSend(text).then(
              (ok) => { over = true; if (!ok) failed = Error(translate('appMore.talk.notSent')) },
              (err) => { over = true; failed = Error(errorText(err)) },
            )
            return () => {
              if (failed) throw failed
              const m = now.current.message
              if (m?.role !== 'assistant' || m.key === before) return { text: '', done: over }
              if (m.error) throw Error(m.error)
              return { text: readable(m.content, !m.pending), done: !m.pending }
            }
          },
          stopAnswer: async () => {
            if (now.current.busy) await now.current.onStopAnswer()
            await free()
          },
          voice: (text, s) => prepareVoice(text, now.current.parts.voice!, now.current.parts.prefs.speed, s),
          key: (s) => new Promise((ok, no) => {
            interrupt.current = ok
            s.addEventListener('abort', () => { interrupt.current = null; no(s.reason) }, { once: true })
          }),
          byVoice: () => now.current.parts.prefs.interrupt && !now.current.echo,
          echo: () => { now.current.echo = true },
          notes: { code: translate('appMore.talk.codeAloud'), table: translate('appMore.talk.tableAloud') },
          errorText,
        }, signal, setState)
        if (end) setEnded(translate(`appMore.talk.${end}`))
      } catch (err) {
        if (!signal.aborted) setEnded(err instanceof DOMException ? micErrorText(err) : errorText(err))
      } finally {
        ear?.close()
        setStarting(false)
      }
    })()
    return () => {
      document.removeEventListener('visibilitychange', hide)
      ctrl.abort()
      ear?.close()
    }
  }, [ready, round])

  const active = ready && ended === null
  const talking = active && !starting && (state.phase === 'speak' || state.phase === 'think')
  // The panel has the focus, not "Stop": the space bar then interrupts instead of ending everything
  useEffect(() => { panel.current?.focus({ preventScroll: true }) }, [active])

  const canInterrupt = useRef(false)
  useEffect(() => { canInterrupt.current = talking })
  const onKey = useCallback((e: KeyboardEvent) => {
    if (e.defaultPrevented || e.isComposing || document.querySelector('dialog[open]')) return
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      close.current()
      return
    }
    const at = e.target as HTMLElement
    if (!canInterrupt.current || e.metaKey || e.ctrlKey || e.altKey || at.closest('button, a, input, select, textarea, summary, [contenteditable="true"]')) return
    if (e.key !== ' ' && e.key !== 'Enter' && !/^[\p{L}\p{N}]$/u.test(e.key)) return
    e.preventDefault()
    e.stopPropagation()
    interrupt.current?.()
  }, [])
  useEffect(() => {
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onKey])

  const look = LOOK[state.phase]
  const Icon = active || parts.missing?.wait ? look.icon : MicOff
  const name = parts.missing ? t(parts.missing.wait ? 'appMore.talk.starting' : 'appMore.talk.cannot') : ended !== null ? t('appMore.talk.over') : starting ? t('appMore.talk.starting') : t(look.name)
  const byVoice = prefs.interrupt && !(state.note === 'echo')
  const hint = parts.missing?.text ?? ended ?? (starting ? t('appMore.talk.startingHint') : state.note ? t(NOTE[state.note], { error: state.detail ?? '' })
    : state.phase === 'speak' && !byVoice ? t('appMore.talk.speakHintKey') : t(look.hint))
  return (
    <section ref={panel} className={cx('talk', active && `talk--${state.phase}`)} tabIndex={-1} aria-labelledby={titleId}>
      <h2 id={titleId} className="sr-only">{t('appMore.talk.title')}</h2>
      <div className="talk__now">
        <span ref={meter} className="talk__sign" aria-hidden><Icon width={22} height={22} strokeWidth={1.75} /></span>
        <p className="talk__state" role="status">
          <strong>{name}</strong>
          <span>{hint}</span>
        </p>
      </div>
      {active && state.heard && <p className="talk__heard"><span>{t('appMore.talk.heard')}</span> {state.heard}</p>}
      {options && !parts.missing && <div id={optionsId} className="talk__options">
        {(parts.voices.length > 0) && <label>{t('appMore.talk.voice')}
          <select className="input" value={parts.installed?.id ?? SYSTEM} onChange={(e) => setVoicePrefs({ voice: e.target.value })}>
            {parts.system && <option value={SYSTEM}>{t('appMore.talk.systemVoice')}</option>}
            {parts.voices.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
          </select>
        </label>}
        <label>{t('appMore.talk.speed', { speed: formatNumber(prefs.speed) })}
          <input type="range" min={0.6} max={1.6} step={0.05} value={prefs.speed} onChange={(e) => setVoicePrefs({ speed: Number(e.target.value) })} />
        </label>
        <label className="talk__check">
          <input type="checkbox" checked={prefs.interrupt} onChange={(e) => setVoicePrefs({ interrupt: e.target.checked })} />
          <span>{t('appMore.talk.byVoice')}<small>{t('appMore.talk.byVoiceHint')}</small></span>
        </label>
      </div>}
      <div className="talk__actions">
        {active
          ? <button type="button" className="btn btn--primary btn--lg talk__stop" onClick={onClose}><Square width={14} height={14} fill="currentColor" aria-hidden />{t('appMore.talk.stop')}</button>
          : <>
              {parts.missing ? parts.missing.models && <button type="button" className="btn btn--primary btn--lg" onClick={() => openModelsPage('voice')}>{t('appMore.talk.getModel')}</button> : <button type="button" className="btn btn--primary btn--lg" onClick={() => setRound((n) => n + 1)}>{t('appMore.talk.again2')}</button>}
              <button type="button" className="btn btn--secondary btn--lg" onClick={onClose}><X width={14} height={14} aria-hidden />{t('appMore.talk.close')}</button>
            </>}
        {active && <button type="button" className="btn btn--secondary btn--lg" disabled={!talking} onClick={() => { interrupt.current?.(); panel.current?.focus() }}>
          <Hand width={14} height={14} aria-hidden />{t('appMore.talk.interrupt')}</button>}
        {!parts.missing && <button type="button" className="btn btn--ghost btn--lg" aria-expanded={options} aria-controls={options ? optionsId : undefined} onClick={() => setOptions(!options)}>
          <Settings2 width={14} height={14} aria-hidden />{t('appMore.talk.options')}</button>}
      </div>
    </section>
  )
}
