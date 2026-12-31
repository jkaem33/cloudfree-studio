/**
 * What a person chose for speaking and listening: send right after dictating, and the voice, its
 * speed and the interrupting by voice of a spoken conversation. In the browser's store and, through
 * persist.ts, in Studio's data. An unknown or broken value counts as not set.
 */
import { useSyncExternalStore } from 'react'
import { getLang } from '../i18n'
import { SEND_WORDS, wordCount } from './longRecording'

export const VOICE_KEY = 'studio.voice.v1'
const EVENT = 'studio:voice'

export interface VoicePrefs {
  /** Send a dictation by itself (from three words on). */
  send: boolean
  /** Id of an installed voice, 'system' for the voice of the computer, '' = Studio chooses. */
  voice: string
  speed: number
  /** Speaking interrupts the reading. */
  interrupt: boolean
}
export const VOICE_DEFAULTS: VoicePrefs = { send: false, voice: '', speed: 1, interrupt: true }

export function parseVoice(raw: string | null): VoicePrefs {
  try {
    const data = JSON.parse(raw ?? '') as Partial<VoicePrefs> | null
    if (!data || typeof data !== 'object') return VOICE_DEFAULTS
    const speed = Number(data.speed)
    return {
      send: data.send === true,
      voice: typeof data.voice === 'string' ? data.voice.slice(0, 100) : '',
      speed: speed >= 0.6 && speed <= 1.6 ? speed : 1,
      interrupt: data.interrupt !== false,
    }
  } catch {
    return VOICE_DEFAULTS
  }
}

let seen: string | null | undefined
let value = VOICE_DEFAULTS
export function voicePrefs(): VoicePrefs {
  let raw: string | null = null
  try { raw = localStorage.getItem(VOICE_KEY) } catch { /* this browser blocks its store */ }
  if (raw !== seen) {
    seen = raw
    value = parseVoice(raw)
  }
  return value
}

export function setVoicePrefs(change: Partial<VoicePrefs>) {
  try { localStorage.setItem(VOICE_KEY, JSON.stringify({ ...voicePrefs(), ...change })) } catch { return }
  window.dispatchEvent(new Event(EVENT))
}

function subscribe(listener: () => void) {
  const other = (e: StorageEvent) => (e.key === VOICE_KEY || e.key === null) && listener()
  window.addEventListener(EVENT, listener)
  window.addEventListener('storage', other)
  return () => {
    window.removeEventListener(EVENT, listener)
    window.removeEventListener('storage', other)
  }
}

export const useVoicePrefs = () => useSyncExternalStore(subscribe, voicePrefs)

export const SYSTEM_VOICE = 'system'

/**
 * Which of the installed voices speaks: the chosen one, else one for the language of the interface.
 * undefined: the voice of the computer (`system`: there is one), or none at all.
 */
export function installedVoice<V extends { id: string; name: string }>(voices: V[], system: boolean, chosen: string): V | undefined {
  if (chosen === SYSTEM_VOICE && system) return undefined
  return voices.find((v) => v.id === chosen)
    ?? voices.find((v) => v.name.includes(getLang() === 'de' ? 'Deutsch' : 'English'))
    ?? (system ? undefined : voices[0])
}

/** "Send right after dictating": is it on, and are these enough words for it? */
export const sendsDictation = (text: string) => voicePrefs().send && wordCount(text) >= SEND_WORDS
