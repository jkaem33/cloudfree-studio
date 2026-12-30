import { expect, it, vi } from 'vitest'
import { agent, calculate, parseAction, parseVerdict, STEP_LIMIT } from './agent'
import { VoiceGate } from './conversation'
import { request } from '../api/client'

vi.mock('../api/client', () => ({ request: vi.fn() }))

it('rejects unknown and malformed actions', () => {
  for (const text of ['{}', 'null', 'wrong', '{"action":"run","value":"script"}', '{"action":"draft","value":""}'])
    expect(parseAction(text)).toBeNull()
})

it('only proposes side effects after inspecting a local source', async () => {
  const mock = vi.mocked(request)
  for (const action of ['count', 'find', 'write', 'result', 'draft']) {
    mock.mockResolvedValueOnce(Response.json({text: JSON.stringify({ action, value: 'blue' })}))
  }
  const plan = await agent('poster', 'blue sky', new AbortController().signal, () => {}, 'invalid')
  expect(plan.action).toBe('draft')
  expect(mock.mock.calls.map(([url]) => url)).toEqual(Array(5).fill('/api/workspace/step'))
  expect(String(mock.mock.calls[1][1]?.body)).toContain('words')
})

it('ends on inactivity and only after a sustained pause after speech', () => {
  expect(new VoiceGate().update(0, 16000)).toBe('timeout')
  const gate = new VoiceGate()
  for (const ms of [100, 160, 220]) expect(gate.update(.03, ms)).toBe('listen')
  expect(gate.update(0, 700)).toBe('listen')
  expect(gate.update(0, 1300)).toBe('done')
})

it('accepts a single arithmetic operation and rejects invalid expressions', () => {
  expect(calculate('-3 * -2.5')).toBe('7.5')
  expect(calculate('1 - -2')).toBe('3')
  for (const input of ['1/0', '1+2*3', 'window.close()', '1e1000', '2 % 1']) expect(calculate(input)).toBeNull()
})

it('blocks knowledge without explicit access', async () => {
  const mock = vi.mocked(request)
  mock.mockResolvedValueOnce(Response.json({text: '{"action":"knowledge","value":"hello"}'}))
  await expect(agent('test', '', new AbortController().signal, () => {}, 'no')).rejects.toThrow('no')
})

/** Answers for the calls of the model, one after the other, and what each call was given. */
function plays(...answers: unknown[]) {
  const mock = vi.mocked(request)
  mock.mockReset()
  mock.mockImplementation(async () => Response.json({ text: JSON.stringify(answers.length > 1 ? answers.shift() : answers[0]) }))
  return () => mock.mock.calls.map(([, init]) => JSON.parse(String(init?.body)) as { instruction: string; text: string })
}
const run = (rounds: number, checked = vi.fn()) =>
  agent('Three rhymes', 'moon', new AbortController().signal, () => {}, 'invalid', { rounds, checked })

it('checks with a fresh view whether the goal is reached, and goes on if not', async () => {
  const calls = plays({ action: 'finish', value: 'spoon' }, { reached: false, reason: 'Only one rhyme.' },
    { action: 'finish', value: 'spoon, June, tune' }, { reached: true, reason: 'Three rhymes.' })
  const checked = vi.fn()
  const result = await run(3, checked)
  expect(result).toMatchObject({ action: 'finish', value: 'spoon, June, tune', check: { reached: true, reason: 'Three rhymes.' } })
  // the check sees goal, source and answer, and not the rules of the agent
  expect(calls()[1].instruction).not.toContain('planning agent')
  expect(JSON.parse(calls()[1].text)).toMatchObject({ goal: 'Three rhymes', source: 'moon', answer: 'spoon' })
  // the next round knows what was missing
  expect(calls()[2].text).toContain('Only one rhyme.')
  expect(checked.mock.calls.map(([round, verdict]) => [round, verdict?.reached])).toEqual([[1, undefined], [1, false], [2, undefined]])
})

it('stops after the chosen rounds and says what is missing', async () => {
  const calls = plays({ action: 'finish', value: 'spoon' }, { reached: false, reason: 'Only one rhyme.' })
  expect((await run(1)).check).toEqual({ reached: false, reason: 'Only one rhyme.' })
  expect(calls()).toHaveLength(2)
})

it('ends with an answer when the steps are used up', async () => {
  const calls = plays({ action: 'count', value: '' })
  const result = await run(5)
  // every step, the answer from what is there, and one check that said nothing usable
  expect(calls()).toHaveLength(STEP_LIMIT + 2)
  expect(result).toMatchObject({ action: 'finish', check: { reached: null } })
})

it('reads a verdict also with words around it', () => {
  expect(parseVerdict('Sure: {"reached": false, "reason": "No."}')).toEqual({ reached: false, reason: 'No.' })
  for (const text of ['', 'yes', '{"reached":"true"}', '{']) expect(parseVerdict(text)).toBeNull()
})
