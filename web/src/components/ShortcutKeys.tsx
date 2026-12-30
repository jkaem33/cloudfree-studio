import { useMemo, useSyncExternalStore } from 'react'
import { keyNames, onShortcuts, ownShortcuts, shortcut, shortcutText, type ShortcutId } from '../lib/shortcuts'
import { useT, type MessageKey, type Vars } from '../i18n'
import { Kbd } from './ui'

/** What the person changed; the component renders again after every change. */
export function useOwnShortcuts() {
  return useSyncExternalStore(onShortcuts, ownShortcuts)
}

/** `shortcutText` for components: follows changed keys and the language. '' without keys. */
export function useShortcutText(): (id: ShortcutId) => string {
  const own = useOwnShortcuts()
  const t = useT()
  // a new function after a change: what depends on it renders again
  return useMemo(() => (id: ShortcutId) => (void own, void t, shortcutText(id)), [own, t])
}

/** The keys of a shortcut as <Kbd>, always the ones that count now. Nothing when it has none. */
export function Keys({ id, combo }: { id?: ShortcutId; combo?: string }) {
  useOwnShortcuts()
  useT()
  return keyNames(combo ?? (id ? shortcut(id) : '')).map((name, i) => <Kbd key={i}>{name}</Kbd>)
}

/** A text with "({keys})" at its end, such as 'shell.sidebar.settings'; without keys the brackets go too. */
export function useNameWithKeys(): (key: MessageKey, id: ShortcutId, vars?: Vars) => string {
  const text = useShortcutText()
  const t = useT()
  return (key, id, vars) => t(key, { ...vars, keys: text(id) }).replace(/\s*\(\)$/, '')
}
