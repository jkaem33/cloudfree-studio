/**
 * The i18n core: the active language, translation and Intl formatting. No dependencies, no
 * network, no React (see ./react.ts for the hooks). Works without a DOM (unit tests, node).
 *
 * The active language lives here at module level, so plain functions (src/lib/format.ts,
 * the API client) translate at call time without a hook. Components re-render on a change
 * through useT() / useLang().
 */
import { DICTIONARIES, type MessageKey, type Messages } from './dictionaries'
import { DEFAULT_LANG, LANGS, type Lang, type Leaf, type Plural, type Tree, type Vars } from './types'

/** localStorage key of the chosen UI language ('en' | 'de'). */
export const LANG_STORAGE_KEY = 'studio.lang'
/** Window event fired after the language changed (detail: the new Lang). */
export const LANG_EVENT = 'studio:lang'
/** Request header that tells the server the UI language (see src/api/client.ts). */
export const LANG_HEADER = 'X-Cloudfree-Lang'

/** BCP 47 locale for Intl per UI language. Change here to switch e.g. to en-GB. */
export const LOCALES: Record<Lang, string> = { en: 'en-US', de: 'de-DE' }

export function isLang(v: unknown): v is Lang {
  return typeof v === 'string' && (LANGS as readonly string[]).includes(v)
}

function readStored(): Lang | null {
  try {
    // window first: Node's own localStorage global warns when touched without a backing file
    const v = typeof window !== 'undefined' ? window.localStorage.getItem(LANG_STORAGE_KEY) : null
    return isLang(v) ? v : null
  } catch {
    return null
  }
}

/**
 * Before anybody chose: the language of this Studio, which the server writes into the page. A new Studio took the one
 * of the computer (`data-lang-auto`); then a German browser counts too.
 */
export function firstLang(server?: Lang): Lang {
  if (typeof document === 'undefined') return DEFAULT_LANG
  const { lang, dataset } = document.documentElement
  const known = server ?? (isLang(lang) ? lang : DEFAULT_LANG)
  return (server || 'langAuto' in dataset) && /^de\b/i.test(navigator.language) ? 'de' : known
}

let current: Lang = readStored() ?? firstLang()
const listeners = new Set<() => void>()

function applyDocumentLang(lang: Lang) {
  if (typeof document !== 'undefined') document.documentElement.lang = lang
}
applyDocumentLang(current)

// another tab switched the language: follow it
if (typeof window !== 'undefined') {
  window.addEventListener('storage', (e) => {
    if (e.key === LANG_STORAGE_KEY && isLang(e.newValue) && e.newValue !== current) setLang(e.newValue, { persist: false })
  })
}

/** The active UI language. */
export function getLang(): Lang {
  return current
}

/** Intl locale of the active language ("en-US", "de-DE"). */
export function getLocale(lang: Lang = current): string {
  return LOCALES[lang]
}

/** Did the person pick a language in this browser? */
export function hasStoredLang(): boolean {
  return readStored() != null
}

/**
 * Switch the UI language: stores it in this browser, sets <html lang>, re-renders every
 * component that uses useT()/useLang(). Saving it on the server is the caller's job.
 */
export function setLang(lang: Lang, opts: { persist?: boolean } = {}): void {
  if (!isLang(lang)) return
  if (opts.persist !== false) {
    try {
      if (typeof window !== 'undefined') window.localStorage.setItem(LANG_STORAGE_KEY, lang)
    } catch {
      /* private mode or no DOM: holds until reload */
    }
  }
  if (lang === current) return
  current = lang
  applyDocumentLang(lang)
  for (const fn of [...listeners]) fn()
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(LANG_EVENT, { detail: lang }))
}

/**
 * The server reported a saved language (settings.language). It applies only when this
 * browser has no own choice yet, so a fresh browser follows the Studio-wide setting.
 */
export function adoptServerLang(lang: unknown): void {
  if (isLang(lang) && !hasStoredLang() && lang !== current) setLang(lang, { persist: false })
}

