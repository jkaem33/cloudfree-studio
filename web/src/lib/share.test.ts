import { expect, it } from 'vitest'
import type { ChatImportJob, ImportChat, SkillUse } from '../api/share'
import type { Skill, Status } from '../api/types'
import { canTake, dateRange, firstChoice, importOffered } from './chatImport'
import { askedFormat } from './madeFormat'
import { freeName, idleFor, problemField, sameName, sameSkill, skillProblems, sortSkills } from './skillFiles'

const skill = (id: string, name: string): Skill => ({ id, name, when: 'w', text: 't', enabled: true }) as Skill
const use = (model: number, hand: number, last: string | null, since = '2026-01-01T00:00:00Z'): SkillUse => ({ model, hand, last, since })

it('says what is missing in a skill and what is too long, and cuts nothing', () => {
  expect(skillProblems({ name: 'A', when: 'B', text: 'C' })).toEqual([])
  expect(skillProblems({ name: ' ', when: 'x'.repeat(301), text: 'x'.repeat(8001) })).toEqual(['name', 'when_long', 'text_long'])
  expect(problemField('text_long')).toBe('text')
  expect(problemField('name')).toBe('name')
})

it('finds a free name that still fits', () => {
  expect(freeName('Report', [])).toBe('Report')
  expect(freeName('Report', ['report ', 'Report (2)'])).toBe('Report (3)')
  const long = 'x'.repeat(60)
  expect(freeName(long, [long])).toBe('x'.repeat(56) + ' (2)')
})

it('knows a skill again, whatever the capitals and spaces', () => {
  const list = [skill('a', 'Weekly  Report')]
  expect(sameName(' weekly report', list)?.id).toBe('a')
  expect(sameName('Report', list)).toBeUndefined()
  expect(sameSkill({ name: 'A ', when: 'B', text: 'C\n' }, { name: 'A', when: 'B', text: 'C' })).toBe(true)
})

it('puts skills in the order of their use', () => {
  const list = [skill('a', 'Zoo'), skill('b', 'Ant'), skill('c', 'Mug')]
  const counts = { a: use(1, 1, '2026-02-01T00:00:00Z'), b: use(5, 0, '2026-01-01T00:00:00Z'), c: use(0, 0, null) }
  const ids = (order: Parameters<typeof sortSkills>[1]) => sortSkills(list, order, counts).map((s) => s.id).join('')
  expect([ids('added'), ids('most'), ids('least'), ids('name')]).toEqual(['abc', 'bac', 'cab', 'bca'])
  expect(list.map((s) => s.id).join('')).toBe('abc')
})

it('calls a skill idle only after 30 days of counting', () => {
  const now = Date.parse('2026-03-10T00:00:00Z')
  expect(idleFor(undefined, now)).toBeNull()
  expect(idleFor(use(0, 0, null, '2026-03-01T00:00:00Z'), now)).toBeNull()
  expect(idleFor(use(0, 0, null, '2026-01-01T00:00:00Z'), now)).toBe('never')
  expect(idleFor(use(3, 0, '2026-01-20T00:00:00Z'), now)).toBe('idle')
  expect(idleFor(use(3, 0, '2026-03-05T00:00:00Z'), now)).toBeNull()
})

it('chooses the new chats at first, and never one that is here or was deleted', () => {
  const chat = (key: string, status: ImportChat['status'], at: string | null = null) => ({ key, status, created_at: null, updated_at: at }) as ImportChat
  const chats = [chat('a', 'new', '2025-03-01'), chat('b', 'here'), chat('c', 'newer', '2024-03-01'), chat('d', 'changed'), chat('e', 'deleted')]
  expect([...firstChoice({ chats } as ChatImportJob)]).toEqual(['a', 'c'])
  expect(chats.filter(canTake).map((c) => c.key)).toEqual(['a', 'c', 'e'])
  expect(dateRange(chats)).toEqual(['2024-03-01', '2025-03-01'])
  expect(dateRange([chat('b', 'here')])).toBeNull()
})

it('offers no foreign chats in the strict profile of Enterprise', () => {
  const status = (mode: string, profile?: string) => ({ protection: { mode, profile } }) as unknown as Status
  expect([null, status('standard'), status('offline'), status('enterprise', 'enterprise'), status('enterprise', 'high')].map(importOffered)).toEqual([true, true, true, true, false])
})

it('opens an answer in the format the question asked for', () => {
  for (const q of ['Mach mir eine Präsentation zum Umzug', 'Turn this into slides', 'Als PowerPoint bitte', '10 Folien über Wale']) expect(askedFormat(q), q).toBe('pptx')
  for (const q of ['Put it in Excel', 'als xlsx']) expect(askedFormat(q), q).toBe('xlsx')
  for (const q of ['Write a letter', undefined, 'Das ist die Folge', 'A landslide in the Alps']) expect(askedFormat(q), q).toBe('docx')
})
