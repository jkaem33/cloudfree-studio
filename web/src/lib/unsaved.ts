import { useEffect, useId } from 'react'

/**
 * Work that exists only in this page: layers, a timeline, a finished recording. While there is
 * any, the browser asks before the page goes away. The Mac app has no such question of its own
 * and can call `window.studioUnsaved()` before it quits, reloads or changes the mode.
 */
const open = new Set<string>()
const hold = (event: BeforeUnloadEvent) => event.preventDefault()

export function markUnsaved(id: string, unsaved: boolean) {
  if (open.has(id) === unsaved) return
  if (unsaved) open.add(id)
  else open.delete(id)
  if (open.size) window.addEventListener('beforeunload', hold)
  else window.removeEventListener('beforeunload', hold)
}
export const anyUnsaved = () => open.size > 0
if (typeof window !== 'undefined') window.studioUnsaved = anyUnsaved

export function useUnsaved(unsaved: boolean) {
  const id = useId()
  useEffect(() => {
    markUnsaved(id, unsaved)
    return () => markUnsaved(id, false)
  }, [id, unsaved])
}

/** A question in the window in which the person is: a tool can have a window of its own. */
export const ask = (near: Element | null | undefined, text: string) => (near?.ownerDocument.defaultView ?? window).confirm(text)

declare global {
  interface Window {
    studioUnsaved?: () => boolean
  }
}
