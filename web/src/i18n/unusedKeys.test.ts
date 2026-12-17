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
    const used = (key: string) =>
      code.includes(`'${key}'`) || code.includes(`"${key}"`) || code.includes(`\`${key}\``) || [...prefixes].some((p) => key.startsWith(p))
    expect(leaves(DICTIONARIES.en).filter((k) => !used(k))).toEqual([])
  })
})
