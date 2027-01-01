/**
 * How much of an answer the chat shows ("Answers only", "Normal", "All details"), and the small
 * messages between the parts of the chat surface (palette, sidebar, header, chat).
 */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

export type ViewMode = 'answers' | 'normal' | 'details'
export const VIEW_MODES: readonly ViewMode[] = ['answers', 'normal', 'details']

const KEY = 'studio.chatView.v1'
const CHANGE = 'studio:chat-view'

let mode: ViewMode | null = null
/** The find bar opens closed parts to show hits in them; not saved. */
let revealed = false

export function viewMode(): ViewMode {
  if (mode) return mode
  let stored: string | null = null
  try {
    stored = localStorage.getItem(KEY)
  } catch {
    /* a blocked store: the normal view */
  }
  mode = VIEW_MODES.find((m) => m === stored) ?? 'normal'
  return mode
}

export function setViewMode(next: ViewMode) {
  mode = next
  try {
    if (next === 'normal') localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, next)
  } catch {
    /* it holds until the page is closed */
  }
  window.dispatchEvent(new Event(CHANGE))
}

export function reveal(on: boolean) {
  if (revealed === on) return
  revealed = on
  window.dispatchEvent(new Event(CHANGE))
}

function subscribe(listener: () => void) {
  const other = (e: StorageEvent) => {
    if (e.key !== KEY && e.key !== null) return
    mode = null
    listener()
  }
  window.addEventListener(CHANGE, listener)
  window.addEventListener('storage', other)
  return () => {
    window.removeEventListener(CHANGE, listener)
    window.removeEventListener('storage', other)
  }
}

export function useViewMode(): ViewMode {
  return useSyncExternalStore(subscribe, viewMode)
}

/** What the page shows now: while closed parts are opened for a hit, "Answers only" does not hide them. */
export function useShownView(): ViewMode {
  return useSyncExternalStore(subscribe, () => (revealed && viewMode() === 'answers' ? 'normal' : viewMode()))
}

/**
 * Open state of a part that can be folded (thinking, sources). "All details" opens it, going back
 * folds it again, and in between a click decides, as always.
 */
export function useFolded(): [boolean, React.Dispatch<React.SetStateAction<boolean>>] {
  const wanted = useSyncExternalStore(subscribe, () => revealed || viewMode() === 'details')
  const [open, setOpen] = useState(wanted)
  const before = useRef(wanted)
  useEffect(() => {
    if (before.current === wanted) return
    before.current = wanted
    setOpen(wanted)
  }, [wanted])
  return [open, setOpen]
}

/* ---------- what other parts of Studio can ask the chat for ---------- */

export type ChatAction =
  | { do: 'find' | 'outline' | 'bookmarks' | 'choose-beside' }
  /** The deleted and the archived chats, in the sidebar. */
  | { do: 'deleted' | 'archive' }
  /** The questions about the open chat that the sidebar asks: into a project, delete. */
  | { do: 'project' | 'delete' }
  /** What the chat model works with: its personas, the notes, the skills. */
  | { do: 'settings'; tab: 'personas' | 'notizen' | 'skills' }
  /** Show this chat beside the open one. */
  | { do: 'beside'; id: string }

const ACTION = 'studio:chat-action'

export function chatAction(action: ChatAction) {
  window.dispatchEvent(new CustomEvent<ChatAction>(ACTION, { detail: action }))
}

export function useChatAction(handle: (action: ChatAction) => void) {
  const ref = useRef(handle)
  ref.current = handle
  useEffect(() => {
    const on = (e: Event) => ref.current((e as CustomEvent<ChatAction>).detail)
    window.addEventListener(ACTION, on)
    return () => window.removeEventListener(ACTION, on)
  }, [])
}

/** Screen motion the person wants less of. */
export const calm = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches
