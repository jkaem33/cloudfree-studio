/**
 * Studio's keyboard shortcuts in one list. The overview ("?"), the settings (Settings > Keyboard),
 * conflicts, own combinations and every place that shows keys come from here.
 *
 * To add a shortcut:
 * 1. Add one line to SHORTCUTS: a stable id ('chat.find'), where it works (`scope`, also its section
 *    in the overview), the keys and the dictionary key of its text (your own namespace is fine).
 * 2. Where the keys are handled:  if (pressed(e, 'chat.find')) { e.preventDefault(); … }
 *    Never compare `e.key` for it yourself: the person can choose other keys. `pressed` also leaves the
 *    keys of an input field alone. Open dialogs stay your business (`document.querySelector('dialog[open]')`).
 * 3. Where the interface shows the keys: <Keys id="chat.find" />, or as text `useShortcutText()('chat.find')`
 *    ("⌘F", "Ctrl+F"), both in components/ShortcutKeys.tsx. For assistive technology:
 *    aria-keyshortcuts={ariaKeys('chat.find')}.
 *
 * Keys are written 'mod+shift+o': `mod` is ⌘ or Ctrl, then `alt`, then `shift`, then the key: a letter in lower
 * case, a character as it is typed ('?', no `shift`), 'Plus', 'Space', or a name of KeyboardEvent.key
 * ('F1', 'ArrowUp'). Enter, Escape, Tab and Undo are not in the list: they mean the same everywhere.
 *
 * What the person changed is stored under `studio.shortcuts.v1` and goes to the server like the other
 * content of the workspace (persist.ts).
 */
import { t, type MessageKey } from '../i18n'

export type ShortcutScope = 'everywhere' | 'chat' | 'image' | 'viewer' | 'workspace'
export interface Shortcut {
  id: string
  scope: ShortcutScope
  keys: string
  /** Other keys for the same, only while `keys` is not changed. */
  also?: readonly string[]
  text: MessageKey
}

export const SHORTCUTS = [
  { id: 'app.palette', scope: 'everywhere', keys: 'mod+k', text: 'shell.keys.row.palette' },
  { id: 'app.newChat', scope: 'everywhere', keys: 'mod+shift+o', text: 'shell.keys.row.newChat' },
  { id: 'app.chat', scope: 'everywhere', keys: 'mod+1', text: 'shell.keys.row.chatFocus' },
  { id: 'app.image', scope: 'everywhere', keys: 'mod+2', text: 'shell.keys.row.imageFocus' },
  { id: 'app.video', scope: 'everywhere', keys: 'mod+3', text: 'video.keys.focus' },
  { id: 'app.settings', scope: 'everywhere', keys: 'mod+,', text: 'shell.keys.row.settings' },
  { id: 'app.keys', scope: 'everywhere', keys: '?', text: 'shell.keys.row.thisOverview' },
  { id: 'chat.talk', scope: 'chat', keys: 'mod+shift+l', text: 'appMore.keys.row.talk' },
  { id: 'chat.dictate', scope: 'chat', keys: 'mod+shift+e', text: 'appMore.keys.row.dictate' },
  { id: 'chat.find', scope: 'chat', keys: 'mod+f', text: 'chatView.keys.find' },
  { id: 'chat.previousQuestion', scope: 'chat', keys: 'mod+alt+ArrowUp', text: 'chatView.keys.previous' },
  { id: 'chat.nextQuestion', scope: 'chat', keys: 'mod+alt+ArrowDown', text: 'chatView.keys.next' },
  { id: 'chat.outline', scope: 'chat', keys: 'mod+shift+g', text: 'chatView.keys.outline' },
  { id: 'chat.aside', scope: 'chat', keys: 'mod+shift+y', text: 'flow.keys.aside' },
  { id: 'chat.quote', scope: 'chat', keys: 'mod+shift+h', text: 'flow.keys.quote' },
  { id: 'chat.view', scope: 'chat', keys: 'mod+shift+x', text: 'chatView.keys.view' },
  { id: 'image.selectAll', scope: 'image', keys: 'mod+a', text: 'shell.keys.row.selectAll' },
  { id: 'viewer.prompt', scope: 'viewer', keys: 'p', text: 'shell.keys.row.usePrompt' },
  { id: 'viewer.favorite', scope: 'viewer', keys: 'f', text: 'shell.keys.row.favorite' },
  { id: 'viewer.actualSize', scope: 'viewer', keys: 'z', text: 'shell.keys.row.actualSize' },
  { id: 'viewer.zoomIn', scope: 'viewer', keys: 'Plus', also: ['='], text: 'appMore.keys.row.zoomIn' },
  { id: 'viewer.zoomOut', scope: 'viewer', keys: '-', text: 'appMore.keys.row.zoomOut' },
  { id: 'viewer.fit', scope: 'viewer', keys: '0', text: 'appMore.keys.row.fit' },
  { id: 'workspace.guide', scope: 'workspace', keys: 'F1', text: 'look.keys.guide' },
] as const satisfies readonly Shortcut[]

export type ShortcutId = (typeof SHORTCUTS)[number]['id']
const ALL: readonly Shortcut[] = SHORTCUTS

export const SHORTCUTS_KEY = 'studio.shortcuts.v1'
const EVENT = 'studio:shortcuts'
const MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)

/* ---------- what the person changed ---------- */

export interface OwnShortcuts {
  /** Only what differs from the list above; '' means: no keys. */
  keys: Record<string, string>
  /** Shortcuts that are a single character (WCAG 2.1.4); false switches all of them off. */
  plain: boolean
}

export function parseOwn(raw: string | null): OwnShortcuts {
  try {
    const data = JSON.parse(raw ?? '{}') as { keys?: unknown; plain?: unknown } | null
    const keys = Object.entries(data?.keys && typeof data.keys === 'object' ? data.keys : {})
      .filter((e): e is [string, string] => typeof e[1] === 'string' && (e[1] === '' || isCombo(e[1])))
    return { keys: Object.fromEntries(keys), plain: data?.plain !== false }
  } catch {
    return { keys: {}, plain: true }
  }
}

let cache: { raw: string | null; own: OwnShortcuts } = { raw: null, own: { keys: {}, plain: true } }
export function ownShortcuts(): OwnShortcuts {
  let raw: string | null = null
  try {
    raw = localStorage.getItem(SHORTCUTS_KEY)
  } catch {
    /* a blocked store: the list as it is */
  }
  if (raw !== cache.raw) cache = { raw, own: parseOwn(raw) }
  return cache.own
}

export function saveOwn(own: OwnShortcuts) {
  const keys = Object.fromEntries(Object.entries(own.keys).filter(([id, keys]) => keys !== ALL.find((s) => s.id === id)?.keys))
  if (own.plain && !Object.keys(keys).length) localStorage.removeItem(SHORTCUTS_KEY)
  else localStorage.setItem(SHORTCUTS_KEY, JSON.stringify({ keys, ...(own.plain ? {} : { plain: false }) }))
  window.dispatchEvent(new Event(EVENT))
}

/** Own keys for one shortcut; '' takes its keys away, null brings the ones of the list back. */
export function setShortcut(id: ShortcutId, keys: string | null) {
  const own = ownShortcuts()
  const { [id]: _gone, ...rest } = own.keys
  saveOwn({ ...own, keys: keys === null ? rest : { ...rest, [id]: keys } })
}
export function setPlainKeys(plain: boolean) {
  saveOwn({ ...ownShortcuts(), plain })
}
export function resetShortcuts() {
  saveOwn({ keys: {}, plain: true })
}

export function onShortcuts(listener: () => void) {
  const other = (e: StorageEvent) => (e.key === SHORTCUTS_KEY || e.key === null) && listener()
  window.addEventListener(EVENT, listener)
  window.addEventListener('storage', other)
  return () => {
    window.removeEventListener(EVENT, listener)
    window.removeEventListener('storage', other)
  }
}

/* ---------- reading keys ---------- */

