/** What happens with skills that come from a file (SkillImport.tsx). */
import type { SkillProblem, SkillText, SkillUse } from '../api/share'
import type { Skill } from '../api/types'
import { LIMITS, type SkillField } from '../components/SkillForm'

const FIELDS = ['name', 'when', 'text'] as const

/** The server says it for a file; after an edit the page asks again. */
export const skillProblems = (s: SkillText): SkillProblem[] =>
  FIELDS.flatMap((f): SkillProblem[] => (!s[f].trim() ? [f] : s[f].length > LIMITS[f] ? [`${f}_long`] : []))

export const problemField = (p: SkillProblem) => p.replace('_long', '') as SkillField

const plain = (name: string) => name.trim().replace(/\s+/g, ' ').toLowerCase()

/** `name`, or "name (2)" where it is taken. */
export function freeName(name: string, taken: string[]): string {
  const known = new Set(taken.map(plain))
  if (!known.has(plain(name))) return name
  for (let n = 2; ; n++) {
    const end = ` (${n})`
    const next = name.slice(0, LIMITS.name - end.length).trimEnd() + end
    if (!known.has(plain(next))) return next
  }
}

export const sameName = (name: string, list: Skill[]) => list.find((s) => plain(s.name) === plain(name))

export const sameSkill = (a: SkillText, b: SkillText) => FIELDS.every((f) => a[f].trim() === b[f].trim())

export type SkillOrder = 'added' | 'most' | 'least' | 'name'
export const SKILL_ORDERS: SkillOrder[] = ['added', 'most', 'least', 'name']

const uses = (u: SkillUse | undefined) => (u ? u.model + u.hand : 0)

export function sortSkills(list: Skill[], order: SkillOrder, use: Record<string, SkillUse>): Skill[] {
  if (order === 'added') return list
  const by = order === 'name'
    ? (a: Skill, b: Skill) => a.name.localeCompare(b.name)
    : (a: Skill, b: Skill) => (uses(use[a.id]) - uses(use[b.id]) || (use[a.id]?.last ?? '').localeCompare(use[b.id]?.last ?? '')) * (order === 'most' ? -1 : 1)
  return [...list].sort(by)
}

const IDLE_MS = 30 * 24 * 3600 * 1000

/** Neither fetched nor chosen for 30 days: "idle", or "never" when it never was. */
export function idleFor(u: SkillUse | undefined, now = Date.now()): 'idle' | 'never' | null {
  const at = u && Date.parse(u.last ?? u.since ?? '')
  return !at || now - at < IDLE_MS ? null : u.last ? 'idle' : 'never'
}
