import { describe, expect, it } from 'vitest'
import type { ChatMessage } from '../api/types'
import { parseResearch, researchStart, withResearch } from './research'

const Q = (id: string) => ({ id, role: 'user', content: id }) as ChatMessage
const A = (id: string) => ({ id, role: 'assistant', content: id }) as ChatMessage

describe('research events', () => {
  it('fills in what an event leaves out and ignores what is none', () => {
    expect(parseResearch({ state: 'running', step: 'plan', questions: [] })).toEqual(researchStart())
    for (const other of [null, 'x', {}, { state: 'running' }, { questions: [] }]) expect(parseResearch(other)).toBeNull()
  })

  it('puts the state on the last question, or on the one that was asked again', () => {
    const list = [Q('q1'), A('a1'), Q('q2')]
    const found = researchStart()
    expect(withResearch(list, found).map((m) => !!m.research)).toEqual([false, false, true])
    expect(withResearch(list, found, (m) => m.id === 'q1').map((m) => !!m.research)).toEqual([true, false, false])
    // nothing to put on, or nowhere to put it: the same list, so nothing is drawn again
    expect(withResearch(list, null)).toBe(list)
    expect(withResearch(list, found, (m) => m.id === 'q9')).toBe(list)
  })
})
