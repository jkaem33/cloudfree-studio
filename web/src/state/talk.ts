/** Which chat is being talked in, and the ways to start it: button, menu, shortcut, command palette. */
import { useCallback, useEffect, useRef, useState } from 'react'
import { pressed } from '../lib/shortcuts'

const TALK_EVENT = 'studio:talk'
/** From outside the chat (command palette, tour). The chat has to be on screen. */
export const openTalk = () => window.dispatchEvent(new Event(TALK_EVENT))

/**
 * `here`: name of the chat on screen (its draft). Leaving the chat or the page ends the conversation;
 * a new chat gets its real name with the first message, then `follow` takes the conversation along.
 */
export function useTalk(here: string, visible: boolean, onEnd: () => void) {
  const [at, setAt] = useState<string | null>(null)
  const talking = visible && at === here
  const start = useCallback(() => setAt(here), [here])
  const end = useCallback(() => {
    setAt(null)
    onEnd()
  }, [onEnd])
  const follow = useCallback((name: string) => setAt((now) => (now === null ? null : name)), [])
  // left: coming back must not open the microphone again
  if (at !== null && !talking) setAt(null)

  const latest = useRef({ visible, talking, start, end })
  useEffect(() => { latest.current = { visible, talking, start, end } })
  useEffect(() => {
    const begin = () => { if (latest.current.visible) latest.current.start() }
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || !latest.current.visible || !pressed(e, 'chat.talk') || document.querySelector('dialog[open]')) return
      e.preventDefault()
      if (latest.current.talking) latest.current.end()
      else begin()
    }
    window.addEventListener(TALK_EVENT, begin)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener(TALK_EVENT, begin)
      window.removeEventListener('keydown', onKey)
    }
  }, [])
  return { talking, start, end, follow }
}