type KeyPress = Pick<KeyboardEvent, 'key' | 'code' | 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey'> & { target?: EventTarget | null; isComposing?: boolean }
const MODIFIERS = new Set(['Meta', 'Control', 'Shift', 'Alt', 'AltGraph', 'CapsLock', 'Fn', 'Dead', 'Process', 'Unidentified', 'OS'])
/** Which letter a place on the keyboard types: with Option the key itself says another character. */
const typed = new Map<string, string>()

/** The names of the pressed keys, the best one first; empty while only a modifier is down. */
export function combosOf(e: KeyPress): string[] {
  const { key, code = '' } = e
  if (!key || MODIFIERS.has(key) || (e.metaKey && e.ctrlKey)) return []
  const letter = /^[a-z]$/i.test(key)
  if (letter && !e.altKey && code) typed.set(code, key.toLowerCase())
  const before = (e.metaKey || e.ctrlKey ? 'mod+' : '') + (e.altKey ? 'alt+' : '')
  const digit = before ? /^Digit(\d)$/.exec(code)?.[1] : undefined
  const place = e.altKey && !letter ? /^Key([A-Z])$/.exec(code)?.[1] : undefined
  const name = place
    ? (typed.get(code) ?? place.toLowerCase())
    : key === ' ' ? 'Space' : key === '+' ? 'Plus' : key.length === 1 ? key.toLowerCase() : key
  // A character says already that Shift is held ('?'), a letter or a named key does not
  const shift = e.shiftKey && (name.length > 1 && name !== 'Plus' || /^[a-z]$/.test(name)) ? 'shift+' : ''
  const plain = before + shift + name
  return digit ? [`${before}${e.shiftKey ? 'shift+' : ''}${digit}`, plain] : [plain]
}

const KEY = String.raw`(?:[^\sA-Z+]|Plus|Space|F\d{1,2}|Arrow(?:Up|Down|Left|Right)|Home|End|PageUp|PageDown|Insert|Delete|Backspace|Enter|Escape|Tab|ContextMenu)`
const COMBO = new RegExp(`^(?:mod\\+)?(?:alt\\+)?(?:shift\\+)?${KEY}$`, 'u')
export function isCombo(keys: string): boolean {
  return COMBO.test(keys)
}

/** A single character without ⌘, Ctrl or Alt: such keys can be switched off, because speech input and slips trigger them. */
export function isPlain(keys: string): boolean {
  return !/^(mod|alt)\+/.test(keys) && !/^(shift\+)?(F\d|Arrow|Home|End|Page|Insert|Delete|Backspace)/.test(keys)
}

/** Keys typed into a field belong to the field, not to Studio's shortcuts. */
export function isTypingTarget(target: EventTarget | null | undefined): boolean {
  const el = target as HTMLElement | null
  if (!el || !el.closest) return false
  return !!el.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"], [role="slider"]')
}

function find(id: ShortcutId): Shortcut {
  return ALL.find((s) => s.id === id)!
}
/** The keys of a shortcut as they count now; '' when it has none (removed, or a character while those are off). */
export function shortcut(id: ShortcutId): string {
  const own = ownShortcuts()
  const keys = own.keys[id] ?? find(id).keys
  return keys && isPlain(keys) && !own.plain ? '' : keys
}

export function pressed(e: KeyPress, id: ShortcutId): boolean {
  const keys = shortcut(id)
  if (!keys || e.isComposing) return false
  // Option types characters on a Mac: [ on a German keyboard
  if ((isPlain(keys) || (MAC && keys.startsWith('alt+'))) && isTypingTarget(e.target)) return false
  const now = combosOf(e)
  return now.includes(keys) || (ownShortcuts().keys[id] === undefined && !!find(id).also?.some((k) => now.includes(k)))
}

/* ---------- conflicts ---------- */

/** Two places whose shortcuts can meet. The workspace lies above the app, and its keys rest behind it. */
const meet = (a: ShortcutScope, b: ShortcutScope) => a === b || ((a === 'everywhere' || b === 'everywhere') && a !== 'workspace' && b !== 'workspace')

