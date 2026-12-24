import { expect, it, vi } from 'vitest'
import { agent, calculate, parseAction } from './agent'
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
