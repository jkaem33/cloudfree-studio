import { describe, expect, it } from 'vitest'
import { DICTIONARIES } from './dictionaries'

/**
 * Every key in the dictionaries must be used somewhere in web/src (README rule 4), so that
 * translators do not translate dead text. A key counts as used when the source names it as a
 * string literal, or when a template literal builds it from a prefix (`models.state.${state}`).
 */

// The app sources as text, through Vite (no Node APIs, so the app tsconfig checks this file too)
const SOURCES = import.meta.glob<string>(['../**/*.{ts,tsx}', '!../i18n/**', '!../**/*.test.{ts,tsx}'], {
  query: '?raw',
  import: 'default',
  eager: true,
})

function leaves(node: unknown, prefix = ''): string[] {
  if (typeof node === 'string') return [prefix]
  if (node && typeof node === 'object' && typeof (node as { other?: unknown }).other === 'string') return [prefix]
  return Object.entries(node as Record<string, unknown>).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k))
}

describe('dictionaries', () => {
  it('have no unused keys', () => {
    const code = Object.values(SOURCES).join('\n')
    expect(Object.keys(SOURCES).length).toBeGreaterThan(20)
    const prefixes = new Set<string>()
    for (const m of code.matchAll(/`([a-zA-Z0-9_.]+\.)\$\{/g)) prefixes.add(m[1])
    for (const m of code.matchAll(/['"]([a-zA-Z0-9_.]+\.)['"]\s*\+/g)) prefixes.add(m[1])
    // These two groups hold hundreds of texts and a few built names: there the last part has to stand in the
    // source too, or a computed name would excuse every dead text of the group.
    const broad = ['models.workspace.', 'models.compatibility.']
    const named = (key: string, prefix: string) =>
      !broad.includes(prefix) || new RegExp(`\\b${key.slice(prefix.length)}\\b`).test(code)
    for (const m of code.matchAll(/`(models\.workspace\.[a-z]+_)\$\{/g)) prefixes.add(m[1])
    const literals = new Set(Array.from(code.matchAll(/(?<=['"`])[\w.-]+(?=['"`])/g), (m) => m[0]))
    const used = (key: string) => literals.has(key) || [...prefixes].some((p) => key.startsWith(p) && named(key, p))
    expect(leaves(DICTIONARIES.en).filter((k) => !used(k))).toEqual([])
  }, 60_000) // it reads every source for every text, which takes long on a busy computer
})
