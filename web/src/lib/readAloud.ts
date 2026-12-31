/** Reads a finished text aloud: with a voice from the Models page, or with one of the computer. One text at a time. */
import { playBlob, speechBlob, speechPieces } from './audioTools'
import { speak } from './conversation'
import { speechText } from './talk'

/** About half a minute of speech: the first piece is soon there, and the next is made while it plays. */
const PIECE = 400

let reading: AbortController | null = null

/** Whatever is read aloud right now stops. */
export function hush() {
  reading?.abort()
  reading = null
  window.speechSynthesis?.cancel()
}

/** Resolves at the end, also when `ctrl` or another text ends it. `onSound`: from now on there is something to hear. */
export async function readAloud(text: string, voice: SpeechSynthesisVoice | string, speed: number, ctrl: AbortController, onSound?: () => void) {
  hush()
  reading = ctrl
  const { signal } = ctrl
  const aloud = speechText(text)
  try {
    if (typeof voice !== 'string') {
      onSound?.()
      return await speak(aloud, voice, signal, speed)
    }
    const pieces = speechPieces(aloud, PIECE)
    const make = (i: number) => {
      const sound = i < pieces.length ? speechBlob(pieces[i], voice, speed, signal) : null
      sound?.catch(() => {}) // counts when it is its turn
      return sound
    }
    let next = make(0)
    for (let i = 1; next; i++) {
      const sound = await next
      next = make(i)
      onSound?.()
      await playBlob(sound, signal)
      if (signal.aborted) return
    }
  } catch (err) {
    if (!signal.aborted) throw err
  } finally {
    if (reading === ctrl) reading = null
  }
}
