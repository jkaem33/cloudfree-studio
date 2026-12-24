import { afterEach, expect, it, vi } from 'vitest'
import { dockProgress } from './dock'

afterEach(() => vi.unstubAllGlobals())

it('reports whole percents once, and null at the end', () => {
  const postMessage = vi.fn()
  vi.stubGlobal('webkit', { messageHandlers: { studioDock: { postMessage } } })
  for (const value of [0, 0.121, 0.1249, 0.5, 1.4, Number.NaN, null]) dockProgress(value)
  expect(postMessage.mock.calls.map(([v]) => v)).toEqual([0, 0.12, 0.5, 1, null])
})

it('does nothing in a browser', () => {
  expect(() => dockProgress(0.3)).not.toThrow()
  dockProgress(null)
})