/** For useSyncExternalStore: called after every language change. */
export function subscribeLang(fn: () => void): () => void {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

/* ---------- lookup ---------- */

function isPlural(v: unknown): v is Plural {
  return typeof v === 'object' && v !== null && typeof (v as Plural).other === 'string'
}

function lookup(dict: Messages | Tree, key: string): Leaf | undefined {
  let node: unknown = dict
  for (const part of key.split('.')) {
    if (typeof node !== 'object' || node === null) return undefined
    node = (node as Record<string, unknown>)[part]
  }
  return typeof node === 'string' || isPlural(node) ? node : undefined
}

const warned = new Set<string>()
function warnMissing(lang: Lang, key: string) {
  const id = `${lang}:${key}`
  if (warned.has(id)) return
  warned.add(id)
  if (typeof console !== 'undefined') console.warn(`[i18n] missing "${key}" in "${lang}"`)
}

/** Pick the plural form for `count` (Intl.PluralRules of the language; `zero` wins for 0). */
export function plural(count: number, forms: Plural, lang: Lang = current): string {
  if (count === 0 && forms.zero != null) return forms.zero
  const cat = pluralRules(lang).select(count) as keyof Plural
  return forms[cat] ?? forms.other
}

/** Replace `{name}` placeholders; numbers are formatted for the language. Unknown ones stay. */
export function interpolate(text: string, vars: Vars | undefined, lang: Lang = current): string {
  if (!vars) return text
  return text.replace(/\{(\w+)\}/g, (whole, name: string) => {
    const v = vars[name]
    if (v == null) return whole
    return typeof v === 'number' ? formatNumber(v, undefined, lang) : v
  })
}

/**
 * Pure translation against given dictionaries (used by t() and the tests).
 * Order: the language's text, else the English text, else the key itself.
 */
export function translate(dicts: Partial<Record<Lang, Messages | Tree>>, lang: Lang, key: string, vars?: Vars): string {
  const own = dicts[lang]
  let leaf = own ? lookup(own, key) : undefined
  if (leaf === undefined && lang !== 'en') {
    warnMissing(lang, key)
    const fallback = dicts.en
    leaf = fallback ? lookup(fallback, key) : undefined
  }
  if (leaf === undefined) {
    warnMissing('en', key)
    return key
  }
  const text = typeof leaf === 'string' ? leaf : plural(Number(vars?.count ?? 0), leaf, lang)
  return interpolate(text, vars, lang)
}

/**
 * Translate a key in the active language: t('common.action.save'),
 * t('common.error.generic', { status: 500 }), t('common.count.images', { count: 3 }).
 */
export function t(key: MessageKey, vars?: Vars): string {
  return translate(DICTIONARIES, current, key, vars)
}

/** Does this key exist (in English)? For keys built at runtime, e.g. from a server enum. */
export function hasKey(key: string): key is MessageKey {
  return lookup(DICTIONARIES.en, key) !== undefined
}

/**
 * Translate a key built at runtime ("format.size." + key). Returns `fallback` (default:
 * the key) when no dictionary has it. Prefer t() with a literal key wherever possible.
 */
export function tDynamic(key: string, vars?: Vars, fallback?: string): string {
  if (!hasKey(key)) return fallback ?? key
  return translate(DICTIONARIES, current, key, vars)
}

/* ---------- Intl formatting, bound to the language ---------- */

const cache = new Map<string, unknown>()
function cached<T>(kind: string, lang: Lang, opts: object | undefined, make: (locale: string) => T): T {
  const id = `${kind}|${lang}|${opts ? JSON.stringify(opts) : ''}`
  let v = cache.get(id) as T | undefined
  if (v === undefined) {
    v = make(LOCALES[lang])
    cache.set(id, v)
  }
  return v
}

function pluralRules(lang: Lang): Intl.PluralRules {
  return cached('plural', lang, undefined, (l) => new Intl.PluralRules(l))
}

/** A cached Intl.NumberFormat for the language. */
export function numberFormat(opts?: Intl.NumberFormatOptions, lang: Lang = current): Intl.NumberFormat {
  return cached('number', lang, opts, (l) => new Intl.NumberFormat(l, opts))
}

/** A cached Intl.DateTimeFormat for the language. */
export function dateFormat(opts?: Intl.DateTimeFormatOptions, lang: Lang = current): Intl.DateTimeFormat {
  return cached('date', lang, opts, (l) => new Intl.DateTimeFormat(l, opts))
}

/** 1234.5 → "1,234.5" (en) / "1.234,5" (de). Default: up to 2 fraction digits. */
export function formatNumber(n: number, opts: Intl.NumberFormatOptions = { maximumFractionDigits: 2 }, lang: Lang = current): string {
  return numberFormat(opts, lang).format(n)
}

/** Date and/or time in the language. Default: "Dec 17, 2026" / "17. Dez. 2026". */
export function formatDate(
  d: Date | number | string,
  opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', year: 'numeric' },
  lang: Lang = current,
): string {
  const date = d instanceof Date ? d : new Date(d)
  if (Number.isNaN(date.getTime())) return ''
  return dateFormat(opts, lang).format(date)
}

const REL_UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 365 * 86400],
  ['month', 30 * 86400],
  ['week', 7 * 86400],
  ['day', 86400],
  ['hour', 3600],
  ['minute', 60],
  ['second', 1],
]

/**
 * Relative time in the language: "5 minutes ago", "in 2 hours", "yesterday" /
 * "vor 5 Minuten", "in 2 Stunden", "gestern". Picks the largest fitting unit.
 */
export function formatRelativeTime(d: Date | number | string, now: Date | number = Date.now(), lang: Lang = current): string {
  const date = d instanceof Date ? d : new Date(d)
  if (Number.isNaN(date.getTime())) return ''
  const diff = (date.getTime() - (now instanceof Date ? now.getTime() : now)) / 1000
  const fmt = cached('relative', lang, undefined, (l) => new Intl.RelativeTimeFormat(l, { numeric: 'auto' }))
  for (const [unit, secs] of REL_UNITS) {
    if (Math.abs(diff) >= secs || unit === 'second') return fmt.format(Math.round(diff / secs), unit)
  }
  return ''
}

/** "a, b and c" / "a, b und c". */
export function formatList(items: string[], type: 'conjunction' | 'disjunction' = 'conjunction', lang: Lang = current): string {
  return cached('list', lang, { type }, (l) => new Intl.ListFormat(l, { style: 'long', type })).format(items)
}
