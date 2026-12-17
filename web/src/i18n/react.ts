import { useCallback, useSyncExternalStore } from 'react'
import { getLang, subscribeLang, t } from './core'
import type { MessageKey } from './dictionaries'
import type { Lang, Vars } from './types'

/** The active UI language; the component re-renders when it changes (also through memo). */
export function useLang(): Lang {
  return useSyncExternalStore(subscribeLang, getLang, getLang)
}

/**
 * The translate function for a component: `const t = useT()` then `t('common.action.save')`.
 * Using it subscribes the component to language changes, so texts built with t() or with
 * the formatters in src/lib/format.ts update when the language is switched.
 */
export function useT(): (key: MessageKey, vars?: Vars) => string {
  const lang = useLang()
  // a new function per language, so memoised children and effects see the change
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useCallback((key: MessageKey, vars?: Vars) => t(key, vars), [lang])
}
