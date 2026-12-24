import { useState, useEffect, useRef } from 'react'
import { Square, Volume2 } from 'lucide-react'
import { getLang, useT } from '../i18n'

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

export function AutoRead({ message, live }: { message?: UiMessage; live: boolean }) {
  const voice = useLocalVoice()
  const t = useT()
  const [enabled, setEnabled] = useState(false)
  const pending = useRef<string | null>(null)
  useEffect(() => {
    if (!enabled || !voice) return
    return () => { window.speechSynthesis.cancel(); pending.current = null }
  }, [enabled, voice])
  useEffect(() => {
    if (!enabled || !voice) return
    if (live && message?.pending && message.role === 'assistant') {
      if (pending.current !== message.key) window.speechSynthesis.cancel()
      pending.current = message.key
      return
    }
    const key = pending.current
    pending.current = null
    if (!message || key !== message.key || message.pending || message.stopped ||
        message.interrupted || message.error || !message.content || document.hidden) return
    const utterance = new SpeechSynthesisUtterance(message.content)
    utterance.voice = voice
    utterance.lang = voice.lang
    window.speechSynthesis.speak(utterance)
  }, [enabled, voice, live, message])
  if (!voice) return null
  return <button type="button" className={'chip chip--icon' + (enabled ? ' is-on' : '')}
    aria-label={t('models.library.autoRead')} title={t('models.library.autoRead')}
    aria-pressed={enabled} onClick={() => setEnabled(!enabled)}><Volume2 size={15} /></button>
}

export function Speech({ text }: { text: string }) {
  const t = useT()
  const [playing, setPlaying] = useState(false)
  const voice = useLocalVoice()
  // Its own reading ends with it, that of another answer does not
  const mine = useRef<SpeechSynthesisUtterance>(null)
  useEffect(() => () => { if (mine.current) window.speechSynthesis.cancel() }, [])
  // The workspace keeps its results when it closes: nobody could stop the voice from outside
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const dialog = button.current?.closest('dialog')
    if (!playing || !dialog) return
    const hush = () => {
      if (mine.current) window.speechSynthesis.cancel()
      mine.current = null
      setPlaying(false)
    }
    dialog.addEventListener('close', hush)
    return () => dialog.removeEventListener('close', hush)
  }, [playing])
  if (!voice) return null
  const label = playing ? t('models.library.stop') : t('models.library.speak')
  return <button ref={button} type="button" className="msg__copy" aria-label={label} title={label} onClick={() => {
    window.speechSynthesis.cancel()
    mine.current = null
    setPlaying(!playing)
    if (playing) return
    const utterance = new SpeechSynthesisUtterance(text)
    utterance.voice = voice
    utterance.lang = voice.lang
    utterance.onend = utterance.onerror = () => {
      // A cancelled reading reports its end late, when the next one may already run
      if (mine.current !== utterance) return
      mine.current = null
      setPlaying(false)
    }
    mine.current = utterance
    window.speechSynthesis.speak(utterance)
  }}>{playing ? <Square size={15} /> : <Volume2 size={15} />}</button>
}