/** The shortcut that already uses these keys in the same place. */
export function usedBy(id: ShortcutId, keys: string): ShortcutId | null {
  const { scope } = find(id)
  const own = ownShortcuts()
  const hit = ALL.find((s) => s.id !== id && meet(s.scope, scope) &&
    ((own.keys[s.id] ?? s.keys) === keys || (own.keys[s.id] === undefined && s.also?.includes(keys))))
  return (hit?.id as ShortcutId | undefined) ?? null
}

/** The system or the browser takes these before Studio sees them. */
const LOST = /^mod\+(shift\+)?[wtnq]$|^mod\+(shift\+)?(Tab|Space)$|^alt\+(shift\+)?(Tab|F4|Space)$|^mod\+alt\+(Delete|Escape)$/
const LOST_MAC = /^mod\+[hm]$|^mod\+alt\+h$|^mod\+shift\+[345]$/
/** Copying, pasting, undoing … have to keep working in every field. */
const EDITING = /^mod\+[cvxaz]$|^mod\+shift\+z$|^mod\+y$|^mod\+shift\+v$|^(mod\+)?(alt\+)?(shift\+)?(Arrow|Home|End|Page|Backspace|Delete)/
/** These operate Studio itself: they send, close, choose and move. */
const FIXED = /^(mod\+)?(alt\+)?(shift\+)?(Enter|Escape|Tab|Space|ContextMenu)$|^shift\+F10$/
/** Works, but the browser's own meaning is gone then. */
const BROWSER = /^mod\+[lrpsfdgejub]$|^mod\+(Plus|-|0|=)$|^mod\+shift\+[rijbdp]$|^F(3|5|6|7|11|12)$|^mod\+[3-9]$/

export type KeyProblem = 'lost' | 'editing' | 'fixed' | 'browser' | 'altgr'
/** What speaks against a combination; everything but 'browser' and 'altgr' cannot be chosen. */
export function keyProblem(id: ShortcutId, keys: string): KeyProblem | null {
  if (keys === find(id).keys) return null
  if (LOST.test(keys) || (MAC && LOST_MAC.test(keys))) return 'lost'
  if (FIXED.test(keys)) return 'fixed'
  if (EDITING.test(keys)) return 'editing'
  if (!MAC && keys.startsWith('mod+alt+')) return 'altgr'
  return BROWSER.test(keys) ? 'browser' : null
}
export const refused = (problem: KeyProblem | null) => problem !== null && problem !== 'browser' && problem !== 'altgr'

/* ---------- showing keys ---------- */

const SIGNS: Record<string, string> = {
  shift: '⇧', Plus: '+', '-': '−', ArrowUp: '↑', ArrowDown: '↓', ArrowLeft: '←', ArrowRight: '→', Backspace: '⌫', Enter: '↵', Escape: 'esc',
}
/** One text per key, for <Kbd>: ['⌘', '⇧', 'O'] or ['Ctrl', '⇧', 'O']. */
export function keyNames(keys: string): string[] {
  return keys ? keys.split('+').map((k) => {
    if (k === 'mod') return MAC ? '⌘' : t('common.key.ctrl')
    if (k === 'alt') return MAC ? '⌥' : 'Alt'
    if (k === 'Space') return t('shell.keys.word.space')
    return SIGNS[k] ?? (k.length === 1 ? k.toUpperCase() : k)
  }) : []
}
/** "⌘⇧O" on a Mac, "Ctrl+⇧+O" elsewhere; empty without keys. In components: useShortcutText(). */
export function shortcutText(id: ShortcutId): string {
  return keyNames(shortcut(id)).join(MAC ? '' : '+')
}
/** For aria-keyshortcuts; undefined without keys. */
export function ariaKeys(id: ShortcutId): string | undefined {
  const names: Record<string, string> = { mod: MAC ? 'Meta' : 'Control', alt: 'Alt', shift: 'Shift' }
  return shortcut(id).split('+').map((k) => names[k] ?? (k.length === 1 ? k.toUpperCase() : k)).join('+') || undefined
}
