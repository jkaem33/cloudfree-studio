/**
 * Small helpers for the image prompt: style building blocks, the prompt history (arrow up)
 * and a guess of the prompt's language (so an English prompt is not autocorrected to German).
 * All of it runs in the browser and costs no model memory.
 */

import { t, type MessageKey } from '../i18n'

export interface StyleBlock {
  key: string
  /** Name on the chip menu, in the UI language (read at render time). */
  readonly label: string
  /** English fragment appended to the prompt; the image models read English best. */
  fragment: string
}

/**
 * Style building blocks. The fragments are plain photographic and painterly terms the
 * Qwen Image models know; each is short so it never drowns the subject of the prompt.
 */
function style(key: string, labelKey: MessageKey, fragment: string): StyleBlock {
  return {
    key,
    get label() {
      return t(labelKey)
    },
    fragment,
  }
}

export const STYLES: readonly StyleBlock[] = [
  style('film', 'shell.style.film', 'shot on 35mm film, natural film grain, soft contrast'),
  style('produkt', 'shell.style.produkt', 'studio product photo, seamless background, softbox lighting, sharp focus'),
  style('portraet', 'shell.style.portraet', 'portrait, 85mm lens, shallow depth of field, soft window light'),
  style('architektur', 'shell.style.architektur', 'architectural photography, straight verticals, wide angle, even daylight'),
  style('goldene-stunde', 'shell.style.goldeneStunde', 'golden hour light, warm low sun, long shadows'),
  style('schwarzweiss', 'shell.style.schwarzweiss', 'black and white photograph, rich tonal range'),
  style('aquarell', 'shell.style.aquarell', 'watercolor painting, soft washes, visible paper texture'),
  style('bleistift', 'shell.style.bleistift', 'pencil sketch, graphite on paper, fine hatching'),
  style('isometrisch', 'shell.style.isometrisch', 'isometric 3D illustration, clean shapes, soft shadows'),
]

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** true when the prompt already carries this style's fragment (case and spacing ignored). */
export function hasStyle(prompt: string, style: StyleBlock): boolean {
  return new RegExp(escapeRe(style.fragment).replace(/\s+/g, '\\s+'), 'i').test(prompt)
}

/**
 * Adds the fragment at the end (", " before it) or, when it is there, takes it out again
 * together with its comma, so picking a style twice leaves the prompt as it was.
 */
export function toggleStyle(prompt: string, style: StyleBlock): string {
  if (hasStyle(prompt, style)) {
    const body = escapeRe(style.fragment).replace(/\s+/g, '\\s+')
    // ", fragment" or "fragment, " or the fragment alone
    let out = prompt.replace(new RegExp(`\\s*,\\s*${body}`, 'i'), '')
    if (out === prompt) out = prompt.replace(new RegExp(`${body}\\s*,?\\s*`, 'i'), '')
    return out.trim()
  }
  const base = prompt.replace(/[\s,]+$/, '')
  return base ? `${base}, ${style.fragment}` : style.fragment
}

/* ---------- prompt history ---------- */

export const HISTORY_MAX = 50

/** Newest first, without repeats (whitespace ignored), at most HISTORY_MAX entries. */
export function pushHistory(list: readonly string[], prompt: string): string[] {
  const p = prompt.trim()
  if (!p) return [...list]
  const norm = (s: string) => s.trim().replace(/\s+/g, ' ')
  return [p, ...list.filter((x) => norm(x) !== norm(p))].slice(0, HISTORY_MAX)
}

/**
 * The stored history first, then prompts from the gallery (newest first) it does not have
 * yet, so arrow up works from the first day, before anything was sent from this browser.
 */
export function mergeHistory(stored: readonly string[], gallery: readonly string[]): string[] {
  let out = [...stored]
  for (const g of gallery) {
    if (out.length >= HISTORY_MAX) break
    const p = g.trim()
    if (p && !out.some((x) => x.trim().replace(/\s+/g, ' ') === p.replace(/\s+/g, ' '))) out = [...out, p]
  }
  return out.slice(0, HISTORY_MAX)
}

/**
 * One step through the history. index -1 is the own text being written; 0 the newest
 * prompt. Returns the new index, or null when there is nothing further that way.
 */
export function historyStep(length: number, index: number, dir: 'up' | 'down'): number | null {
  if (dir === 'up') return index + 1 < length ? index + 1 : null
  return index >= 0 ? index - 1 : null
}

/**
 * Whether arrow up should leave the text field for the history: the field is empty, the
 * caret is at the very start, or (while already browsing) on the first line.
 */
export function wantsHistoryUp(value: string, selStart: number, selEnd: number, browsing: boolean): boolean {
  if (selStart !== selEnd) return false
  if (!value) return true
  if (selStart === 0) return true
  return browsing && !value.slice(0, selStart).includes('\n')
}

/** Arrow down while browsing: only from the last line, so a long prompt can still be walked. */
export function wantsHistoryDown(value: string, selStart: number, selEnd: number, browsing: boolean): boolean {
  if (!browsing || selStart !== selEnd) return false
  return !value.slice(selEnd).includes('\n')
}

/* ---------- language of a prompt ---------- */

const EN = new Set(
  'a the of with and on at by for from into under over near behind its his her their is are this that wearing holding sitting standing light lit soft cold shot photo photograph portrait close up background foreground wide angle lens style detailed'.split(
    ' ',
  ),
)
const DE = new Set(
  'der die das den dem des ein eine einer einem einen und mit im am auf vom von für ist sind über unter bei nicht sich zu zum zur aus nach vor hinter neben sein ihr ihre licht weiches warmes altes alte alter'.split(
    ' ',
  ),
)

/**
 * A rough guess from function words: 'en' for an English prompt (what Qwen's helper and the
 * style blocks write), 'de' for a German idea, null when it is too short to tell. The text
 * field then sets lang and turns German autocorrect and spell checking off for English.
 */
export function promptLang(text: string): 'en' | 'de' | null {
  const words = text.toLowerCase().match(/[a-zäöüß]+/g) ?? []
  if (!words.length) return null
  let en = 0
  let de = /[äöüß]/.test(text.toLowerCase()) ? 1 : 0
  for (const w of words) {
    if (EN.has(w)) en++
    if (DE.has(w)) de++
  }
  if (en >= 2 && en > de * 1.5) return 'en'
  // a short instruction like "Change the sign so it reads …" has a single English function word
  if (en === 1 && de === 0 && words.length >= 3) return 'en'
  if (de >= 1 && de >= en) return 'de'
  return null
}

/**
 * DOM attributes for a prompt field: English text gets lang="en", no autocorrect, no spell check;
 * German text gets lang="de"; when the language cannot be told, the field keeps the page's language.
 */
export function englishFieldProps(text: string, fallback: 'en' | null = null): { lang?: 'en' | 'de'; spellCheck?: false; autoCorrect?: 'off'; autoCapitalize?: 'off' } {
  const lang = promptLang(text) ?? fallback
  if (lang === 'en') return { lang: 'en', spellCheck: false, autoCorrect: 'off', autoCapitalize: 'off' }
  if (lang === 'de') return { lang: 'de' }
  return {}
}
