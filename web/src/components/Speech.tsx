import { useState, useEffect, useRef } from 'react'
import { Square, Volume2 } from 'lucide-react'
import { getLang, t as translate, useT } from '../i18n'
import { toolBlocked } from '../lib/policy'
import { readAloud } from '../lib/readAloud'
import { installedVoice, useVoicePrefs } from '../lib/voicePrefs'
import { openModelsPage } from '../state/models'
import { errorText, useStatus } from '../state/studio'
import { Spinner, useToast } from './ui'

import type { UiMessage } from '../state/chats'

export function useLocalVoice() {
  const [voice, setVoice] = useState<SpeechSynthesisVoice>()
  const lang = getLang()
  useEffect(() => {
    const synth = window.speechSynthesis
    if (!synth) return
    const refresh = () => setVoice(synth.getVoices().find(v => v.localService && v.lang.startsWith(lang)))
    refresh()
    synth.addEventListener('voiceschanged', refresh)
    return () => synth.removeEventListener('voiceschanged', refresh)
  }, [lang])
  return voice
}

/**
 * What reads aloud: the voice of the spoken conversation, that is one from the Models page, else one of the computer.
 * Without a voice `offer` says so and leads to the Models page; `possible` is false where the policy allows no voice.
 */
export function useReader() {
  const status = useStatus()
  const toast = useToast()
  const system = useLocalVoice()
  const { voice: chosen, speed } = useVoicePrefs()
  const blocked = !!toolBlocked(status, 'audio')
  const voice: SpeechSynthesisVoice | string | undefined = installedVoice(blocked ? [] : status?.voices ?? [], !!system, chosen)?.id ?? system
  const offer = () => toast(translate('work.sound.noVoice'), 'neutral', { label: translate('work.sound.getVoice'), onClick: () => openModelsPage('voice') })
  return { voice, speed, possible: !!voice || !blocked, offer }
}

/** Reads each new answer aloud once it is complete. Shows nothing: the switch stands in the menu for the answers. */
export function AutoRead({ message, live, on: enabled }: { message?: UiMessage; live: boolean; on: boolean }) {
  const { voice, speed } = useReader()
  const toast = useToast()
  const pending = useRef<string | null>(null)
  const mine = useRef<AbortController>(null)
  useEffect(() => {
    if (!enabled || !voice) return
    return () => { mine.current?.abort(); pending.current = null }
  }, [enabled, voice])
  useEffect(() => {
    if (!enabled || !voice) return
    if (live && message?.pending && message.role === 'assistant') {
      if (pending.current !== message.key) mine.current?.abort()
      pending.current = message.key
      return
    }
    const key = pending.current
    pending.current = null
    if (!message || key !== message.key || message.pending || message.stopped ||
        message.interrupted || message.error || !message.content || document.hidden) return
    const ctrl = mine.current = new AbortController()
    readAloud(message.content, voice, speed, ctrl).catch(err => { if (typeof voice === 'string') toast(errorText(err), 'error') })
  }, [enabled, voice, speed, live, message, toast])
  return null
}

/** The button that reads a text of the model aloud. */
export function Speech({ text }: { text: string }) {
  const t = useT()
  const toast = useToast()
  const { voice, speed, possible, offer } = useReader()
  // a voice from the Models page needs a moment before there is something to hear
  const [state, setState] = useState<'idle' | 'wait' | 'play'>('idle')
  // Its own reading ends with it, that of another answer does not
  const mine = useRef<AbortController>(null)
  useEffect(() => () => mine.current?.abort(), [])
  const playing = state !== 'idle'
  const stop = () => {
    mine.current?.abort()
    mine.current = null
    setState('idle')
  }
  // The workspace keeps its results when it closes: nobody could stop the voice from outside
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const dialog = button.current?.closest('dialog')
    if (!playing || !dialog) return
    dialog.addEventListener('close', stop)
    return () => dialog.removeEventListener('close', stop)
  }, [playing])
  if (!possible) return null
  const label = playing ? t('models.library.stop') : t('models.library.speak')
  return <button ref={button} type="button" className="msg__copy" aria-label={label} title={label} aria-busy={state === 'wait' || undefined} onClick={async () => {
    if (playing) return stop()
    if (!voice) return offer()
    const ctrl = mine.current = new AbortController()
    setState('wait')
    try {
      await readAloud(text, voice, speed, ctrl, () => { if (mine.current === ctrl) setState('play') })
    } catch (err) {
      if (typeof voice === 'string') toast(errorText(err), 'error')
    }
    if (mine.current !== ctrl) return
    mine.current = null
    setState('idle')
  }}>{state === 'wait' ? <Spinner size={15} /> : playing ? <Square size={15} /> : <Volume2 size={15} />}</button>
}
