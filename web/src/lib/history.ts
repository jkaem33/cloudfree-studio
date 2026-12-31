import { createContext, useCallback, useContext, useEffect, useEffectEvent, useRef, useState, type RefObject } from 'react'

type Steps<T> = { past: T[]; now: T; future: T[] }
const last50 = (past: unknown[]) => past.slice(-50)

/**
 * Undo and redo for an editor. One action is one step: changes with the same `gesture` name
 * (a slider while it is dragged, a name while it is typed) stay together until `settle()` or until
 * something else changes. Spread `events` on the editor's outer element, it settles there.
 */
export function useHistory<T>(first: T | (() => T), trim: (past: T[]) => T[] = last50 as (past: T[]) => T[]) {
  const [steps, set] = useState<Steps<T>>(() => ({ past: [], now: typeof first === 'function' ? (first as () => T)() : first, future: [] }))
  const running = useRef<string>(undefined)
  const settle = useCallback(() => { running.current = undefined }, [])

  const change = useCallback((next: (now: T) => T, gesture?: string) => {
    const goesOn = gesture !== undefined && running.current === gesture
    running.current = gesture
    set(old => {
      const now = next(old.now)
      if (now === old.now) return old
      return goesOn ? { ...old, now } : { past: trim([...old.past, old.now]), now, future: [] }
    })
  }, [trim])
  /** Not a step: the selection, or a new beginning with `fresh`. */
  const replace = useCallback((next: (now: T) => T, fresh = false) => {
    running.current = undefined
    set(old => fresh ? { past: [], now: next(old.now), future: [] } : { ...old, now: next(old.now) })
  }, [])
  const undo = useCallback(() => {
    running.current = undefined
    set(({ past, now, future }) => past.length ? { past: past.slice(0, -1), now: past.at(-1)!, future: [...future, now] } : { past, now, future })
  }, [])
  const redo = useCallback(() => {
    running.current = undefined
    set(({ past, now, future }) => future.length ? { past: [...past, now], now: future.at(-1)!, future: future.slice(0, -1) } : { past, now, future })
  }, [])
  return { ...steps, change, replace, undo, redo, settle, events: { onPointerDownCapture: settle, onBlurCapture: settle } }
}

/** Fields with an undo of their own; sliders, boxes and colours have none. */
export function isTextField(target: EventTarget | null) {
  const element = target as HTMLInputElement | null
  if (!element?.matches) return false
  return element.matches('textarea, [contenteditable]:not([contenteditable=false])') ||
    element.matches('input') && !['range', 'checkbox', 'radio', 'color', 'file', 'button', 'submit', 'reset', 'image'].includes(element.type)
}

/**
 * Backspace outside a text field is "back" in WebKit: it leaves the page and closes what is open.
 * Nothing in Studio wants that.
 */
export function keepPage(event: { key: string; target: EventTarget | null; preventDefault: () => void }) {
  if ((event.key === 'Backspace' || event.key === 'Delete') && !isTextField(event.target)) event.preventDefault()
}

/** The same for the whole page, after every other listener: a selection that listens for these keys gets them unused. */
export function guardPage() {
  window.addEventListener('keydown', () => {
    // to the end of the line again, behind whoever began to listen in the meantime
    window.removeEventListener('keydown', keepPage)
    window.addEventListener('keydown', keepPage)
  }, true)
}

/** Cmd+Z and Shift+Cmd+Z (Ctrl on a PC) of an editor. True when the key was used. */
export function undoKeys(event: Pick<KeyboardEvent, 'key' | 'metaKey' | 'ctrlKey' | 'shiftKey' | 'altKey' | 'target' | 'preventDefault'>, undo: () => void, redo: () => void) {
  const key = event.key.toLowerCase()
  if (!(event.metaKey || event.ctrlKey) || event.altKey || isTextField(event.target) || key !== 'z' && !(key === 'y' && event.ctrlKey)) return false
  event.preventDefault()
  if (event.shiftKey || key === 'y') redo()
  else undo()
  return true
}

/** The page of the window a tool was moved to; null in Studio's own window. */
export const EditorDocument = createContext<Document | null>(null)

/**
 * The same keys while the focus is nowhere: a removed button and, in WebKit, every clicked button
 * leave it on the page or the window. Counts only while this editor is the one that is visible.
 */
export function useUndoAnywhere(editor: RefObject<HTMLElement | null>, enabled: boolean, undo: () => void, redo: () => void) {
  const moved = useContext(EditorDocument)
  const press = useEffectEvent((event: KeyboardEvent) => {
    const page = moved ?? document
    const target = event.target as HTMLElement
    const nowhere = target === page.body || target.matches?.('dialog')
    const above = Array.from(page.querySelectorAll('dialog[open]')).at(-1)
    if (!nowhere || event.defaultPrevented || !editor.current?.getClientRects().length || above && !above.contains(editor.current)) return
    undoKeys(event, undo, redo)
  })
  useEffect(() => {
    if (!enabled) return
    // Before the windows, which keep their keys to themselves
    const page = moved ?? document
    page.addEventListener('keydown', press, true)
    return () => page.removeEventListener('keydown', press, true)
  }, [enabled, moved])
}
